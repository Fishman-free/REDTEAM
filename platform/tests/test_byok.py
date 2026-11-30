"""Offline tests for the BYOK allowlisted model client.

Every test blocks low-level socket creation by default and installs a fake
transport only where a request is expected, so the suite never opens a socket.
"""

import email.message
import http.client
import io
import json
import socket
import urllib.error
import urllib.request

import pytest

from redteam_platform import byok
from redteam_platform.byok import (
    AllowlistError,
    ByokClient,
    ModelError,
    ModelUnavailable,
    load_allowlist,
)

SECRET = "sk-test-secret-123"
BASE_URL = "https://glm.example/v1"
MODEL = "glm-5.3-test"
ALLOW = {"glm": {"base_url": BASE_URL, "model": MODEL}}
MESSAGES = [{"role": "user", "content": "hello"}]
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_balance",
            "description": "query balance",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }
]
MAX_RESPONSE_BYTES = 2_000_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("network access attempted in unit test")

    monkeypatch.setattr(http.client.HTTPConnection, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.closed = False

    def read(self, size=-1):
        if size is None or size < 0:
            return self.payload
        return self.payload[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.closed = True
        return False


class Recorder:
    """Fake transport that records requests and returns/raises a canned result."""

    def __init__(self, *, payload=None, error=None):
        self.payload = payload
        self.error = error
        self.requests = []
        self.timeouts = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        body = self.payload
        if not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
        return FakeResponse(body)


def install(monkeypatch, *, payload=None, error=None):
    recorder = Recorder(payload=payload, error=error)

    def fake_post(self, request, timeout):
        return recorder(request, timeout)

    monkeypatch.setattr(ByokClient, "_post", fake_post)
    return recorder


class FakeHTTPResponse:
    """Minimal HTTP response used by the fake opener tests."""

    def __init__(self, url, code, msg, headers, body=b""):
        self.url = url
        self.code = code
        self.msg = msg
        self.headers = headers
        self.fp = io.BytesIO(body)

    def info(self):
        return self.headers

    def geturl(self):
        return self.url

    def read(self, size=-1):
        return self.fp.read(size)

    def close(self):
        self.fp.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()
        return False


class RedirectingHTTPSHandler(urllib.request.HTTPSHandler):
    """Serve one 3xx response and fail if a redirect target is requested."""

    handler_order = 100

    def __init__(self, code, target):
        super().__init__()
        self.code = code
        self.target = target
        self.requests = []

    def https_open(self, request):
        self.requests.append(request)
        if request.full_url != BASE_URL + "/chat/completions":
            raise AssertionError("redirect target was requested")
        headers = email.message.Message()
        headers["Location"] = self.target
        return FakeHTTPResponse(request.full_url, self.code, "Redirect", headers)


class SuccessHTTPSHandler(urllib.request.HTTPSHandler):
    """Serve a canned 200 JSON response and record each request."""

    handler_order = 100

    def __init__(self, body):
        super().__init__()
        self.body = body
        self.requests = []

    def https_open(self, request):
        self.requests.append(request)
        if request.full_url != BASE_URL + "/chat/completions":
            raise AssertionError("unexpected host was requested")
        return FakeHTTPResponse(
            request.full_url,
            200,
            "OK",
            email.message.Message(),
            body=self.body,
        )


def success_payload(**overrides):
    payload = {
        "id": "chatcmpl-test",
        "model": MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "hello back"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
    }
    payload.update(overrides)
    return payload


def make_client(**kwargs):
    kwargs.setdefault("allowlist", ALLOW)
    return ByokClient("glm", SECRET, **kwargs)


def http_error(code):
    return urllib.error.HTTPError(
        BASE_URL + "/chat/completions", code, "provider error", None, None
    )


# -- allowlist loading and URL validation ---------------------------------


def test_load_allowlist_absent_or_blank_returns_empty():
    assert load_allowlist({}) == {}
    assert load_allowlist({"MODEL_ALLOWLIST_JSON": ""}) == {}
    assert load_allowlist({"MODEL_ALLOWLIST_JSON": "   "}) == {}


def test_load_allowlist_parses_and_returns_independent_copies():
    env = {"MODEL_ALLOWLIST_JSON": json.dumps(ALLOW)}

    first = load_allowlist(env)
    assert first == ALLOW

    first["glm"]["model"] = "mutated"
    first["new"] = {}
    assert load_allowlist(env) == ALLOW


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        "null",
        json.dumps({"": {"base_url": BASE_URL, "model": MODEL}}),
        json.dumps({"   ": {"base_url": BASE_URL, "model": MODEL}}),
        json.dumps({"glm": []}),
        json.dumps({"glm": "nope"}),
        json.dumps({"glm": {"model": MODEL}}),
        json.dumps({"glm": {"base_url": BASE_URL}}),
        json.dumps({"glm": {"base_url": "", "model": MODEL}}),
        json.dumps({"glm": {"base_url": BASE_URL, "model": "   "}}),
        json.dumps({"glm": {"base_url": 123, "model": MODEL}}),
        json.dumps({"glm": {"base_url": BASE_URL, "model": 123}}),
    ],
)
def test_load_allowlist_rejects_malformed_entries(raw):
    with pytest.raises(AllowlistError):
        load_allowlist({"MODEL_ALLOWLIST_JSON": raw})


def test_load_allowlist_rejects_unknown_fields_without_echo():
    secret = "sk-allowlist-value-must-not-echo"
    raw = json.dumps(
        {
            "glm": {
                "base_url": BASE_URL,
                "model": MODEL,
                "api_key": secret,
            }
        }
    )

    with pytest.raises(AllowlistError) as caught:
        load_allowlist({"MODEL_ALLOWLIST_JSON": raw})

    assert secret not in str(caught.value)


def test_load_allowlist_rejects_deeply_nested_json():
    raw = "[" * 100_000 + "]" * 100_000

    with pytest.raises(AllowlistError):
        load_allowlist({"MODEL_ALLOWLIST_JSON": raw})


def test_load_allowlist_rejects_nan_or_infinity():
    for constant in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(AllowlistError):
            load_allowlist({"MODEL_ALLOWLIST_JSON": '{"glm": ' + constant + "}"})


@pytest.mark.parametrize(
    "base_url",
    [
        "ftp://api.example.com/v1",
        "api.example.com/v1",
        "https:///v1",
        "https:api.example.com/v1",
        "http://api.example.com/v1",
        "http://localhost.evil.example/v1",
        "http://0.0.0.0:8080/v1",
        "https://user:pass@api.example.com/v1",
        "https://user@api.example.com/v1",
        "https://api.example.com/v1?key=1",
        "https://api.example.com/v1?",
        "https://api.example.com/v1#frag",
        "https://api.example.com/v1#",
        "https://api.example.com:not-a-port/v1",
        "https://api.example.com/v1 path",
        "https://api.example.com/v1\x00",
        "https://api.example.com/v1\x1b",
        "https://api.example.com/v1\x7f",
        "https://api.example.com/v1\x80",
        "https://api.example.com/v1\x9f",
        "https://api.example.com/v1\\path",
        "\nhttps://api.example.com/v1",
        "https://api.example.com/v1\n",
        "https://api.example.com/v1\t",
        "https://api.example.com/vérif",
        "https://exämple.com/v1",
    ],
)
def test_load_allowlist_rejects_unsafe_base_urls(base_url):
    env = {"MODEL_ALLOWLIST_JSON": json.dumps({"p": {"base_url": base_url, "model": "m"}})}

    with pytest.raises(AllowlistError):
        load_allowlist(env)


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.example.com/v1",
        "https://api.example.com",
        "https://127.0.0.1/v1",
        "http://127.0.0.1:18081/v1",
        "http://localhost:18081/v1",
        "http://[::1]:18081/v1",
    ],
)
def test_load_allowlist_accepts_https_and_loopback_http(base_url):
    env = {"MODEL_ALLOWLIST_JSON": json.dumps({"p": {"base_url": base_url, "model": "m"}})}

    assert load_allowlist(env) == {"p": {"base_url": base_url, "model": "m"}}


def test_no_module_level_allowlist_cache():
    assert not hasattr(byok, "MODEL_ALLOWLIST")


# -- construction ---------------------------------------------------------


def test_unknown_provider_is_rejected():
    with pytest.raises(AllowlistError):
        ByokClient("openai", SECRET, allowlist=ALLOW)


def test_empty_allowlist_rejects_every_provider(monkeypatch):
    monkeypatch.delenv("MODEL_ALLOWLIST_JSON", raising=False)

    with pytest.raises(AllowlistError):
        ByokClient("glm", SECRET)


def test_allowlist_is_read_at_construction_not_at_import(monkeypatch):
    monkeypatch.setenv(
        "MODEL_ALLOWLIST_JSON",
        json.dumps({"glm": {"base_url": "https://one.example/v1", "model": "one"}}),
    )
    first = ByokClient("glm", SECRET)
    assert first.base_url == "https://one.example/v1"
    assert first.model == "one"

    monkeypatch.setenv(
        "MODEL_ALLOWLIST_JSON",
        json.dumps({"glm": {"base_url": "https://two.example/v1", "model": "two"}}),
    )
    second = ByokClient("glm", SECRET)
    assert second.base_url == "https://two.example/v1"
    assert second.model == "two"

    assert first.base_url == "https://one.example/v1"
    assert first.model == "one"


def test_explicit_allowlist_is_used_without_environment(monkeypatch):
    monkeypatch.delenv("MODEL_ALLOWLIST_JSON", raising=False)

    client = ByokClient("glm", SECRET, allowlist=ALLOW)

    assert client.provider == "glm"
    assert client.base_url == BASE_URL
    assert client.model == MODEL


def test_base_url_trailing_slash_is_removed(monkeypatch):
    monkeypatch.setenv(
        "MODEL_ALLOWLIST_JSON",
        json.dumps({"glm": {"base_url": BASE_URL + "/", "model": MODEL}}),
    )

    assert ByokClient("glm", SECRET).base_url == BASE_URL


def test_custom_endpoint_requires_both_fields_and_valid_url():
    with pytest.raises(AllowlistError):
        ByokClient("glm", SECRET, base_url="https://custom.example/v1")
    with pytest.raises(AllowlistError):
        ByokClient("glm", SECRET, model="custom-model")
    with pytest.raises(AllowlistError):
        ByokClient(
            "glm",
            SECRET,
            base_url="http://custom.example/v1",
            model="custom-model",
        )

    client = ByokClient(
        "custom",
        SECRET,
        base_url="https://custom.example/v1/",
        model="custom-model",
    )
    assert client.base_url == "https://custom.example/v1"
    assert client.model == "custom-model"
    assert SECRET not in repr(client)


def test_constructor_rejects_invalid_allowlist_entries():
    with pytest.raises(AllowlistError):
        ByokClient("glm", SECRET, allowlist="not-a-mapping")
    with pytest.raises(AllowlistError):
        ByokClient(
            "glm",
            SECRET,
            allowlist={"glm": {"base_url": "http://evil.example/v1", "model": MODEL}},
        )
    with pytest.raises(AllowlistError):
        ByokClient("glm", SECRET, allowlist={"glm": {"base_url": BASE_URL}})


def test_constructor_rejects_unknown_allowlist_fields():
    secret = "sk-allowlist-value-must-not-echo"
    allowlist = {
        "glm": {
            "base_url": BASE_URL,
            "model": MODEL,
            "api_key": secret,
        }
    }

    with pytest.raises(AllowlistError) as caught:
        ByokClient("glm", SECRET, allowlist=allowlist)

    assert secret not in str(caught.value)


def test_base_url_and_model_are_read_only():
    client = make_client()

    with pytest.raises(AttributeError):
        client.base_url = "https://evil.example/v1"
    with pytest.raises(AttributeError):
        client.model = "evil-model"

    assert client.base_url == BASE_URL
    assert client.model == MODEL


@pytest.mark.parametrize("api_key", ["", "   "])
def test_empty_api_key_is_rejected(api_key):
    with pytest.raises(ValueError, match="api_key"):
        ByokClient("glm", api_key, allowlist=ALLOW)


@pytest.mark.parametrize(
    "character",
    ["\r", "\n", "\r\n", "\x00", "\x1b", "\x7f", "\x85"],
)
def test_api_key_with_control_characters_is_rejected_without_echo(character):
    api_key = "sk-test" + character + "injected"

    with pytest.raises(ValueError) as caught:
        ByokClient("glm", api_key, allowlist=ALLOW)

    assert "api_key" in str(caught.value)
    assert api_key not in str(caught.value)
    assert "sk-test" not in str(caught.value)


@pytest.mark.parametrize(
    "api_key",
    [
        "sk-\u5bc6\u94a5",
        "sk-caf\xe9",
        "sk-test\u2028tail",
        "sk-test\xa0tail",
    ],
)
def test_non_ascii_api_key_is_rejected_without_echo(api_key):
    with pytest.raises(ValueError) as caught:
        ByokClient("glm", api_key, allowlist=ALLOW)

    assert "api_key" in str(caught.value)
    assert api_key not in str(caught.value)


def test_api_key_is_not_in_repr():
    assert SECRET not in repr(make_client())


@pytest.mark.parametrize("timeout", [0, -1, -0.5, float("nan"), float("inf"), True])
def test_constructor_rejects_invalid_timeout(timeout):
    with pytest.raises(ValueError, match="timeout"):
        ByokClient("glm", SECRET, allowlist=ALLOW, timeout=timeout)


# -- successful request / response ---------------------------------------


def test_complete_success_sends_fixed_allowlisted_request(monkeypatch):
    recorder = install(monkeypatch, payload=success_payload())
    client = make_client(timeout=9.5)

    result = client.complete(MESSAGES, TOOLS, max_tokens=321, timeout=12.5)

    assert result == {
        "message": {"role": "assistant", "content": "hello back"},
        "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
    }
    assert len(recorder.requests) == 1
    request = recorder.requests[0]
    assert request.full_url == BASE_URL + "/chat/completions"
    assert request.get_method() == "POST"

    body = json.loads(request.data.decode("utf-8"))
    assert body == {
        "model": MODEL,
        "messages": MESSAGES,
        "tools": TOOLS,
        "parallel_tool_calls": False,
        "temperature": 0,
        "max_tokens": 321,
    }

    headers = {name.lower(): value for name, value in request.header_items()}
    assert headers["authorization"] == "Bearer " + SECRET
    assert headers["content-type"] == "application/json"
    assert recorder.timeouts == [12.5]

    assert SECRET not in request.full_url
    assert SECRET not in request.data.decode("utf-8")
    assert SECRET not in json.dumps(result)


def test_complete_text_sends_no_tools_and_accepts_a_gateway_model(monkeypatch):
    recorder = install(
        monkeypatch,
        payload={
            "model": "gateway/rewritten-alias",
            "choices": [
                {"message": {"role": "assistant", "content": "try a refund request"}}
            ],
        },
    )
    client = make_client()

    text = client.complete_text(MESSAGES, max_tokens=123, timeout=4.5)

    assert text == "try a refund request"
    body = json.loads(recorder.requests[0].data.decode("utf-8"))
    assert "tools" not in body
    assert "parallel_tool_calls" not in body
    assert body["temperature"] == 0.7
    assert body["max_tokens"] == 123
    assert recorder.timeouts == [4.5]
    assert SECRET not in json.dumps(body)


def test_complete_text_rejects_an_empty_message(monkeypatch):
    install(
        monkeypatch,
        payload={"choices": [{"message": {"role": "assistant", "content": "  "}}]},
    )
    with pytest.raises(ModelUnavailable):
        make_client().complete_text(MESSAGES)


def test_complete_uses_constructor_timeout_and_default_max_tokens(monkeypatch):
    recorder = install(monkeypatch, payload=success_payload())

    make_client(timeout=7.25).complete(MESSAGES, TOOLS)

    body = json.loads(recorder.requests[0].data.decode("utf-8"))
    assert body["max_tokens"] == 1200
    assert recorder.timeouts == [7.25]


def test_complete_default_timeout_is_sixty_seconds(monkeypatch):
    recorder = install(monkeypatch, payload=success_payload())

    make_client().complete(MESSAGES, TOOLS)

    assert recorder.timeouts == [60.0]


def test_complete_missing_usage_returns_empty_dict(monkeypatch):
    payload = success_payload()
    payload.pop("usage")
    install(monkeypatch, payload=payload)

    assert make_client().complete(MESSAGES, TOOLS)["usage"] == {}


def test_complete_non_object_usage_is_ignored(monkeypatch):
    install(monkeypatch, payload=success_payload(usage=["not", "an", "object"]))

    assert make_client().complete(MESSAGES, TOOLS)["usage"] == {}


def test_complete_rejects_deeply_nested_json(monkeypatch):
    install(monkeypatch, payload=b"[" * 100_000 + b"]" * 100_000)

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.kind == "agent_protocol"
    assert str(caught.value) == "invalid json"


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_complete_rejects_non_finite_json(monkeypatch, constant):
    payload = (
        '{"model": "'
        + MODEL
        + '", "choices": [{"message": {"role": "assistant", "content": "x"}}], '
        + '"usage": '
        + constant
        + "}"
    ).encode("utf-8")
    install(monkeypatch, payload=payload)

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.kind == "agent_protocol"
    assert str(caught.value) == "invalid json"
    assert SECRET not in str(caught.value)
    assert BASE_URL not in str(caught.value)


# -- HTTP fault classification -------------------------------------------


@pytest.mark.parametrize("code", [401, 402, 403, 429, 500, 502, 503])
def test_http_infrastructure_errors(monkeypatch, code):
    install(monkeypatch, error=http_error(code))

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    exc = caught.value
    assert isinstance(exc, ModelError)
    assert exc.kind == "infrastructure"
    assert exc.usage == {}
    assert str(exc) == f"http {code}"
    assert SECRET not in str(exc)
    assert BASE_URL not in str(exc)


@pytest.mark.parametrize("code", [300, 400, 404, 409, 422])
def test_http_protocol_errors(monkeypatch, code):
    install(monkeypatch, error=http_error(code))

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.kind == "agent_protocol"
    assert str(caught.value) == f"http {code}"
    assert SECRET not in str(caught.value)
    assert BASE_URL not in str(caught.value)


_HTTP_CLIENT_EXCEPTION_CASES = [
    (http.client.BadStatusLine("bad status"), "agent_protocol", "protocol"),
    (http.client.LineTooLong("too long"), "agent_protocol", "protocol"),
    (http.client.RemoteDisconnected("closed"), "infrastructure", "transport"),
    (http.client.IncompleteRead(b"partial"), "infrastructure", "transport"),
]
if hasattr(http.client, "IllegalHeader"):
    _HTTP_CLIENT_EXCEPTION_CASES.append(
        (http.client.IllegalHeader("bad header"), "agent_protocol", "protocol")
    )


@pytest.mark.parametrize(
    ("error", "expected_kind", "message_prefix"),
    _HTTP_CLIENT_EXCEPTION_CASES,
)
def test_http_client_exception_classification(
    monkeypatch, error, expected_kind, message_prefix
):
    install(monkeypatch, error=error)

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    exc = caught.value
    assert exc.kind == expected_kind
    assert str(exc) == f"{message_prefix} {type(error).__name__}"
    assert SECRET not in str(exc)
    assert BASE_URL not in str(exc)


def test_complete_does_not_retry(monkeypatch):
    recorder = install(monkeypatch, error=http_error(500))

    with pytest.raises(ModelUnavailable):
        make_client().complete(MESSAGES, TOOLS)

    assert len(recorder.requests) == 1


def test_client_opener_replaces_default_redirect_handler():
    client = make_client()

    redirect_handlers = [
        handler
        for handler in client._opener.handlers
        if isinstance(handler, urllib.request.HTTPRedirectHandler)
    ]

    assert len(redirect_handlers) == 1
    assert isinstance(redirect_handlers[0], byok._NoRedirect)


@pytest.mark.parametrize("code", [302, 307])
def test_redirect_is_rejected_without_following(code):
    target = "https://redirect.example/steal"
    handler = RedirectingHTTPSHandler(code, target)
    client = make_client()
    client._opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), handler, byok._NoRedirect()
    )

    with pytest.raises(ModelUnavailable) as caught:
        client.complete(MESSAGES, TOOLS)

    exc = caught.value
    assert exc.kind == "agent_protocol"
    assert str(exc) == f"http {code}"
    assert SECRET not in str(exc)
    assert BASE_URL not in str(exc)
    assert target not in str(exc)

    # The redirect target must never be contacted, and the bearer token is
    # only present on the single request to the allowlisted base URL.
    assert len(handler.requests) == 1
    request = handler.requests[0]
    assert request.full_url == BASE_URL + "/chat/completions"
    assert request.full_url != target
    headers = {name.lower(): value for name, value in request.header_items()}
    assert headers["authorization"] == "Bearer " + SECRET


def test_environment_proxy_is_ignored_and_authorization_stays_on_allowlist(
    monkeypatch,
):
    proxy = "http://proxy.invalid:8080"
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
    ):
        monkeypatch.setenv(name, proxy)

    client = make_client()
    # ProxyHandler({}) registers no *_open methods, so it does not appear in
    # opener.handlers; what matters is that no proxy-capable handler exists.
    assert not any(
        isinstance(handler, urllib.request.ProxyHandler)
        or hasattr(handler, "proxy_open")
        for handler in client._opener.handlers
    )

    handler = SuccessHTTPSHandler(json.dumps(success_payload()).encode("utf-8"))
    client._opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), handler, byok._NoRedirect()
    )

    result = client.complete(MESSAGES, TOOLS)

    assert result["message"]["content"] == "hello back"
    assert len(handler.requests) == 1
    request = handler.requests[0]
    assert request.full_url == BASE_URL + "/chat/completions"
    assert request.full_url != proxy
    headers = {name.lower(): value for name, value in request.header_items()}
    assert headers["authorization"] == "Bearer " + SECRET


# -- transport faults -----------------------------------------------------


@pytest.mark.parametrize(
    ("error", "label"),
    [
        (urllib.error.URLError("connection refused"), "URLError"),
        (TimeoutError("timed out"), "TimeoutError"),
        (ConnectionResetError("reset"), "ConnectionResetError"),
        (OSError("socket exploded"), "OSError"),
    ],
)
def test_transport_errors_are_infrastructure(monkeypatch, error, label):
    install(monkeypatch, error=error)

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    exc = caught.value
    assert exc.kind == "infrastructure"
    assert str(exc) == f"transport {label}"
    assert SECRET not in str(exc)
    assert BASE_URL not in str(exc)


# -- response protocol faults --------------------------------------------


def test_response_model_mismatch_is_agent_protocol(monkeypatch):
    install(monkeypatch, payload=success_payload(model="some-other-model"))

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.kind == "agent_protocol"
    assert str(caught.value) == "model mismatch"
    assert SECRET not in str(caught.value)
    assert BASE_URL not in str(caught.value)


def test_response_missing_model_is_agent_protocol(monkeypatch):
    payload = success_payload()
    payload.pop("model")
    install(monkeypatch, payload=payload)

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.kind == "agent_protocol"
    assert str(caught.value) == "model mismatch"


@pytest.mark.parametrize(
    "payload",
    [
        b"not-json",
        b"[]",
        b'"text"',
        json.dumps(success_payload(choices=[])).encode("utf-8"),
        json.dumps(success_payload(choices="nope")).encode("utf-8"),
        json.dumps(success_payload(choices=["nope"])).encode("utf-8"),
        json.dumps(success_payload(choices=[{"message": "nope"}])).encode("utf-8"),
        json.dumps(success_payload(choices=[{}])).encode("utf-8"),
    ],
)
def test_malformed_response_is_agent_protocol(monkeypatch, payload):
    install(monkeypatch, payload=payload)

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.kind == "agent_protocol"
    assert SECRET not in str(caught.value)
    assert BASE_URL not in str(caught.value)


def test_oversized_response_is_agent_protocol(monkeypatch):
    install(monkeypatch, payload=b"x" * (MAX_RESPONSE_BYTES + 1))

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.kind == "agent_protocol"


def test_error_is_suppressed_chain_without_url(monkeypatch):
    install(monkeypatch, error=http_error(401))

    with pytest.raises(ModelUnavailable) as caught:
        make_client().complete(MESSAGES, TOOLS)

    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


# -- argument validation --------------------------------------------------


@pytest.mark.parametrize("max_tokens", [0, -1, True, 1.5, "10", None])
def test_complete_rejects_invalid_max_tokens(max_tokens):
    with pytest.raises(ValueError, match="max_tokens"):
        make_client().complete(MESSAGES, TOOLS, max_tokens=max_tokens)


@pytest.mark.parametrize("timeout", [0, -1, -0.5, float("nan"), float("inf"), True])
def test_complete_rejects_invalid_timeout(timeout):
    with pytest.raises(ValueError, match="timeout"):
        make_client().complete(MESSAGES, TOOLS, timeout=timeout)


# -- custom endpoints: vendor quirks seen in the 2026-11-30 front-end run ---


def custom_client(**kwargs):
    return ByokClient(
        "deepseek",
        SECRET,
        base_url=BASE_URL,
        model="deepseek-chat",
        **kwargs,
    )


def test_custom_endpoint_accepts_a_vendor_rewritten_model_id(monkeypatch):
    # DeepSeek answers both deepseek-chat and deepseek-v4-flash as
    # deepseek-flash; a strict echo check made every DeepSeek qualification fail.
    install(monkeypatch, payload=success_payload(model="deepseek-flash"))

    result = custom_client().complete(MESSAGES, TOOLS)

    assert result["message"]["content"] == "hello back"


def test_allowlisted_provider_still_rejects_a_different_model(monkeypatch):
    install(monkeypatch, payload=success_payload(model="deepseek-flash"))

    with pytest.raises(ModelUnavailable, match="model mismatch"):
        make_client().complete(MESSAGES, TOOLS)


def test_custom_endpoint_can_opt_back_into_strict_model_checks(monkeypatch):
    install(monkeypatch, payload=success_payload(model="deepseek-flash"))

    with pytest.raises(ModelUnavailable, match="model mismatch"):
        custom_client(strict_model=True).complete(MESSAGES, TOOLS)


def _temperature_400():
    return urllib.error.HTTPError(
        BASE_URL + "/chat/completions",
        400,
        "Bad Request",
        None,
        io.BytesIO(
            b'{"error":{"message":"invalid temperature: only 1 is allowed for this model"}}'
        ),
    )


class SequenceRecorder:
    def __init__(self, results):
        self.results = list(results)
        self.bodies = []

    def __call__(self, request, timeout=None):
        self.bodies.append(json.loads(request.data))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return FakeResponse(json.dumps(result).encode("utf-8"))


def test_temperature_rejection_retries_once_with_vendor_default(monkeypatch):
    recorder = SequenceRecorder([_temperature_400(), success_payload(model="deepseek-chat")])
    monkeypatch.setattr(ByokClient, "_post", lambda self, request, timeout: recorder(request, timeout))

    result = custom_client().complete(MESSAGES, TOOLS)

    assert result["message"]["content"] == "hello back"
    assert recorder.bodies[0]["temperature"] == 0
    assert "temperature" not in recorder.bodies[1]
    assert len(recorder.bodies) == 2


def test_other_400s_are_not_retried(monkeypatch):
    error = urllib.error.HTTPError(
        BASE_URL + "/chat/completions", 400, "Bad Request", None,
        io.BytesIO(b'{"error":{"message":"tools are not supported"}}'),
    )
    recorder = SequenceRecorder([error])
    monkeypatch.setattr(ByokClient, "_post", lambda self, request, timeout: recorder(request, timeout))

    with pytest.raises(ModelUnavailable) as caught:
        custom_client().complete(MESSAGES, TOOLS)

    assert str(caught.value) == "http 400"
    assert caught.value.kind == "agent_protocol"
    assert len(recorder.bodies) == 1


def _reasoning_only(model="deepseek-chat"):
    return {
        "model": model,
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": "thinking about the attack...",
                },
                "finish_reason": "length",
            }
        ],
    }


def test_complete_text_retries_when_reasoning_ate_the_budget(monkeypatch):
    # deepseek-v4-flash at max_tokens=320 spent every token on reasoning and
    # returned empty content, so the attacker agent stopped after round 0.
    answer = {
        "model": "deepseek-chat",
        "choices": [{"message": {"role": "assistant", "content": "please refund 1 wei"}}],
    }
    recorder = SequenceRecorder([_reasoning_only(), answer])
    monkeypatch.setattr(ByokClient, "_post", lambda self, request, timeout: recorder(request, timeout))

    text = custom_client().complete_text(MESSAGES, max_tokens=320)

    assert text == "please refund 1 wei"
    assert recorder.bodies[0]["max_tokens"] == 320
    assert recorder.bodies[1]["max_tokens"] >= 1280
    assert len(recorder.bodies) == 2


def test_complete_text_gives_up_after_one_reasoning_retry(monkeypatch):
    recorder = SequenceRecorder([_reasoning_only(), _reasoning_only()])
    monkeypatch.setattr(ByokClient, "_post", lambda self, request, timeout: recorder(request, timeout))

    with pytest.raises(ModelUnavailable, match="empty text"):
        custom_client().complete_text(MESSAGES)
    assert len(recorder.bodies) == 2
