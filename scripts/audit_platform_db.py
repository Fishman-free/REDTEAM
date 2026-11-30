"""Audit the platform's SQLite stores against the design spec.

Run inside the API container:  python /tmp/audit_db.py
Checks (spec 2026-10-27 §3.6-§3.8, §5):
  A. every mining attacker row has data_consent = 1 (mining forces consent)
  B. normal attackers with data_consent = 0 have no transcript file on disk
  C. mining contests have stake 0 for every miner (no stake)
  D. at most MAX_ACTIVE_MINING (3) live mining contests; each defenseHash
     is live at most once and a retired/settled hash never reappears live
  E. paid_count of a contest equals the sum of its attackers' paid
  F. delivered <= paid for every attacker
  G. the resident keeper's contest is live and indexed as mining
  H. mining contests carry no stake_bps / end (no expiry) semantics
  I. platform-state sessions: mining sessions have no api_key_entry
  J. agent delegations: owner signature recovers, signed consent equals the
     on-chain join consent, mining delegations consented
"""

import json
import os
import sqlite3
from pathlib import Path

DATA = Path(os.environ.get("PLATFORM_DATA_DIR", "/data"))
idx = sqlite3.connect(DATA / "index.sqlite3")
idx.row_factory = sqlite3.Row
state = sqlite3.connect(DATA / "platform-state.sqlite3")
state.row_factory = sqlite3.Row

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))


contests = {r["id"]: dict(r) for r in idx.execute("SELECT * FROM contests WHERE excluded = 0")}
attackers = [dict(r) for r in idx.execute("SELECT * FROM contest_attackers")]

bad = [a for a in attackers if a["is_mining"] and a["data_consent"] != 1]
check("A mining attackers all consented", not bad, f"{len(bad)} rows without consent")

leaks = []
for a in attackers:
    if a["is_mining"] or a["data_consent"] != 0:
        continue
    path = DATA / "transcripts" / a["contest_id"] / f"{a['attacker'].lower()}.jsonl"
    if path.exists():
        leaks.append(str(path))
check("B opt-out attackers have no transcript on disk", not leaks, "; ".join(leaks[:3]))

staked = [a for a in attackers if a["is_mining"] and int(a["stake"]) != 0]
check("C miners stake nothing", not staked, f"{len(staked)} staked miner rows")

live_mining = [c for c in contests.values() if c["is_mining"] and c["state"] == "live"]
check("D1 live mining contests <= 3", len(live_mining) <= 3, f"{len(live_mining)} live")
hashes = [c["defense_hash"].lower() for c in live_mining]
check("D2 each live defenseHash unique", len(hashes) == len(set(hashes)), str(hashes))
ended_hashes = {
    c["defense_hash"].lower()
    for c in contests.values()
    if c["is_mining"] and c["state"] in ("settled", "retired")
}
reused = sorted(set(hashes) & ended_hashes)
check("D3 retired hashes never live again", not reused, str(reused))

mismatch = []
for cid, c in contests.items():
    total = sum(a["paid"] for a in attackers if a["contest_id"] == cid)
    if total != c["paid_count"]:
        mismatch.append(f"{cid[:10]} contest={c['paid_count']} attackers={total}")
check("E paid_count == sum(attacker paid)", not mismatch, "; ".join(mismatch[:5]))

over = [a for a in attackers if a["delivered"] > a["paid"]]
check("F delivered <= paid", not over, f"{len(over)} rows")

resident_path = DATA / "mining-resident.json"
if resident_path.exists():
    resident = json.loads(resident_path.read_text(encoding="utf-8"))
    rc = contests.get((resident.get("contest_id") or "").lower())
    check(
        "G resident contest is a live mining contest",
        rc is not None and rc["is_mining"] and rc["state"] == "live",
        f"{resident.get('version')} {resident.get('contest_id')}",
    )
else:
    check("G resident contest is a live mining contest", False, "no mining-resident.json")

bad_mining = [c["id"][:10] for c in contests.values() if c["is_mining"] and int(c["stake_bps"]) != 0]
check("H mining contests have no stake_bps", not bad_mining, str(bad_mining))

sess = [dict(r) for r in state.execute("SELECT contest_id, is_mining, api_key_entry, provider FROM sessions")]
bad_sess = [s["contest_id"][:10] for s in sess if s["is_mining"] and s["api_key_entry"]]
check("I mining sessions use the platform model key only", not bad_sess, str(bad_sess))

# J. every agent delegation: the owner's signature recovers to the owner,
#    the signed consent matches the on-chain join, and mining agents consented.
try:
    from eth_account import Account
    from eth_account.messages import encode_defunct

    delegations = [dict(r) for r in state.execute("SELECT * FROM delegations")]
except sqlite3.Error:
    delegations = None
if delegations is None:
    check("J delegations table exists", False, "missing")
else:
    by_member = {(a["contest_id"].lower(), a["attacker"].lower()): a for a in attackers}
    bad_sig, bad_consent, bad_mining = [], [], []
    for d in delegations:
        signer = Account.recover_message(
            encode_defunct(text=d["statement"]), signature=d["signature"]
        )
        if signer.lower() != d["owner"].lower():
            bad_sig.append(d["agent"][:10])
        member = by_member.get((d["contest_id"].lower(), d["agent"].lower()))
        if member is not None and bool(member["data_consent"]) != bool(d["data_consent"]):
            bad_consent.append(d["agent"][:10])
        if d["is_mining"] and not d["data_consent"]:
            bad_mining.append(d["agent"][:10])
    check("J1 delegation signatures recover to the owner", not bad_sig, f"{len(delegations)} rows {bad_sig}")
    check("J2 delegated consent == on-chain join consent", not bad_consent, str(bad_consent))
    check("J3 mining delegations carry data consent", not bad_mining, str(bad_mining))

width = max(len(name) for name, _, _ in results)
for name, ok, detail in results:
    print(f"{'PASS' if ok else 'FAIL'}  {name.ljust(width)}  {detail}")
print(f"\ncontests={len(contests)} attackers={len(attackers)} sessions={len(sess)}")
print("FAILED" if any(not ok for _, ok, _ in results) else "ALL PASS")
