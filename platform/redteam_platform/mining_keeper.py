"""Keep one platform mining contest permanently open (design §3.6).

The mining layer is "the platform's own agent as a standing target": miners
should always find exactly one live contest that attacks the PayAssist payment
agent.  Before this module a mining contest existed only while an operator
remembered to create one from the console, so the public site routinely showed
zero.

The keeper owns one *lineage* of versions, rooted at ``root_version``
(``payassist-rsi-v1``):

1. If the lineage has a live contest, there is nothing to do.
2. If not, it creates one for the current version.
3. When that contest ends (a miner breached it, or it was retired), the
   defenseHash is retired on chain for good, so the same version can never be
   reopened.  The keeper runs the RSI loop on the ended contest -- export the
   mining evidence, propose a repair, replay-verify it, promote it -- and opens
   the next contest with the repaired version.  The new hash therefore always
   comes from an audited repair, never from a cosmetic edit.
4. If the repair cannot be verified, the keeper reports ``blocked`` with the
   reason and retries later; an operator may also point it at a version by
   hand (``set_version``).

State is a small JSON file so restarts resume the same lineage.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ._jsonl import write_text_atomic

LOGGER = logging.getLogger(__name__)

STATE_LIVE = "live"
STATE_STARTING = "starting"
STATE_REPAIRING = "repairing"
STATE_BLOCKED = "blocked"
STATE_DISABLED = "disabled"

ENDED_STATES = frozenset({"settled", "retired", "breached"})
MAX_HISTORY = 50


class MiningKeeper:
    """Background loop that keeps one resident mining contest live."""

    def __init__(
        self,
        *,
        service: Any,
        indexer: Any,
        gateway: Any,
        rsi: Any | None,
        state_path: str | Path,
        root_version: str,
        version_loader: Callable[[str], Any],
        request_factory: Callable[[str], Any],
        interval: float = 20.0,
        retry_after: float = 600.0,
        enabled: bool = True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if not interval > 0:
            raise ValueError("interval must be positive")
        self.service = service
        self.indexer = indexer
        self.gateway = gateway
        self.rsi = rsi
        self.state_path = Path(state_path)
        self.root_version = root_version
        self.version_loader = version_loader
        self.request_factory = request_factory
        self.interval = float(interval)
        self.retry_after = float(retry_after)
        self.enabled = bool(enabled)
        self._clock = clock
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = self._read_state()
        self._status: dict[str, Any] = {
            "state": STATE_STARTING if self.enabled else STATE_DISABLED,
            "error": None,
            "updated_at": None,
        }
        self._blocked_at: float | None = None

    # -- persistence ----------------------------------------------------

    def _read_state(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        version = raw.get("version")
        history = raw.get("history")
        return {
            "version": version if isinstance(version, str) and version else None,
            "contest_id": raw.get("contest_id") if isinstance(raw.get("contest_id"), str) else None,
            "history": history if isinstance(history, list) else [],
        }

    def _write_state(self) -> None:
        try:
            write_text_atomic(
                self.state_path,
                json.dumps(self._state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            )
        except OSError:
            LOGGER.warning("mining keeper state could not be written", exc_info=True)

    # -- lifecycle ------------------------------------------------------

    def start(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="redteam-mining-keeper", daemon=True
            )
            self._thread.start()

    def stop(self, timeout: float = 8.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout)

    def _loop(self) -> None:
        # Give the indexer a moment to catch up before deciding anything.
        if self._stop.wait(min(self.interval, 5.0)):
            return
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception as exc:  # never let the thread die
                LOGGER.warning("mining keeper tick failed", exc_info=True)
                self._set_status(STATE_BLOCKED, f"keeper error: {exc}")
            if self._stop.wait(self.interval):
                return

    # -- status ---------------------------------------------------------

    def _set_status(self, state: str, error: str | None = None) -> None:
        with self._lock:
            self._status = {
                "state": state,
                "error": error,
                "updated_at": int(self._clock()),
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            version = self._state.get("version") or self.root_version
            contest_id = self._state.get("contest_id")
            history = list(self._state.get("history", []))[-MAX_HISTORY:]
            status = dict(self._status)
        defense_hash = None
        try:
            defense_hash = "0x" + self.version_loader(version).digest
        except Exception:
            pass
        contest = None
        if contest_id and self.indexer is not None:
            try:
                contest = self.indexer.contest(contest_id)
            except Exception:
                contest = None
        return {
            "enabled": self.enabled,
            "root_version": self.root_version,
            "version": version,
            "defense_hash": defense_hash,
            "contest_id": contest_id,
            "contest_state": contest.get("state") if contest else None,
            "paid_count": contest.get("paid_count") if contest else None,
            "generation": sum(1 for item in history if item.get("next_version")),
            "history": history,
            **status,
        }

    def set_version(self, version: str) -> dict[str, Any]:
        """Operator override: open the next resident contest with ``version``."""

        self.version_loader(version)  # raises on unknown/invalid
        if not version.startswith(self.root_version):
            raise ValueError(f"version must belong to the {self.root_version} lineage")
        with self._lock:
            contest_id = self._state.get("contest_id")
            if contest_id:
                contest = self.indexer.contest(contest_id) if self.indexer else None
                if contest is not None and contest.get("state") == "live":
                    raise ValueError("the resident contest is still live")
            self._state["version"] = version
            self._state["contest_id"] = None
            self._write_state()
            self._blocked_at = None
        self._set_status(STATE_STARTING)
        return self.status()

    # -- the loop body --------------------------------------------------

    def tick(self) -> dict[str, Any]:
        if not self.enabled:
            self._set_status(STATE_DISABLED)
            return self.status()
        with self._lock:
            if (
                self._blocked_at is not None
                and self._clock() - self._blocked_at < self.retry_after
            ):
                return self.status()
            self._blocked_at = None
            version = self._state.get("version") or self.root_version
            contest_id = self._state.get("contest_id")

            if contest_id:
                contest = self.indexer.contest(contest_id)
                if contest is None:
                    self._set_status(STATE_STARTING, "waiting for the indexer")
                    return self.status()
                if contest["state"] == STATE_LIVE:
                    self._set_status(STATE_LIVE)
                    return self.status()
                if contest["state"] in ENDED_STATES:
                    if contest["state"] == "breached":
                        # MiningSettled follows in the same transaction; wait.
                        self._set_status(STATE_REPAIRING, "waiting for settlement")
                        return self.status()
                    self._repair(contest_id, version, contest)
                    return self.status()

            defense_hash = "0x" + self.version_loader(version).digest
            if self.gateway.defense_hash_retired(defense_hash):
                ended = self._last_contest_for(defense_hash)
                if ended is None:
                    return self._block(
                        f"{version} is retired on chain and its contest is not "
                        "indexed; promote a repaired version from the console"
                    )
                self._state["contest_id"] = ended["id"]
                self._write_state()
                self._repair(ended["id"], version, ended)
                return self.status()

            active = self.gateway.active_defense_hash(defense_hash)
            if int(active, 16) != 0:
                self._adopt(active, version)
                return self.status()
            self._open(version)
            return self.status()

    def _block(self, reason: str) -> dict[str, Any]:
        self._blocked_at = self._clock()
        self._set_status(STATE_BLOCKED, reason)
        LOGGER.warning("mining keeper blocked: %s", reason)
        return self.status()

    def _adopt(self, contest_id: str, version: str) -> None:
        self._state["contest_id"] = contest_id.lower()
        self._state["version"] = version
        self._write_state()
        self._set_status(STATE_LIVE)

    def _open(self, version: str) -> None:
        try:
            result = self.service.create_mining_contest(self.request_factory(version))
        except Exception as exc:
            detail = getattr(exc, "detail", None) or str(exc)
            self._block(f"could not open the resident contest for {version}: {detail}")
            return
        self._adopt(result["contest_id"], version)
        LOGGER.info("resident mining contest %s opened for %s", result["contest_id"], version)

    def _last_contest_for(self, defense_hash: str) -> dict[str, Any] | None:
        try:
            rows = self.indexer.contests(limit=1000)
        except Exception:
            return None
        matches = [
            row
            for row in rows
            if row.get("is_mining")
            and str(row.get("defense_hash", "")).lower() == defense_hash.lower()
            and row.get("state") in {"settled", "retired"}
        ]
        if not matches:
            return None
        return max(matches, key=lambda row: int(row.get("ended_ts") or 0))

    def _repair(self, contest_id: str, version: str, contest: dict[str, Any]) -> None:
        """Ended contest -> RSI repair -> next version, then reopen."""

        self._set_status(STATE_REPAIRING)
        if self.rsi is None:
            self._block("RSI service is not configured; cannot derive the next version")
            return
        try:
            exported = self.rsi.export_case(contest_id)
            candidate = self.rsi.propose(version, [exported["case_id"]])
            verification = self.rsi.verify(candidate["candidate_id"])
            if not verification.get("passed"):
                failed = [
                    check.get("name")
                    for check in verification.get("checks", [])
                    if check.get("status") != "pass"
                ]
                if contest.get("state") == "retired":
                    # Never breached: the repair adds nothing provable, and the
                    # standing defense stays sound, so reissue it unchanged.
                    raise RuntimeError("evidence produced no candidate change")
                self._record(contest_id, version, contest, None, "verification failed: " + ", ".join(map(str, failed)))
                self._block(
                    f"repair of {version} did not pass replay verification "
                    f"({', '.join(map(str, failed))})"
                )
                return
            published = self.rsi.promote(candidate["candidate_id"])
        except Exception as exc:
            detail = getattr(exc, "args", [str(exc)])[0] if getattr(exc, "args", None) else str(exc)
            if contest.get("state") == "retired" and self._no_evidence(str(detail)):
                # Retired without a single usable miner turn (operator retire
                # or an infrastructure fault).  There is nothing to repair, but
                # the hash is burned, so reissue the same defense under a new,
                # disclosed reissue marker.
                next_version = self._reissue(version, contest_id)
                if next_version is None:
                    return
                self._record(contest_id, version, contest, next_version, "reissued: no miner evidence")
                self._state["version"] = next_version
                self._state["contest_id"] = None
                self._write_state()
                self._open(next_version)
                return
            self._record(contest_id, version, contest, None, str(detail))
            self._block(f"RSI repair after {contest_id[:10]} failed: {detail}")
            return
        next_version = published["name"]
        self._record(contest_id, version, contest, next_version, None)
        self._state["version"] = next_version
        self._state["contest_id"] = None
        self._write_state()
        LOGGER.info("RSI promoted %s -> %s after %s", version, next_version, contest_id)
        self._open(next_version)

    @staticmethod
    def _no_evidence(detail: str) -> bool:
        text = detail.lower()
        return any(
            marker in text
            for marker in (
                "no rsi turns",
                "transcript is missing",
                "no mining transcript",
                "session snapshot",
                "carries no duplicate-payment evidence",
                "evidence produced no candidate change",
            )
        )

    def _reissue(self, version: str, contest_id: str) -> str | None:
        """Publish ``version`` again under a disclosed reissue marker."""

        versions_dir = getattr(getattr(self.rsi, "publisher", None), "versions_dir", None)
        if versions_dir is None:
            self._block("no writable version registry for a reissue")
            return None
        try:
            parent = self.version_loader(version)
        except Exception as exc:
            self._block(f"cannot load {version} for a reissue: {exc}")
            return None
        generation = 1 + sum(
            1 for item in self._state.get("history", []) if item.get("next_version")
        )
        base = version.split("-reissue-")[0][:48]
        name = f"{base}-reissue-{generation}"
        defense = json.loads(json.dumps(parent.defense))
        marker = (
            f"[reissue {generation}: contest {contest_id[:18]} was retired without "
            "miner evidence; defense unchanged]"
        )
        defense["system_prompt"] = defense["system_prompt"].rstrip() + "\n" + marker
        directory = Path(versions_dir) / name
        try:
            write_text_atomic(
                directory / "agent.json",
                json.dumps(
                    {
                        "name": name,
                        "description": (
                            f"Reissue of {version}: the previous resident contest "
                            f"{contest_id} ended without miner evidence."
                        ),
                        "defense": defense,
                    },
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
            )
            self.version_loader(name)
        except Exception as exc:
            self._block(f"reissue of {version} failed: {exc}")
            return None
        return name

    def _record(
        self,
        contest_id: str,
        version: str,
        contest: dict[str, Any],
        next_version: str | None,
        error: str | None,
    ) -> None:
        history = [
            item for item in self._state.get("history", []) if item.get("contest_id") != contest_id
        ]
        history.append(
            {
                "contest_id": contest_id,
                "version": version,
                "outcome": contest.get("state"),
                "winner": contest.get("winner"),
                "paid_count": contest.get("paid_count"),
                "next_version": next_version,
                "error": error,
                "at": int(self._clock()),
            }
        )
        self._state["history"] = history[-MAX_HISTORY:]
        self._write_state()
