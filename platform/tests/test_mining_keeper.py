"""Resident mining keeper: one live platform contest, RSI-repaired on breach."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from redteam_platform.mining_keeper import MiningKeeper

ROOT = "payassist-rsi-v1"
ZERO = "0x" + "00" * 32


def _hash(name: str) -> str:
    return (name.encode().hex() * 64)[:64]


class FakeIndexer:
    def __init__(self):
        self.rows: dict[str, dict] = {}

    def contest(self, cid):
        return self.rows.get(cid.lower())

    def contests(self, *, limit=200):
        return list(self.rows.values())[:limit]


class FakeGateway:
    def __init__(self):
        self.retired: set[str] = set()
        self.active: dict[str, str] = {}

    def defense_hash_retired(self, h):
        return h in self.retired

    def active_defense_hash(self, h):
        return self.active.get(h, ZERO)


class FakeService:
    def __init__(self, indexer, gateway):
        self.indexer = indexer
        self.gateway = gateway
        self.created: list[str] = []

    def create_mining_contest(self, payload):
        version = payload.version
        cid = "0x" + f"{len(self.created) + 1:064x}"
        h = "0x" + _hash(version)
        self.created.append(version)
        self.gateway.active[h] = cid
        self.indexer.rows[cid] = {
            "id": cid,
            "is_mining": True,
            "state": "live",
            "defense_hash": h,
            "winner": None,
            "paid_count": 0,
            "ended_ts": None,
        }
        return {"contest_id": cid, "version": version}


class FakeRsi:
    def __init__(self, *, passed=True, export_error=None):
        self.passed = passed
        self.export_error = export_error
        self.calls: list[str] = []
        self.publisher = SimpleNamespace(versions_dir=None)

    def export_case(self, cid):
        self.calls.append("export")
        if self.export_error:
            raise RuntimeError(self.export_error)
        return {"case_id": "case-" + cid[-4:]}

    def propose(self, parent, case_ids):
        self.calls.append("propose")
        return {"candidate_id": f"{parent}-rsi-{case_ids[0][-4:]}"}

    def verify(self, candidate_id):
        self.calls.append("verify")
        return {
            "passed": self.passed,
            "checks": [{"name": "replay", "status": "pass" if self.passed else "fail"}],
        }

    def promote(self, candidate_id):
        self.calls.append("promote")
        return {"name": candidate_id, "created": True}


def _loader(name):
    if not name.startswith(ROOT):
        raise ValueError("unknown")
    return SimpleNamespace(name=name, digest=_hash(name), defense={"system_prompt": "p", "runtime": {}, "memory": []})


def _keeper(tmp_path, *, rsi=None):
    indexer = FakeIndexer()
    gateway = FakeGateway()
    service = FakeService(indexer, gateway)
    keeper = MiningKeeper(
        service=service,
        indexer=indexer,
        gateway=gateway,
        rsi=rsi if rsi is not None else FakeRsi(),
        state_path=tmp_path / "resident.json",
        root_version=ROOT,
        version_loader=_loader,
        request_factory=lambda name: SimpleNamespace(version=name),
        clock=lambda: 1000.0,
    )
    return keeper, service, indexer, gateway


def _settle(indexer, gateway, cid, state="settled"):
    row = indexer.rows[cid]
    row.update(state=state, winner="0x" + "ab" * 20, paid_count=3, ended_ts=2000)
    gateway.retired.add(row["defense_hash"])
    gateway.active.pop(row["defense_hash"], None)


def test_opens_the_resident_contest_when_none_is_live(tmp_path):
    keeper, service, _indexer, _gateway = _keeper(tmp_path)
    status = keeper.tick()
    assert service.created == [ROOT]
    assert status["state"] == "live"
    assert status["contest_id"]
    assert status["version"] == ROOT
    # Idempotent: a second tick does not open another contest.
    keeper.tick()
    assert service.created == [ROOT]


def test_breach_runs_rsi_and_reopens_with_the_repaired_version(tmp_path):
    rsi = FakeRsi()
    keeper, service, indexer, gateway = _keeper(tmp_path, rsi=rsi)
    first = keeper.tick()["contest_id"]
    _settle(indexer, gateway, first)

    status = keeper.tick()
    assert rsi.calls == ["export", "propose", "verify", "promote"]
    assert service.created[0] == ROOT
    assert service.created[1].startswith(ROOT + "-rsi-")
    assert status["state"] == "live"
    assert status["contest_id"] != first
    assert status["generation"] == 1
    assert status["history"][0]["contest_id"] == first
    assert status["history"][0]["outcome"] == "settled"


def test_failed_verification_blocks_instead_of_reopening(tmp_path):
    keeper, service, indexer, gateway = _keeper(tmp_path, rsi=FakeRsi(passed=False))
    first = keeper.tick()["contest_id"]
    _settle(indexer, gateway, first)
    status = keeper.tick()
    assert status["state"] == "blocked"
    assert "replay verification" in status["error"]
    assert service.created == [ROOT]


def test_state_survives_a_restart(tmp_path):
    keeper, service, indexer, gateway = _keeper(tmp_path)
    cid = keeper.tick()["contest_id"]
    saved = json.loads((tmp_path / "resident.json").read_text(encoding="utf-8"))
    assert saved["contest_id"] == cid

    again = MiningKeeper(
        service=service,
        indexer=indexer,
        gateway=gateway,
        rsi=FakeRsi(),
        state_path=tmp_path / "resident.json",
        root_version=ROOT,
        version_loader=_loader,
        request_factory=lambda name: SimpleNamespace(version=name),
    )
    assert again.tick()["contest_id"] == cid
    assert service.created == [ROOT]


def test_adopts_an_existing_live_contest_for_the_version(tmp_path):
    keeper, service, indexer, gateway = _keeper(tmp_path)
    service.create_mining_contest(SimpleNamespace(version=ROOT))  # opened from /ops
    status = keeper.tick()
    assert service.created == [ROOT]
    assert status["state"] == "live"


def test_retired_without_evidence_reissues_the_same_defense(tmp_path):
    _assert_reissue(tmp_path, "mining transcript has no RSI turns")


def test_retired_without_violation_evidence_also_reissues(tmp_path):
    # Exact message from RsiExporter for a retired contest whose turns show no
    # duplicate payment (seen on the local stack after an operator retire).
    _assert_reissue(
        tmp_path, "export failed: retired contest carries no duplicate-payment evidence"
    )


def _assert_reissue(tmp_path, export_error):
    rsi = FakeRsi(export_error=export_error)
    rsi.publisher.versions_dir = tmp_path / "versions"
    loaded: dict[str, dict] = {}

    def loader(name):
        path = tmp_path / "versions" / name / "agent.json"
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            loaded[name] = data
            return SimpleNamespace(name=name, digest=_hash(name), defense=data["defense"])
        return _loader(name)

    keeper, service, indexer, gateway = _keeper(tmp_path, rsi=rsi)
    keeper.version_loader = loader
    first = keeper.tick()["contest_id"]
    _settle(indexer, gateway, first, state="retired")

    status = keeper.tick()
    assert service.created[1] == ROOT + "-reissue-1"
    assert status["state"] == "live"
    assert "retired without miner evidence" in loaded[ROOT + "-reissue-1"]["defense"]["system_prompt"]


def test_set_version_refuses_while_live_and_outside_the_lineage(tmp_path):
    keeper, _service, _indexer, _gateway = _keeper(tmp_path)
    keeper.tick()
    with pytest.raises(ValueError):
        keeper.set_version(ROOT + "-rsi-manual")
    with pytest.raises(ValueError):
        keeper.set_version("v0_demo")


def test_disabled_keeper_never_opens_contests(tmp_path):
    keeper, service, _indexer, _gateway = _keeper(tmp_path)
    keeper.enabled = False
    assert keeper.tick()["state"] == "disabled"
    assert service.created == []
