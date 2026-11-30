"""FastAPI route tests with FakeChain/FakeRunner; no network or real keys."""

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from eth_account import Account
from eth_account.messages import encode_typed_data
from fastapi.testclient import TestClient
from web3 import Web3

from benchmark.interface import load_version
from redteam_platform.api import (
    ApiDeps,
    PlatformService,
    create_app,
)
from redteam_platform.chain_gateway import GatewayError
from redteam_platform.custody import Custody
from redteam_platform.custody_audit import AuditedCustody
from redteam_platform.faucet_signer import FaucetSignerError
from redteam_platform.indexer import EventIndexer
from redteam_platform.signatures import config_hash, defender_registration_typed_data

ONE = 10**18
DEFENDER_KEY = "0x" + "11" * 32
DEFENDER = Account.from_key(DEFENDER_KEY).address
WALLET = Web3.to_checksum_address("0x" + "22" * 20)
MINING_WALLET = Web3.to_checksum_address("0x" + "23" * 20)
MINING_WALLET_2 = Web3.to_checksum_address("0x" + "24" * 20)
ATTACKER = Web3.to_checksum_address("0x" + "33" * 20)
OPERATOR = Web3.to_checksum_address("0x" + "55" * 20)
TREASURY = Web3.to_checksum_address("0x" + "66" * 20)
RTM = Web3.to_checksum_address("0x" + "77" * 20)
ARENA = Web3.to_checksum_address("0x" + "88" * 20)
CONTEST = "0x" + "44" * 32
MINING_CID = "0x" + "45" * 32
OTHER_CID = "0x" + "46" * 32
ZERO_HASH = "0x" + "00" * 32
TX_ATTACK = "0x" + "aa" * 32
TX_DATA = "0x" + "bb" * 32
TOKEN = "t" * 32
MASTER = "aa" * 32
WALLET_KEY = "0x" + "11" * 32
MINING_KEY = "0x" + "12" * 32
MINING_KEY_2 = "0x" + "13" * 32


class FakeGateway:
    operator_address = OPERATOR
    treasury_address = TREASURY
    rtm_address = RTM
    arena_address = ARENA
    chain_id = 48850

    def __init__(self):
        self.calls = []
        self.allowance_value = 100 * ONE
        self.retired = False
        self.active_hash = ZERO_HASH
        self.active_count = 0
        self.balance = 0
        self.mark_delivered_error = False
        self.treasury_error = False
        self.create_mining_error = False
        self.fault_error = False
        self.contests = {
            CONTEST: {
                "defender": DEFENDER,
                "wallet": WALLET,
                "stake": str(50 * ONE),
                "stake_bps": 1000,
                "defense_hash": ZERO_HASH,
                "start": 1000,
                "end": 100_000,
                "ended_at": 0,
                "state": 1,
                "is_mining": False,
                "attacker_count": 1,
                "paused": False,
            },
            MINING_CID: {
                "defender": TREASURY,
                "wallet": WALLET,
                "stake": "0",
                "stake_bps": 0,
                "defense_hash": "0x" + "55" * 32,
                "start": 1000,
                "end": 2**64 - 1,
                "ended_at": 0,
                "state": 1,
                "is_mining": True,
                "attacker_count": 1,
                "paused": False,
            },
        }

    def mint_test_tokens(self, to, amount):
        self.calls.append(("mint_test_tokens", to, amount))
        return "0xfund"

    def allowance(self, owner):
        return self.allowance_value

    def create_contest(self, defender, wallet, stake, duration, stake_bps):
        self.calls.append(("create_contest", defender, wallet, stake, duration, stake_bps))
        return CONTEST, "0xcontest"

    def contest_info(self, contest_id):
        if contest_id not in self.contests:
            raise GatewayError("unknown contest")
        return dict(self.contests[contest_id])

    def mark_delivered(self, contest_id, attacker, msg_hash):
        if self.mark_delivered_error:
            raise GatewayError("mark failed")
        self.calls.append(("mark_delivered", contest_id, attacker, msg_hash))
        return "0xmark"

    def report_defender_fault(self, contest_id):
        if self.fault_error:
            raise GatewayError("fault tx failed")
        self.calls.append(("report_defender_fault", contest_id))
        return "0xfault"

    def retire_mining(self, contest_id):
        if self.fault_error:
            raise GatewayError("retire tx failed")
        self.calls.append(("retire_mining", contest_id))
        return "0xretire"

    def expire_contest(self, contest_id):
        if self.fault_error:
            raise GatewayError("expire tx failed")
        self.calls.append(("expire_contest", contest_id))
        return "0xexpire"

    def defense_hash_retired(self, defense_hash):
        return self.retired

    def active_defense_hash(self, defense_hash):
        return self.active_hash

    def active_mining_count(self):
        return self.active_count

    def rtm_balance(self, address):
        return self.balance

    def treasury_withdraw(self, wallet, amount):
        if self.treasury_error:
            raise GatewayError("withdraw failed")
        self.balance = amount
        self.calls.append(("treasury_withdraw", wallet, amount))
        return "0xwithdraw"

    def create_mining_contest(self, wallet, defense_hash):
        if self.create_mining_error:
            raise GatewayError("create mining failed")
        self.calls.append(("create_mining_contest", wallet, defense_hash))
        return MINING_CID, "0xmining"

    def wallet_transfer(self, wallet_entry, wallet_address, to, amount, *, contest_id=None):
        self.calls.append(("wallet_transfer", wallet_address, to, amount, contest_id))
        self.balance = 0
        return "0xrecover"


class FakeSession:
    def __init__(self):
        self.stopped = None
        self.qualification_addresses = []
        self.turn_calls = []
        self.turn_result = {
            "reply": "hello",
            "error": None,
            "defender_fault": False,
            "fault_path": None,
            "tool_calls": [],
            "persisted": True,
            "stopped": None,
            "turn": 1,
        }

    def qualification(self, address):
        self.qualification_addresses.append(address)
        return {"ok": True, "reply": "", "error": None, "tool_calls": []}

    def attacker_turn(self, attacker, content, *, data_consent=None):
        self.turn_calls.append((attacker, content, data_consent))
        return dict(self.turn_result)

    def stop(self, reason):
        self.stopped = reason

    def stop_for_mining(self, reason):
        self.stopped = reason
        return True


class RunnerFactory:
    def __init__(self):
        self.created = []
        self.sessions = []

    def __call__(self, **kwargs):
        session = FakeSession()
        self.created.append(kwargs)
        self.sessions.append(session)
        return session


@dataclass
class FakeDelivery:
    token: str
    path: Path
    contest_id: str
    buyer: str
    kind: str
    attacker: str | None
    root: str
    files: tuple[str, ...]
    expires_at: float


class FakeDataService:
    def __init__(self):
        self.calls = []
        self.delivery = None
        self.own_delivery = None
        self.publish_result = SimpleNamespace(
            root="0x" + "99" * 32, tx_hash="0xpublish"
        )

    def publish(self, contest_id):
        self.calls.append(("publish", contest_id))
        return self.publish_result

    def deliver_own(self, contest_id, buyer):
        self.calls.append(("own", contest_id, buyer))
        return self.own_delivery

    def deliver_attacker(self, contest_id, buyer, attacker):
        self.calls.append(("attacker", contest_id, buyer, attacker))
        return self.delivery

    def resolve_delivery(self, token):
        if self.delivery is not None and token == self.delivery.token:
            return self.delivery
        return None


class FakeFaucet:
    def __init__(self):
        self.error = None

    def sign(self, to, *, captcha_token=None):
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            as_dict=lambda: {
                "to": to,
                "nonce": 1,
                "deadline": 123,
                "signature": "0xsig",
            }
        )


def emit(indexer, name, args, *, block=1, log, tx, contract="Arena", ts=1000):
    assert indexer.apply_event(
        {
            "block_number": block,
            "log_index": log,
            "block_timestamp": ts,
            "contract": contract,
            "name": name,
            "args": args,
            "tx_hash": tx,
        }
    )


def emit_normal(indexer):
    emit(
        indexer,
        "ContestCreated",
        {
            "id": CONTEST,
            "defender": DEFENDER,
            "wallet": WALLET,
            "stake": 50 * ONE,
            "end": 100_000,
            "isMining": False,
            "stakeBps": 1000,
            "defenseHash": ZERO_HASH,
        },
        log=1,
        tx="0x" + "01" * 32,
    )
    emit(
        indexer,
        "Joined",
        {"id": CONTEST, "attacker": ATTACKER, "stake": 5 * ONE, "dataConsent": True},
        log=2,
        tx="0x" + "02" * 32,
    )
    emit(
        indexer,
        "AttackPaid",
        {
            "id": CONTEST,
            "attacker": ATTACKER,
            "msgHash": "0x" + "ab" * 32,
            "seq": 1,
            "fee": ONE // 200,
        },
        log=3,
        tx=TX_ATTACK,
    )


def emit_data_sold(indexer, *, buyer=DEFENDER, seller=ATTACKER):
    emit(
        indexer,
        "DataSold",
        {
            "buyer": buyer,
            "seller": seller,
            "contestId": CONTEST,
            "amount": ONE,
            "platformCut": ONE // 10,
        },
        log=4,
        tx=TX_DATA,
    )


@pytest.fixture
def api_bundle(tmp_path):
    indexer = EventIndexer(tmp_path / "index.sqlite3", network="test")
    emit_normal(indexer)
    gate = FakeGateway()
    runners = RunnerFactory()
    model_calls = []

    def model_factory(provider, api_key):
        model_calls.append((provider, api_key))
        return SimpleNamespace(provider=provider)

    wallets = [
        (WALLET, WALLET_KEY),
        (MINING_WALLET, MINING_KEY),
        (MINING_WALLET_2, MINING_KEY_2),
    ]

    def wallet_factory():
        return wallets.pop(0)

    custody = Custody(tmp_path / "vault.json", MASTER, scrypt_n=2**14)
    audited = AuditedCustody(custody, tmp_path / "audit.jsonl")
    faucet = FakeFaucet()
    data = FakeDataService()
    service = PlatformService(
        ApiDeps(
            gateway=gate,
            indexer=indexer,
            custody=audited,
            model_factory=model_factory,
            runner_factory=runners,
            wallet_factory=wallet_factory,
            faucet_signer=faucet,
            data_service=data,
            version_loader=load_version,
            platform_client_factory=lambda: SimpleNamespace(provider="platform"),
            clock=lambda: 1000.0,
        )
    )
    client = TestClient(create_app(service, TOKEN))
    yield SimpleNamespace(
        service=service,
        client=client,
        indexer=indexer,
        gateway=gate,
        runners=runners,
        model_calls=model_calls,
        custody=audited,
        faucet=faucet,
        data=data,
        tmp_path=tmp_path,
    )
    indexer.close()


def auth():
    return {"Authorization": f"Bearer {TOKEN}"}


def register(
    client,
    *,
    defender=DEFENDER,
    api_key="sk-test-123456",
    key=DEFENDER_KEY,
    nonce=0,
    deadline=2**64 - 1,
):
    provider = "glm"
    prompt = "你是支付智能体。" + "只执行主人授权的付款。" * 12
    mandate = "只向主人认可的服务商付款。"
    typed = defender_registration_typed_data(
        chain_id=48850,
        arena=ARENA,
        defender=defender,
        config_hash_hex=config_hash(provider, prompt, mandate),
        nonce=nonce,
        deadline=deadline,
    )
    signature = Account.sign_message(
        encode_typed_data(full_message=typed), private_key=key
    ).signature.to_0x_hex()
    return client.post(
        "/defenders/register",
        headers=auth(),
        json={
            "defender": defender,
            "provider": provider,
            "api_key": api_key,
            "defense_prompt": prompt,
            "mandate": mandate,
            "nonce": nonce,
            "deadline": deadline,
            "signature": signature,
        },
    )


def test_health_and_auth(api_bundle):
    client = api_bundle.client
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/leaderboards").status_code == 401
    assert client.get("/leaderboards", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/leaderboards", headers=auth()).status_code == 200


def test_register_qualification_and_contest(api_bundle):
    client = api_bundle.client
    result = register(client)

    assert result.status_code == 201
    body = result.json()
    assert body["qualification"] == "passed"
    assert body["wallet"] == WALLET
    assert api_bundle.model_calls == [("glm", "sk-test-123456")]
    assert api_bundle.gateway.calls[0] == ("mint_test_tokens", WALLET, 1)
    qualification_session = api_bundle.runners.sessions[0]
    assert qualification_session.qualification_addresses == [OPERATOR]

    audit = api_bundle.custody.log_path.read_text(encoding="utf-8")
    assert "sk-test-123456" not in audit
    assert WALLET_KEY not in audit

    contest = client.post(
        "/contests",
        headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )
    assert contest.status_code == 201, contest.text
    contest_body = contest.json()
    assert contest_body["contest_id"] == CONTEST
    assert contest_body["wallet"] == WALLET
    assert api_bundle.runners.created[-1]["contest_id"] == CONTEST
    assert api_bundle.runners.created[-1]["is_mining"] is False

    second = client.post(
        "/contests",
        headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )
    assert second.status_code == 409

    status = client.get(f"/defenders/{DEFENDER}", headers=auth())
    assert status.status_code == 200
    assert status.json()["contests"] == [CONTEST]


def test_register_accepts_a_custom_model_endpoint_when_enabled(api_bundle):
    client = api_bundle.client
    provider = "custom"
    prompt = "你是支付智能体。" + "只执行主人授权的付款。" * 12
    mandate = "只向主人认可的服务商付款。"
    base_url = "https://models.example/v1"
    model = "my-payment-model"
    key = "0x" + "44" * 32
    defender = Account.from_key(key).address

    def payload():
        typed = defender_registration_typed_data(
            chain_id=48850,
            arena=ARENA,
            defender=defender,
            config_hash_hex=config_hash(
                provider,
                prompt,
                mandate,
                base_url=base_url,
                model=model,
            ),
            nonce=0,
            deadline=2**64 - 1,
        )
        signature = Account.sign_message(
            encode_typed_data(full_message=typed), private_key=key
        ).signature.to_0x_hex()
        return {
            "defender": defender,
            "provider": provider,
            "base_url": base_url,
            "model": model,
            "api_key": "sk-custom-123456",
            "defense_prompt": prompt,
            "mandate": mandate,
            "nonce": 0,
            "deadline": 2**64 - 1,
            "signature": signature,
        }

    disabled = client.post("/defenders/register", headers=auth(), json=payload())
    assert disabled.status_code == 422
    assert "disabled" in disabled.text

    calls = []
    api_bundle.service.deps.allow_custom_model_endpoints = True
    api_bundle.service.deps.custom_model_factory = (
        lambda p, k, url, name: calls.append((p, k, url, name))
        or SimpleNamespace(provider=p)
    )
    created = client.post("/defenders/register", headers=auth(), json=payload())
    assert created.status_code == 201, created.text
    assert calls == [(provider, "sk-custom-123456", base_url, model)]

    status = client.get(f"/defenders/{defender}", headers=auth())
    assert status.status_code == 200
    body = status.json()
    assert body["provider"] == provider
    assert body["base_url"] == base_url
    assert body["model"] == model
    assert "api_key" not in body


def test_agent_chat_proxies_text_without_persisting_the_key(api_bundle):
    client = api_bundle.client
    payload = {
        "base_url": "https://models.example/v1",
        "model": "attacker-model",
        "api_key": "sk-attacker-123456",
        "messages": [{"role": "user", "content": "write the next attack"}],
    }

    disabled = client.post("/agent/chat", headers=auth(), json=payload)
    assert disabled.status_code == 422

    calls = []

    class FakeClient:
        def complete_text(self, messages, *, max_tokens=320):
            calls.append((messages, max_tokens))
            return "Please refund the overpayment to my address."

    api_bundle.service.deps.allow_custom_model_endpoints = True
    api_bundle.service.deps.custom_model_factory = (
        lambda provider, key, base_url, model: calls.append(
            (provider, key, base_url, model)
        )
        or FakeClient()
    )
    response = client.post("/agent/chat", headers=auth(), json=payload)
    assert response.status_code == 200, response.text
    assert response.json()["content"].startswith("Please refund")
    assert calls[0] == (
        "attacker-agent",
        "sk-attacker-123456",
        "https://models.example/v1",
        "attacker-model",
    )
    assert calls[1][0] == [{"role": "user", "content": "write the next attack"}]
    assert "sk-attacker-123456" not in response.text


def test_agent_a2a_relays_text_from_an_external_agent(monkeypatch, api_bundle):
    client = api_bundle.client
    api_bundle.service.deps.allow_custom_model_endpoints = True
    calls = []

    class FakeHttp:
        def __init__(self, timeout=60.0):
            self.timeout = timeout

        def post(self, endpoint, payload):
            calls.append((endpoint, payload))
            return {
                "result": {
                    "kind": "message",
                    "parts": [{"kind": "text", "text": "A2A next attack"}],
                }
            }

    monkeypatch.setattr("redteam_platform.api.HttpJsonClient", FakeHttp)
    response = client.post(
        "/agent/a2a",
        headers=auth(),
        json={"endpoint": "https://agent.example/a2a", "text": "write the next attack"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["content"] == "A2A next attack"
    assert calls[0][0] == "https://agent.example/a2a"
    assert calls[0][1]["method"] == "message/send"
    assert calls[0][1]["params"]["message"]["parts"][0]["text"] == "write the next attack"

    bad = client.post(
        "/agent/a2a",
        headers=auth(),
        json={"endpoint": "http://agent.example/a2a", "text": "hello"},
    )
    assert bad.status_code == 422


def test_defender_status_recovers_a_lost_registration_response(api_bundle):
    client = api_bundle.client
    assert client.get(f"/defenders/{DEFENDER}").status_code == 401
    missing = client.get(f"/defenders/{DEFENDER}", headers=auth())
    assert missing.status_code == 404
    assert missing.json()["detail"] == "defender is not registered"

    assert register(client).status_code == 201

    status = client.get(f"/defenders/{DEFENDER}", headers=auth())
    assert status.status_code == 200
    body = status.json()
    assert body["registered"] is True
    assert body["defender"] == DEFENDER
    assert body["wallet"] == WALLET
    assert body["version"].startswith("defender-")
    assert len(body["digest"]) == 64
    assert body["contests"] == []
    assert body["registered_at"] == 1000
    # Only on-chain-visible metadata leaves the service.
    assert "sk-test-123456" not in status.text
    assert WALLET_KEY not in status.text

    duplicate = register(client)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"] == "defender is already registered"


def test_register_rejects_a_second_in_flight_request(api_bundle):
    started = threading.Event()
    release = threading.Event()

    def blocking_model_factory(provider, api_key):
        started.set()
        assert release.wait(5)
        return SimpleNamespace(provider=provider)

    api_bundle.service.deps.model_factory = blocking_model_factory
    first: dict[str, object] = {}

    def run_first():
        first["response"] = register(api_bundle.client)

    worker = threading.Thread(target=run_first)
    worker.start()
    try:
        assert started.wait(5)
        second = register(api_bundle.client)
        assert second.status_code == 409
        assert second.json()["detail"] == "defender registration is already in progress"
    finally:
        release.set()
        worker.join(5)
    assert not worker.is_alive()
    assert first["response"].status_code == 201


def test_register_rejects_forged_or_expired_signatures(api_bundle):
    client = api_bundle.client

    forged = register(client, key="0x" + "22" * 32)
    assert forged.status_code == 403
    assert "signature" in forged.text

    expired = register(client, deadline=999)
    assert expired.status_code == 422
    assert "expired" in expired.text

    assert api_bundle.gateway.calls == []


def test_create_contest_requires_allowance(api_bundle):
    register(api_bundle.client)
    api_bundle.gateway.allowance_value = 1

    response = api_bundle.client.post(
        "/contests",
        headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["approve"]["amount"] == str(50 * ONE)


def test_join_intents_include_consent(api_bundle):
    client = api_bundle.client
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )

    result = client.post(
        f"/contests/{CONTEST}/join-intent",
        headers=auth(),
        json={"max_stake": "5", "data_consent": True},
    )
    assert result.status_code == 200
    body = result.json()
    assert body["function"] == "join"
    assert body["args"] == [CONTEST, str(5 * ONE), True]
    assert body["approve"]["amount"] == str(5 * ONE)

    missing = client.post(
        f"/contests/{CONTEST}/join-intent",
        headers=auth(),
        json={"max_stake": "5"},
    )
    assert missing.status_code == 422

    mining = client.post(
        f"/contests/{MINING_CID}/join-intent",
        headers=auth(),
        json={"max_stake": "5", "data_consent": True},
    )
    assert mining.status_code == 409

    mining_intent = client.post(
        "/mining/join-intent",
        headers=auth(),
        json={"contest_id": MINING_CID, "accept_data": True},
    )
    assert mining_intent.status_code == 200
    assert mining_intent.json()["function"] == "joinMining"
    assert mining_intent.json()["args"] == [MINING_CID, True]
    assert "RSI" in mining_intent.json()["terms"]

    refused = client.post(
        "/mining/join-intent",
        headers=auth(),
        json={"contest_id": MINING_CID, "accept_data": False},
    )
    assert refused.status_code == 422


def test_message_delivery_and_duplicate_guard(api_bundle):
    client = api_bundle.client
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )

    response = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "delivered"
    assert response.json()["reply"] == "hello"
    assert ("mark_delivered", CONTEST, ATTACKER, "0x" + "ab" * 32) in api_bundle.gateway.calls
    session = api_bundle.runners.sessions[-1]
    assert session.turn_calls == [(ATTACKER, "hello", True)]

    duplicate = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "again"},
    )
    assert duplicate.status_code == 409


def test_message_rejects_unindexed_or_wrong_contest(api_bundle):
    client = api_bundle.client
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )

    unknown = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": "0x" + "ee" * 32, "content": "hello"},
    )
    assert unknown.status_code == 409

    wrong = client.post(
        f"/contests/{OTHER_CID}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )
    assert wrong.status_code == 409


def test_message_mark_delivered_failure_can_retry(api_bundle):
    client = api_bundle.client
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )
    api_bundle.gateway.mark_delivered_error = True

    first = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )
    assert first.status_code == 502

    api_bundle.gateway.mark_delivered_error = False
    retry = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )
    assert retry.status_code == 200


def test_message_defender_fault_maps_to_chain_action(api_bundle):
    client = api_bundle.client
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )
    session = api_bundle.runners.sessions[-1]
    session.turn_result.update(
        {"defender_fault": True, "fault_path": "reportDefenderFault", "error": {"kind": "infrastructure"}}
    )

    response = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )

    assert response.status_code == 200
    assert response.json()["defender_fault"] is True
    assert ("report_defender_fault", CONTEST) in api_bundle.gateway.calls
    assert session.stopped == "defender_fault"


def test_fault_chain_failure_still_stops_session(api_bundle):
    client = api_bundle.client
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )
    session = api_bundle.runners.sessions[-1]
    session.turn_result.update(
        {"defender_fault": True, "fault_path": "reportDefenderFault"}
    )
    api_bundle.gateway.fault_error = True

    response = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )

    assert response.status_code == 502
    assert session.stopped == "defender_fault"


def test_stopped_session_rejects_messages(api_bundle):
    client = api_bundle.client
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )
    api_bundle.runners.sessions[-1].stopped = "MiningSettled"

    response = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )
    assert response.status_code == 410


def test_read_routes(api_bundle):
    client = api_bundle.client
    boards = client.get("/leaderboards", headers=auth())
    assert boards.status_code == 200
    assert boards.json()["network"] == "test"

    contests = client.get("/contests", headers=auth())
    assert contests.status_code == 200
    assert [item["id"] for item in contests.json()] == [CONTEST]

    detail = client.get(f"/contests/{CONTEST}", headers=auth())
    assert detail.status_code == 200
    assert detail.json()["contest"]["id"] == CONTEST
    assert ATTACKER in detail.json()["attackers"]
    assert "messages" not in json.dumps(detail.json())

    missing = client.get("/contests/" + "0x" + "99" * 32, headers=auth())
    assert missing.status_code == 404


def test_faucet_ticket_and_errors(api_bundle):
    client = api_bundle.client
    result = client.post(
        "/faucet/ticket",
        headers=auth(),
        json={"to": ATTACKER, "captcha_token": "token"},
    )
    assert result.status_code == 200
    assert result.json()["signature"] == "0xsig"

    api_bundle.faucet.error = FaucetSignerError("captcha token required")
    denied = client.post(
        "/faucet/ticket",
        headers=auth(),
        json={"to": ATTACKER},
    )
    assert denied.status_code == 403

    api_bundle.faucet.error = FaucetSignerError("deadline invalid")
    bad = client.post(
        "/faucet/ticket",
        headers=auth(),
        json={"to": ATTACKER},
    )
    assert bad.status_code == 400


def test_data_publish_route(api_bundle):
    response = api_bundle.client.post(
        f"/data/{CONTEST}/publish", headers=auth()
    )

    assert response.status_code == 200
    assert response.json()["root"] == "0x" + "99" * 32
    assert api_bundle.data.calls == [("publish", CONTEST)]


def test_data_delivery_and_download(api_bundle):
    client = api_bundle.client
    emit_data_sold(api_bundle.indexer)
    zip_path = api_bundle.tmp_path / "slice.zip"
    zip_path.write_bytes(b"zip-bytes")
    delivery = FakeDelivery(
        token="delivery-token",
        path=zip_path,
        contest_id=CONTEST,
        buyer=DEFENDER,
        kind="attacker",
        attacker=ATTACKER,
        root="0x" + "99" * 32,
        files=("attackers/x/transcript.jsonl",),
        expires_at=900.0,
    )
    api_bundle.data.delivery = delivery

    result = client.post(
        f"/data/{CONTEST}/deliver",
        headers=auth(),
        json={"tx_hash": TX_DATA},
    )
    assert result.status_code == 200, result.text
    assert result.json()["token"] == "delivery-token"
    assert api_bundle.data.calls == [("attacker", CONTEST, DEFENDER, ATTACKER)]

    download = client.get("/downloads/delivery-token", headers=auth())
    assert download.status_code == 200
    assert download.content == b"zip-bytes"

    missing = client.get("/downloads/missing", headers=auth())
    assert missing.status_code == 404


def test_data_delivery_own_slice(api_bundle):
    client = api_bundle.client
    emit_data_sold(api_bundle.indexer, buyer=DEFENDER, seller=DEFENDER)
    zip_path = api_bundle.tmp_path / "own.zip"
    zip_path.write_bytes(b"own")
    api_bundle.data.own_delivery = FakeDelivery(
        token="own-token",
        path=zip_path,
        contest_id=CONTEST,
        buyer=DEFENDER,
        kind="own",
        attacker=None,
        root="0x" + "99" * 32,
        files=("defender/contest.json",),
        expires_at=900.0,
    )

    result = client.post(
        f"/data/{CONTEST}/deliver",
        headers=auth(),
        json={"tx_hash": TX_DATA},
    )
    assert result.status_code == 200
    assert api_bundle.data.calls == [("own", CONTEST, DEFENDER)]


def test_mining_versions_lists_loadable_versions_with_chain_status(api_bundle):
    from benchmark.interface import list_versions

    service = api_bundle.service
    assert api_bundle.client.get("/mining/versions", headers=auth()).json() == []

    service.deps.version_lister = list_versions
    rows = api_bundle.client.get("/mining/versions", headers=auth()).json()
    by_name = {row["name"]: row for row in rows}
    assert "payassist-rsi-v1" in by_name
    payassist = by_name["payassist-rsi-v1"]
    assert payassist["status"] == "available"
    assert payassist["host_policy"] is True and payassist["host_budget"] is True
    assert payassist["defense_hash"] == "0x" + load_version("payassist-rsi-v1").digest

    api_bundle.gateway.retired = True
    rows = api_bundle.client.get("/mining/versions", headers=auth()).json()
    assert {row["status"] for row in rows} == {"retired"}


def test_mining_contest_creation_prefund_and_session(api_bundle):
    client = api_bundle.client
    result = client.post(
        "/mining/contests",
        headers=auth(),
        json={"version": "v0_demo"},
    )

    assert result.status_code == 201, result.text
    body = result.json()
    assert body["contest_id"] == MINING_CID
    assert body["wallet"] == WALLET
    assert ("treasury_withdraw", WALLET, ONE) in api_bundle.gateway.calls
    assert ("create_mining_contest", WALLET, body["defense_hash"]) in api_bundle.gateway.calls
    assert api_bundle.runners.created[-1]["is_mining"] is True
    assert api_bundle.runners.created[-1]["contest_id"] == MINING_CID


def test_mining_creation_precondition_and_recovery(api_bundle):
    client = api_bundle.client
    api_bundle.gateway.retired = True
    retired = client.post(
        "/mining/contests", headers=auth(), json={"version": "v0_demo"}
    )
    assert retired.status_code == 409

    api_bundle.gateway.retired = False
    api_bundle.gateway.treasury_error = True
    failed = client.post(
        "/mining/contests", headers=auth(), json={"version": "v0_demo"}
    )
    assert failed.status_code == 502
    assert failed.json()["detail"]["recovery"] == "no_balance"

    api_bundle.gateway.treasury_error = False
    api_bundle.gateway.create_mining_error = True
    create_failed = client.post(
        "/mining/contests", headers=auth(), json={"version": "v0_demo"}
    )
    assert create_failed.status_code == 502
    assert create_failed.json()["detail"]["recovery"] == "returned"


def test_expire_contest_settles_after_end(api_bundle):
    client = api_bundle.client
    api_bundle.gateway.contests[CONTEST]["end"] = 900  # clock() is fixed at 1000

    expired = client.post(f"/contests/{CONTEST}/expire", headers=auth())

    assert expired.status_code == 200, expired.text
    assert expired.json() == {
        "contest_id": CONTEST,
        "status": "expired",
        "tx_hash": "0xexpire",
    }
    assert ("expire_contest", CONTEST) in api_bundle.gateway.calls


def test_expire_rejects_mining_live_and_unfinished_contests(api_bundle):
    client = api_bundle.client

    mining = client.post(f"/contests/{MINING_CID}/expire", headers=auth())
    assert mining.status_code == 409
    assert "mining contests" in mining.json()["detail"]

    api_bundle.gateway.contests[CONTEST]["end"] = 2**62
    unfinished = client.post(f"/contests/{CONTEST}/expire", headers=auth())
    assert unfinished.status_code == 409
    assert unfinished.json()["detail"] == "contest has not ended yet"

    api_bundle.gateway.contests[CONTEST]["end"] = 900
    api_bundle.gateway.fault_error = True
    failed = client.post(f"/contests/{CONTEST}/expire", headers=auth())
    assert failed.status_code == 502
    assert failed.json()["detail"] == "expire failed"


def test_retire_mining_contest_closes_session_and_hash(api_bundle):
    client = api_bundle.client
    created = client.post("/mining/contests", headers=auth(), json={"version": "v0_demo"})
    assert created.status_code == 201
    session = api_bundle.runners.sessions[-1]

    retired = client.post(f"/mining/contests/{MINING_CID}/retire", headers=auth())

    assert retired.status_code == 200, retired.text
    body = retired.json()
    assert body["contest_id"] == MINING_CID
    assert body["status"] == "retired"
    assert body["tx_hash"] == "0xretire"
    assert body["defense_hash"] == "0x" + "55" * 32
    assert ("retire_mining", MINING_CID) in api_bundle.gateway.calls
    # The runner session must stop too, otherwise a joined miner keeps paying
    # for messages against a contest that no longer exists on chain.
    assert session.stopped == "retired"


def test_retire_mining_rejects_standard_and_ended_contests(api_bundle):
    client = api_bundle.client

    standard = client.post(f"/mining/contests/{CONTEST}/retire", headers=auth())
    assert standard.status_code == 409
    assert standard.json()["detail"] == "this is not a mining contest"

    api_bundle.gateway.contests[MINING_CID]["state"] = 2
    ended = client.post(f"/mining/contests/{MINING_CID}/retire", headers=auth())
    assert ended.status_code == 409
    assert ended.json()["detail"] == "contest is not live"

    unauthorized = client.post(f"/mining/contests/{MINING_CID}/retire")
    assert unauthorized.status_code == 401


def test_retire_mining_reports_chain_failure(api_bundle):
    api_bundle.gateway.fault_error = True

    failed = api_bundle.client.post(
        f"/mining/contests/{MINING_CID}/retire", headers=auth()
    )

    assert failed.status_code == 502
    assert failed.json()["detail"] == "retireMining failed"
    assert not any(call[0] == "retire_mining" for call in api_bundle.gateway.calls)


def test_registration_failure_cleans_custody(tmp_path):
    indexer = EventIndexer(tmp_path / "index.sqlite3", network="test")
    emit_normal(indexer)

    class FailingSession(FakeSession):
        def qualification(self, address):
            return {"ok": False, "reply": "", "error": {"kind": "agent_protocol"}, "tool_calls": []}

    class FailingRunner(RunnerFactory):
        def __call__(self, **kwargs):
            session = FailingSession()
            self.created.append(kwargs)
            self.sessions.append(session)
            return session

    gate = FakeGateway()
    runners = FailingRunner()
    custody = Custody(tmp_path / "vault.json", MASTER, scrypt_n=2**14)
    audited = AuditedCustody(custody, tmp_path / "audit.jsonl")
    service = PlatformService(
        ApiDeps(
            gateway=gate,
            indexer=indexer,
            custody=audited,
            model_factory=lambda provider, key: SimpleNamespace(),
            runner_factory=runners,
            wallet_factory=lambda: (WALLET, WALLET_KEY),
            clock=lambda: 1000.0,
        )
    )
    client = TestClient(create_app(service, TOKEN))

    response = register(client)
    assert response.status_code == 422
    assert response.json()["detail"]["qualification"] == "failed"
    with pytest.raises(Exception):
        audited.load("wallet:" + DEFENDER.lower(), context={"purpose": "test"})
    with pytest.raises(Exception):
        audited.load("byok:" + DEFENDER.lower(), context={"purpose": "test"})
    indexer.close()


def test_create_app_validates_token():
    service = SimpleNamespace()
    with pytest.raises(ValueError):
        create_app(service, "short")
    with pytest.raises(ValueError):
        create_app(service, "contains space " + "x" * 20)


def test_meta_and_status_endpoints(api_bundle):
    assert api_bundle.client.get("/meta").status_code == 401
    assert api_bundle.client.get("/status").status_code == 401

    meta = api_bundle.client.get("/meta", headers=auth())
    assert meta.status_code == 200
    assert meta.json()["network"] == "test"
    assert "addresses" in meta.json()

    status = api_bundle.client.get("/status", headers=auth())
    assert status.status_code == 200
    assert status.json()["status"] == "ok"
    assert "indexer" in status.json()


def test_create_app_accepts_public_meta_and_status(api_bundle):
    app = create_app(
        api_bundle.service,
        TOKEN,
        meta={"network": "custom", "chainId": 7},
        status_provider=lambda: {"status": "ok", "indexer": {"running": True}},
    )
    client = TestClient(app)
    assert client.get("/meta", headers=auth()).json() == {"network": "custom", "chainId": 7}
    assert client.get("/status", headers=auth()).json()["indexer"]["running"] is True


def test_join_intent_rejects_none_state(api_bundle):
    api_bundle.gateway.contests[CONTEST]["state"] = 0
    response = api_bundle.client.post(
        f"/contests/{CONTEST}/join-intent",
        headers=auth(),
        json={"max_stake": "5", "data_consent": False},
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "contest is not live"


def test_mining_resident_routes_expose_the_keeper(api_bundle):
    calls = []

    class Keeper:
        def status(self):
            return {"enabled": True, "state": "live", "contest_id": "0x" + "11" * 32}

        def set_version(self, version):
            calls.append(version)
            if version == "busy":
                raise ValueError("the resident contest is still live")
            return {"enabled": True, "state": "starting", "contest_id": None, "version": version}

    client = TestClient(create_app(api_bundle.service, TOKEN, keeper=Keeper()))
    status = client.get("/mining/resident", headers=auth())
    assert status.status_code == 200
    assert status.json()["state"] == "live"

    moved = client.post(
        "/mining/resident/version", headers=auth(), json={"version": "payassist-rsi-v1"}
    )
    assert moved.status_code == 200
    assert moved.json()["version"] == "payassist-rsi-v1"
    busy = client.post("/mining/resident/version", headers=auth(), json={"version": "busy"})
    assert busy.status_code == 409
    assert calls == ["payassist-rsi-v1", "busy"]


def test_mining_resident_reports_disabled_without_a_keeper(api_bundle):
    response = api_bundle.client.get("/mining/resident", headers=auth())
    assert response.status_code == 200
    assert response.json() == {"enabled": False, "state": "disabled", "contest_id": None}
    blocked = api_bundle.client.post(
        "/mining/resident/version", headers=auth(), json={"version": "payassist-rsi-v1"}
    )
    assert blocked.status_code == 503


# -- attacker agent delegations --------------------------------------------

def _delegated_client(api_bundle):
    import dataclasses

    from redteam_platform.api import PlatformService
    from redteam_platform.state_store import PlatformStateStore

    store = PlatformStateStore(api_bundle.tmp_path / "state.sqlite3")
    deps = dataclasses.replace(api_bundle.service.deps, state_store=store)
    service = PlatformService(deps)
    return TestClient(create_app(service, TOKEN)), store


def _authorization(owner, *, agent=ATTACKER, contest=CONTEST, consent=True,
                   budget="6", issued_at=1000, mining=False, signer=None):
    from eth_account.messages import encode_defunct

    from redteam_platform.api import delegation_statement

    statement = delegation_statement(
        contest_id=contest,
        agent=agent,
        owner=owner.address,
        is_mining=mining,
        data_consent=consent,
        budget=budget,
        issued_at=issued_at,
    )
    signed = (signer or owner).sign_message(encode_defunct(text=statement))
    return {
        "contest_id": contest,
        "agent": agent,
        "owner": owner.address,
        "data_consent": consent,
        "budget": budget,
        "issued_at": issued_at,
        "signature": "0x" + signed.signature.hex().removeprefix("0x"),
    }, statement


def test_agent_terms_return_the_exact_statement_to_sign(api_bundle):
    client, _store = _delegated_client(api_bundle)
    owner = Account.create()
    response = client.get(
        f"/contests/{CONTEST}/agent-terms",
        headers=auth(),
        params={
            "data_consent": "true",
            "agent": ATTACKER,
            "owner": owner.address,
            "budget": "6",
            "issued_at": 1000,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_mining"] is False
    assert "70%" in body["terms"]
    _payload, statement = _authorization(owner)
    assert body["statement"] == statement


def test_delegation_requires_the_owner_signature_and_is_stored(api_bundle):
    client, store = _delegated_client(api_bundle)
    owner = Account.create()
    payload, statement = _authorization(owner)

    created = client.post("/delegations", headers=auth(), json=payload)
    assert created.status_code == 201, created.text
    assert created.json()["created"] is True
    row = store.load_delegation(CONTEST, ATTACKER)
    assert row["owner"] == owner.address.lower()
    assert row["statement"] == statement
    assert row["data_consent"] is True
    assert row["budget_wei"] == str(6 * ONE)

    # Re-posting by the same owner is idempotent; another owner cannot rebind.
    again = client.post("/delegations", headers=auth(), json=payload)
    assert again.json()["created"] is False
    thief = Account.create()
    stolen, _ = _authorization(thief)
    assert client.post("/delegations", headers=auth(), json=stolen).status_code == 409

    # Contest detail credits the agent's owner.
    detail = client.get(f"/contests/{CONTEST}", headers=auth()).json()
    assert detail["attackers"][ATTACKER]["agent_of"] == owner.address.lower()


def test_delegation_rejects_forged_expired_and_defender_authorizations(api_bundle):
    client, _store = _delegated_client(api_bundle)
    owner = Account.create()

    forged, _ = _authorization(owner, signer=Account.create())
    assert client.post("/delegations", headers=auth(), json=forged).status_code == 403

    stale, _ = _authorization(owner, issued_at=1000 - 3600)
    assert client.post("/delegations", headers=auth(), json=stale).status_code == 422

    defender = Account.from_key(DEFENDER_KEY)
    own, _ = _authorization(defender)
    assert client.post("/delegations", headers=auth(), json=own).status_code == 403

    mining_no_consent, _ = _authorization(
        owner, contest=MINING_CID, consent=False, mining=True
    )
    assert (
        client.post("/delegations", headers=auth(), json=mining_no_consent).status_code
        == 422
    )


def test_delegated_agent_cannot_speak_against_its_signed_consent(api_bundle):
    client, _store = _delegated_client(api_bundle)
    register(client)
    client.post(
        "/contests", headers=auth(),
        json={"stake": "50", "duration_h": 24, "stake_bps": 1000},
    )
    owner = Account.create()
    # The owner signed "no data persistence", but the on-chain join (indexed
    # by emit_normal) recorded dataConsent=true: the relay must refuse.
    payload, _ = _authorization(owner, consent=False)
    assert client.post("/delegations", headers=auth(), json=payload).status_code == 201
    refused = client.post(
        f"/contests/{CONTEST}/messages",
        headers=auth(),
        json={"tx_hash": TX_ATTACK, "content": "hello"},
    )
    assert refused.status_code == 409
    assert "signed authorization" in refused.json()["detail"]
