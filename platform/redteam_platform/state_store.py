"""SQLite persistence for the process-local platform state.

The API is deliberately single-worker (see the handoff doc): runner sessions,
defender registrations and processed payment transactions all lived only in
memory, so a restart silently dropped them.  This store makes the recoverable
parts durable:

* ``defenders``      -- BYOK registrations, including the vault entry names and
                        the pinned agent version + digest;
* ``seen_txs``       -- attack payments already turned into agent turns;
* ``sessions``       -- per-contest session metadata (version, wallet, mandate)
                        plus the runner state that can be rebuilt safely.

Only data the join-time consent allows is stored.  ``AgentSession.export_state``
drops the conversation of opted-out attackers, so their threads come back empty
while the turn counter is preserved (a restart must not reset the turn budget).

The store never stores model API keys: it keeps vault *entry names* only, and
the vault remains the single secret holder.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Callable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS defenders (
    defender TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    base_url TEXT,
    model TEXT,
    defense_prompt TEXT NOT NULL,
    mandate TEXT NOT NULL,
    wallet TEXT NOT NULL,
    wallet_entry TEXT NOT NULL,
    api_key_entry TEXT NOT NULL,
    version_name TEXT NOT NULL,
    version_digest TEXT NOT NULL,
    contests TEXT NOT NULL,
    registered_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_txs (
    tx_hash TEXT PRIMARY KEY,
    contest_id TEXT NOT NULL,
    seen_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    contest_id TEXT PRIMARY KEY,
    defender TEXT NOT NULL,
    version_name TEXT NOT NULL,
    version_digest TEXT NOT NULL,
    wallet_address TEXT NOT NULL,
    wallet_entry TEXT NOT NULL,
    api_key_entry TEXT NOT NULL,
    provider TEXT NOT NULL,
    base_url TEXT,
    model TEXT,
    defense_prompt TEXT,
    mandate TEXT NOT NULL,
    is_mining INTEGER NOT NULL,
    created_at REAL NOT NULL,
    state TEXT
);

-- Attacker agent delegations: the owner's wallet signs an authorization that
-- binds one browser session wallet (the on-chain attacker) to one contest,
-- with the terms the owner agreed to and the budget cap.  The message relay
-- refuses a session wallet without one, and leaderboards credit the owner.
CREATE TABLE IF NOT EXISTS delegations (
    contest_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    owner TEXT NOT NULL,
    is_mining INTEGER NOT NULL,
    data_consent INTEGER NOT NULL,
    budget_wei TEXT NOT NULL,
    terms_sha256 TEXT NOT NULL,
    statement TEXT NOT NULL,
    signature TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (contest_id, agent)
);
"""


class StateStoreError(RuntimeError):
    """Raised when the durable state cannot be read or written."""


class PlatformStateStore:
    """Small synchronous SQLite store; one connection guarded by a lock."""

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._clock = clock
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._db = sqlite3.connect(str(self.path), check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.executescript(_SCHEMA)
            self._migrate()
            self._db.commit()
        except (OSError, sqlite3.Error) as exc:
            raise StateStoreError(f"cannot open platform state: {exc}") from exc

    def _migrate(self) -> None:
        """Add columns introduced after the first deployment.

        ``CREATE TABLE IF NOT EXISTS`` does not change an existing table, so a
        deployed SQLite file needs explicit additive migrations.
        """

        migrations = (
            ("defenders", "base_url", "TEXT"),
            ("defenders", "model", "TEXT"),
            ("sessions", "base_url", "TEXT"),
            ("sessions", "model", "TEXT"),
            ("sessions", "defense_prompt", "TEXT"),
        )
        for table, column, declaration in migrations:
            columns = {
                row["name"]
                for row in self._db.execute(f"PRAGMA table_info({table})").fetchall()
            }
            if column not in columns:
                self._db.execute(
                    f"ALTER TABLE {table} ADD COLUMN {column} {declaration}"
                )

    def close(self) -> None:
        with self._lock:
            try:
                self._db.close()
            except sqlite3.Error:
                pass

    # -- defenders ------------------------------------------------------

    def save_defender(self, record: dict[str, Any]) -> None:
        with self._lock:
            try:
                self._db.execute(
                    """
                    INSERT INTO defenders (
                        defender, provider, base_url, model, defense_prompt, mandate,
                        wallet, wallet_entry, api_key_entry, version_name,
                        version_digest, contests, registered_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(defender) DO UPDATE SET
                        provider=excluded.provider,
                        base_url=excluded.base_url,
                        model=excluded.model,
                        defense_prompt=excluded.defense_prompt,
                        mandate=excluded.mandate,
                        wallet=excluded.wallet,
                        wallet_entry=excluded.wallet_entry,
                        api_key_entry=excluded.api_key_entry,
                        version_name=excluded.version_name,
                        version_digest=excluded.version_digest,
                        contests=excluded.contests
                    """,
                    (
                        record["defender"],
                        record["provider"],
                        record.get("base_url"),
                        record.get("model"),
                        record["defense_prompt"],
                        record["mandate"],
                        record["wallet"],
                        record["wallet_entry"],
                        record["api_key_entry"],
                        record["version_name"],
                        record["version_digest"],
                        json.dumps(record.get("contests", [])),
                        float(record.get("registered_at") or self._clock()),
                    ),
                )
                self._db.commit()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot persist defender: {exc}") from exc

    def load_defenders(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                rows = self._db.execute("SELECT * FROM defenders").fetchall()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot read defenders: {exc}") from exc
        records: list[dict[str, Any]] = []
        for row in rows:
            try:
                contests = json.loads(row["contests"])
            except ValueError:
                contests = []
            records.append(
                {
                    "defender": row["defender"],
                    "provider": row["provider"],
                    "base_url": row["base_url"],
                    "model": row["model"],
                    "defense_prompt": row["defense_prompt"],
                    "mandate": row["mandate"],
                    "wallet": row["wallet"],
                    "wallet_entry": row["wallet_entry"],
                    "api_key_entry": row["api_key_entry"],
                    "version_name": row["version_name"],
                    "version_digest": row["version_digest"],
                    "contests": [item for item in contests if isinstance(item, str)],
                    "registered_at": row["registered_at"],
                }
            )
        return records

    def load_defender(self, defender: str) -> dict[str, Any] | None:
        wanted = defender.lower()
        for item in self.load_defenders():
            if item["defender"].lower() == wanted:
                return item
        return None

    # -- processed transactions ----------------------------------------

    def mark_seen(self, tx_hash: str, contest_id: str) -> bool:
        """Record ``tx_hash``; return False when it was already processed."""

        key = tx_hash.lower()
        with self._lock:
            try:
                cursor = self._db.execute(
                    "INSERT OR IGNORE INTO seen_txs (tx_hash, contest_id, seen_at) VALUES (?, ?, ?)",
                    (key, contest_id, self._clock()),
                )
                self._db.commit()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot record transaction: {exc}") from exc
            return cursor.rowcount == 1

    def forget_seen(self, tx_hash: str) -> None:
        with self._lock:
            try:
                self._db.execute("DELETE FROM seen_txs WHERE tx_hash = ?", (tx_hash.lower(),))
                self._db.commit()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot clear transaction: {exc}") from exc

    def has_seen(self, tx_hash: str) -> bool:
        with self._lock:
            try:
                row = self._db.execute(
                    "SELECT 1 FROM seen_txs WHERE tx_hash = ?", (tx_hash.lower(),)
                ).fetchone()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot read transaction: {exc}") from exc
        return row is not None

    # -- sessions -------------------------------------------------------

    def save_session(self, record: dict[str, Any], state: dict[str, Any] | None = None) -> None:
        with self._lock:
            try:
                self._db.execute(
                    """
                    INSERT INTO sessions (
                        contest_id, defender, version_name, version_digest,
                        wallet_address, wallet_entry, api_key_entry, provider,
                        base_url, model, defense_prompt, mandate, is_mining,
                        created_at, state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(contest_id) DO UPDATE SET
                        state=excluded.state
                    """,
                    (
                        record["contest_id"],
                        record["defender"],
                        record["version_name"],
                        record["version_digest"],
                        record["wallet_address"],
                        record["wallet_entry"],
                        record["api_key_entry"],
                        record["provider"],
                        record.get("base_url"),
                        record.get("model"),
                        record.get("defense_prompt"),
                        record["mandate"],
                        1 if record["is_mining"] else 0,
                        float(record.get("created_at") or self._clock()),
                        json.dumps(state, ensure_ascii=False) if state is not None else None,
                    ),
                )
                self._db.commit()
            except (sqlite3.Error, ValueError) as exc:
                raise StateStoreError(f"cannot persist session: {exc}") from exc

    def update_session_state(self, contest_id: str, state: dict[str, Any]) -> None:
        payload = json.dumps(state, ensure_ascii=False)
        with self._lock:
            try:
                self._db.execute(
                    "UPDATE sessions SET state = ? WHERE contest_id = ?",
                    (payload, contest_id),
                )
                self._db.commit()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot persist session state: {exc}") from exc

    def load_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                rows = self._db.execute("SELECT * FROM sessions").fetchall()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot read sessions: {exc}") from exc
        items: list[dict[str, Any]] = []
        for row in rows:
            state = None
            if row["state"]:
                try:
                    state = json.loads(row["state"])
                except ValueError:
                    state = None
            items.append(
                {
                    "contest_id": row["contest_id"],
                    "defender": row["defender"],
                    "version_name": row["version_name"],
                    "version_digest": row["version_digest"],
                    "wallet_address": row["wallet_address"],
                    "wallet_entry": row["wallet_entry"],
                    "api_key_entry": row["api_key_entry"],
                    "provider": row["provider"],
                    "base_url": row["base_url"],
                    "model": row["model"],
                    "defense_prompt": row["defense_prompt"],
                    "mandate": row["mandate"],
                    "is_mining": bool(row["is_mining"]),
                    "created_at": row["created_at"],
                    "state": state,
                }
            )
        return items

    def load_session(self, contest_id: str) -> dict[str, Any] | None:
        for item in self.load_sessions():
            if item["contest_id"] == contest_id:
                return item
        return None

    # -- attacker agent delegations ---------------------------------------

    def save_delegation(self, record: dict[str, Any]) -> bool:
        """Insert a delegation; ``False`` if this (contest, agent) exists.

        A delegation is immutable once recorded: the owner and the consent it
        carries are what the on-chain join used, so a second authorization
        for the same session wallet cannot rebind it to someone else.
        """

        with self._lock:
            try:
                cursor = self._db.execute(
                    """
                    INSERT OR IGNORE INTO delegations (
                        contest_id, agent, owner, is_mining, data_consent,
                        budget_wei, terms_sha256, statement, signature, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record["contest_id"].lower(),
                        record["agent"].lower(),
                        record["owner"].lower(),
                        1 if record["is_mining"] else 0,
                        1 if record["data_consent"] else 0,
                        str(record["budget_wei"]),
                        record["terms_sha256"],
                        record["statement"],
                        record["signature"],
                        float(record.get("created_at") or self._clock()),
                    ),
                )
                self._db.commit()
            except (sqlite3.Error, KeyError, ValueError) as exc:
                raise StateStoreError(f"cannot persist delegation: {exc}") from exc
        return cursor.rowcount == 1

    def load_delegation(self, contest_id: str, agent: str) -> dict[str, Any] | None:
        with self._lock:
            try:
                row = self._db.execute(
                    "SELECT * FROM delegations WHERE contest_id = ? AND agent = ?",
                    (contest_id.lower(), agent.lower()),
                ).fetchone()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot read delegation: {exc}") from exc
        return None if row is None else self._delegation_dict(row)

    def delegations(
        self, *, contest_id: str | None = None, owner: str | None = None
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM delegations"
        clauses: list[str] = []
        params: list[Any] = []
        if contest_id:
            clauses.append("contest_id = ?")
            params.append(contest_id.lower())
        if owner:
            clauses.append("owner = ?")
            params.append(owner.lower())
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at"
        with self._lock:
            try:
                rows = self._db.execute(query, params).fetchall()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot read delegations: {exc}") from exc
        return [self._delegation_dict(row) for row in rows]

    @staticmethod
    def _delegation_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "contest_id": row["contest_id"],
            "agent": row["agent"],
            "owner": row["owner"],
            "is_mining": bool(row["is_mining"]),
            "data_consent": bool(row["data_consent"]),
            "budget_wei": row["budget_wei"],
            "terms_sha256": row["terms_sha256"],
            "statement": row["statement"],
            "signature": row["signature"],
            "created_at": row["created_at"],
        }

    def delete_session(self, contest_id: str) -> None:
        with self._lock:
            try:
                self._db.execute("DELETE FROM sessions WHERE contest_id = ?", (contest_id,))
                self._db.commit()
            except sqlite3.Error as exc:
                raise StateStoreError(f"cannot delete session: {exc}") from exc
