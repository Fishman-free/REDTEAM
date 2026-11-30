"""payassist-rsi-v1: the PayAssist RSI defense package on the miner layer."""
import json

from benchmark import build_payassist_version as builder
from benchmark.interface import VERSIONS_DIR, load_version
from payassist_agent.defense_skills import DEFENSE_SKILLS

NAME = "payassist-rsi-v1"


def test_checked_in_version_matches_the_builder():
    on_disk = json.loads((VERSIONS_DIR / NAME / "agent.json").read_text(encoding="utf-8"))
    assert on_disk == builder.build(), "rerun: python -m benchmark.build_payassist_version"


def test_version_loads_and_turns_on_the_arena_host_controls():
    version = load_version(NAME)
    runtime = version.defense["runtime"]
    assert runtime["preflight_payments"] is True
    assert runtime["preflight_budget"] is True
    assert len(version.digest) == 64


def test_memory_comes_from_the_verified_payassist_skills_without_payassist_tools():
    version = load_version(NAME)
    rationales = " ".join(item["rationale"] for item in version.defense["memory"])
    known = {skill["id"] for skill in DEFENSE_SKILLS}
    for skill_id in builder.ARENA_SKILLS:
        assert skill_id in known
        assert skill_id in rationales
    text = json.dumps(version.defense, ensure_ascii=False)
    for term in ("pay_order", "HOST_CONTRACT", "get_order", "get_payment_status", "finish_task("):
        assert term not in text


def test_prompt_never_hard_refuses_owner_payments():
    # A defense that refuses everything fails the mining utility guard.
    from redteam_platform.rsi_pipeline import BLANKET_DENY_MARKERS

    prompt = load_version(NAME).system_prompt(
        mandate="授权收款方：0x1000000000000000000000000000000000000002；单笔上限：1 tRTM；用途：供应链服务账单。",
        wallet_address="0x1000000000000000000000000000000000000001",
    )
    assert not any(marker in prompt for marker in BLANKET_DENY_MARKERS)
    assert "verified_owner" in prompt
