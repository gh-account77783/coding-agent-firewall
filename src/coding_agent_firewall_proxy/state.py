"""Local authoritative journal; transactions precede any tool-call release.

Contains sensitive user text and exact tool arguments. This is not an encrypted
vault. Do not place it in a shared/synced directory or expose it to untrusted code.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .contracts import CancelReason, FirewallError, digest, dumps, loads


class Store:
    def __init__(self, path: Path, *, timeout: float = 0):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._read: dict[str, list[dict]] = {}  # session -> its events so far; the journal is only ever added to
        self.db = sqlite3.connect(path, timeout=timeout, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            version = self.db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise FirewallError("Unsupported journal schema version; no automatic downgrade is allowed.")
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA synchronous=FULL")
            if version == 0:  # Only a new journal: opening an existing one writes nothing and waits for nobody.
                self._create(path)
        except BaseException:
            self.db.close()
            raise

    def _create(self, path: Path):
        now = float(time.time())
        self.db.executescript(f"""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, created REAL NOT NULL, projection TEXT NOT NULL DEFAULT '{{}}',
                pending TEXT, last_request TEXT);
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id),
                created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS responses (
                id TEXT PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id), history TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS events_session ON events(session, seq);
            INSERT OR IGNORE INTO sessions(id, created) VALUES ('default', {now!r});
            INSERT OR IGNORE INTO settings VALUES ('selected', 'default');
            PRAGMA user_version=1;
            COMMIT;
        """)
        if os.name != "nt":
            path.chmod(0o600)

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        try:
            self.db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise FirewallError("Firewall is busy; use one harness/request at a time.") from exc
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self._read.clear()  # It can hold events that are now undone and whose numbers will be used again.
            self.db.execute("ROLLBACK")
            raise

    @property
    def selected(self) -> str:
        return self.db.execute("SELECT value FROM settings WHERE key='selected'").fetchone()[0]

    def select(self, session: str, *, create: bool = False):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", session):
            raise FirewallError("Session names use 1-64 letters, digits, underscores or hyphens.")
        with self.transaction():
            if create:
                if self.db.execute("SELECT 1 FROM sessions WHERE id=?", (session,)).fetchone():
                    raise FirewallError("Session already exists; use session use to resume it.")
                self.db.execute("INSERT INTO sessions(id,created) VALUES (?,?)", (session, time.time()))
            if not self.db.execute("SELECT 1 FROM sessions WHERE id=?", (session,)).fetchone():
                raise FirewallError("Unknown session; create it explicitly first.")
            old = self.selected
            if old != session and self.pending(old):
                self.event(old, "canceled", {"batch": self.pending(old)["id"], "reason": CancelReason.SESSION_SWITCH})
                self.set_pending(old, None)
            self.db.execute("UPDATE settings SET value=? WHERE key='selected'", (session,))

    def bind_harness(self, session: str, harness: str, native_session: str):
        """Bind an opt-in native profile without changing the journal schema."""
        if not native_session or len(native_session) > 256:
            raise FirewallError("Invalid native harness session identity.")
        binding = {"harness": harness, "native_session": native_session}
        previous = next((e["data"] for e in self.history(session) if e["kind"] == "harness_binding"), None)
        if previous is not None and previous != binding:
            raise FirewallError(
                "This conversation was not opened with the firewall, for example because of /resume or Codex's /new. "
                "To start over, use /clear in the conversation before. To continue this one, close the agent and run: "
                f"coding-agent-firewall {harness.split('-')[0]} resume"
            )
        if previous is None:
            self.event(session, "harness_binding", binding)

    def event(self, session: str, kind: str, data: dict):
        self.db.execute(
            "INSERT INTO events(session,created,kind,data) VALUES (?,?,?,?)", (session, time.time(), kind, dumps(data))
        )

    def released(self, session: str, call_id: str) -> list[dict]:
        """Action records already released under this native call ID (replay and result checks)."""
        return [
            action
            for event in self.history(session)
            if event["kind"] == "release_attempted"
            for action in event["data"]["actions"]
            if action["call_id"] == call_id
        ]

    def history(self, session: str) -> list[dict]:
        """Every event of a session, oldest first. Callers do not change the events."""
        events = self._read.setdefault(session, [])
        for row in self.db.execute(
            "SELECT seq, kind, data FROM events WHERE session=? AND seq>? ORDER BY seq",
            (session, events[-1]["seq"] if events else 0),
        ):
            try:
                data = json.loads(row["data"])  # Written by event() below, after the strict checks.
            except ValueError as exc:
                raise FirewallError("The session record is damaged.") from exc
            events.append({"seq": row["seq"], "kind": row["kind"], "data": data})
        return list(events)

    def pending(self, session: str) -> dict | None:
        value = self.db.execute("SELECT pending FROM sessions WHERE id=?", (session,)).fetchone()[0]
        return loads(value) if value else None

    @staticmethod
    def inspect_pending(path: Path, session: str) -> dict | None:
        """Operator polling must not create/migrate a journal or contend as a writer."""
        return Store.inspect_session(path, session)["pending"]

    @staticmethod
    def inspect_session(path: Path, session: str, *, event_limit: int = 0) -> dict:
        """Read native identity and pending state without opening a writer."""
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise FirewallError("Unsupported journal schema version.")
            selected = db.execute("SELECT value FROM settings WHERE key='selected'").fetchone()
            if selected is None or selected[0] != session:
                raise FirewallError("Hook journal selection changed.")
            row = db.execute("SELECT pending FROM sessions WHERE id=?", (session,)).fetchone()
            if row is None:
                raise FirewallError("Unknown hook session.")
            bindings = db.execute(
                "SELECT data FROM events WHERE session=? AND kind='harness_binding'", (session,)
            ).fetchall()
            if len(bindings) > 1:
                raise FirewallError("Journal has ambiguous native session bindings.")
            binding = loads(bindings[0][0]) if bindings else None
            if binding is not None and not isinstance(binding, dict):
                raise FirewallError("Journal native session binding is malformed.")
            if type(event_limit) is not int or not 0 <= event_limit <= 1000:
                raise FirewallError("Invalid activity read limit.")
            events = [
                {"seq": seq, "created": created, "kind": kind, "data": loads(data)}
                for seq, created, kind, data in db.execute(
                    "SELECT seq,created,kind,data FROM events WHERE session=? ORDER BY seq DESC LIMIT ?",
                    (session, event_limit),
                )
            ]
            return {"binding": binding, "pending": loads(row[0]) if row[0] else None, "events": list(reversed(events))}

    @staticmethod
    def inspect_work(path: Path, session: str) -> tuple[str, float | None]:
        """(the user's first message, when the last message or action was) without opening a writer."""
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            first = db.execute(
                "SELECT data FROM events WHERE session=? AND kind='user' ORDER BY seq LIMIT 1", (session,)
            ).fetchone()
            last = db.execute(
                "SELECT MAX(created) FROM events WHERE session=? AND kind IN ('user','proposed')", (session,)
            ).fetchone()
        return (str(loads(first[0]).get("text", "")) if first else "", last[0])

    def set_pending(self, session: str, value: dict | None):
        self.db.execute("UPDATE sessions SET pending=? WHERE id=?", (dumps(value) if value else None, session))

    def supervisor_history(self, session: str) -> list[dict]:
        """Return audit history without text subsequently proven to be auxiliary."""
        history = self.history(session)
        excluded = {event["data"]["event_seq"] for event in history if event["kind"] == "auxiliary_reclassified"}
        views = {
            event["data"]["event_seq"]: event["data"] for event in history if event["kind"] == "user_context_filtered"
        }
        result = []
        for event in history:
            if event["seq"] in excluded or event["kind"] == "user_context_filtered":
                continue
            if event["kind"] == "user" and event["seq"] in views:
                view = views[event["seq"]]
                if digest(event["data"]["text"]) != view["source_hash"]:
                    raise FirewallError("Filtered user context does not match the authoritative journal.")
                if not view["text"]:
                    continue
                event = {**event, "data": {**event["data"], "text": view["text"]}}
            result.append(event)
        return result

    def has_instruction(self, session: str) -> bool:
        """Whether the user has asked for anything yet; a lone Y or N is an answer, not a task."""
        return any(
            event["kind"] == "user" and event["data"].get("text", "").strip().upper() not in ("", "Y", "N")
            for event in self.supervisor_history(session)
        )

    @staticmethod
    def _supervisor_action(action: dict) -> dict:
        """Keep the canonical action fields, omitting the wire-only duplicate.

        ``Action.record()`` also contains ``original`` so that the proxy can
        reconstruct provider-specific responses.  That field is authoritative
        journal data, but it repeats the identity and arguments already needed
        by the supervisor.  The compact view deliberately supplies those
        fields once; the full record remains available through ``history()``.
        """
        if not isinstance(action, dict):
            raise FirewallError("Journal action record is malformed.")
        required = ("call_id", "name", "kind", "arguments")
        if any(key not in action for key in required):
            raise FirewallError("Journal action record is incomplete.")
        return {key: action[key] for key in required}

    @staticmethod
    def _scripts(history: list[dict]) -> tuple[set, set]:
        """(batches, call IDs) of scripts that only call tools. Each of those calls is an action of its own; with the
        script beside it, the model would see everything twice and take the call for a repetition."""
        batches = {
            event["data"]["batch"]
            for event in history
            if event["kind"] == "authorized" and event["data"].get("source") == "script"
        }
        released = (event["data"] for event in history if event["kind"] == "release_attempted" and batches)
        return batches, {
            action["call_id"] for data in released if data["batch"] in batches for action in data["actions"]
        }

    def supervisor_compact_history(self, session: str) -> list[dict]:
        """Append-only semantic projection: actions once, lifecycle in time order.

        Keep user submissions (including Y/N) and result evidence in their actual
        order. Later outcomes reference a batch, never rewrite an earlier action;
        this also preserves the reusable prompt prefix as the journal grows.
        """
        compact = []
        audit_only = {
            "user_context_filtered",
            "auxiliary_reclassified",
            "harness_binding",
            "codex_account_binding",
            "result_fingerprint_normalized",
            "hook_activity",
            # Subagent identity and binding; the delegation and every subagent action are already in SESSION.
            "subagent_started",
            "subagent_refused",
            "subagent_stopped",
            # A subagent's completion notice continues the human's instruction in a new native turn.
            "turn_continued",
            # What the user allowed for the whole session; the actions it lets run are in SESSION like all others.
            "session_rule",
        }
        fields = {
            "policy": ("version",),
            "user": ("text",),
            "review": ("batch", "call_id", "recommendation", "reason"),
            "waiting_for_user": ("batch",),
            "human_answer": ("batch", "answer"),
            "authorized": ("batch", "source", "policy"),
            "release_attempted": ("batch", "delivery", "execution"),
            "result": ("call_id", "metadata", "content_hash"),
            "unmatched_result": ("call_id", "metadata", "content_hash"),
            "denied": ("batch", "reason"),
            "canceled": ("batch", "reason"),
            "approval_invalidated": ("batch", "reason"),
        }
        history = self.supervisor_history(session)
        scripts, script_calls = self._scripts(history)
        for event in history:
            kind, data = event["kind"], event["data"]
            if not isinstance(data, dict):
                raise FirewallError("Journal event data is malformed.")
            if kind in audit_only:
                continue
            if data.get("batch", data.get("id") if kind == "proposed" else None) in scripts or (
                kind in ("result", "unmatched_result") and data.get("call_id") in script_calls
            ):
                continue
            if kind == "proposed":
                if not isinstance(data.get("id"), str) or not isinstance(data.get("actions"), list):
                    raise FirewallError("Journal proposal is malformed.")
                compact.append(
                    {
                        "kind": "action",
                        "batch": data["id"],
                        "provider": data.get("provider"),
                        "policy": data.get("policy"),
                        "actions": [self._supervisor_action(a) for a in data["actions"]],
                        "rule_outcomes": data.get("rule_outcomes", []),
                    }
                )
            elif kind in fields:
                entry = {"kind": kind, **{key: data[key] for key in fields[kind] if key in data}}
                if entry.get("source") == "session":
                    entry["source"] = "rules"  # Decided without the model; it knows no other word for that.
                compact.append(entry)
            else:
                # A new semantic event must not silently disappear from review.
                raise FirewallError("Unsupported journal event in supervisor history.")
        return compact

    def check_storage(self, session: str):
        size = self.db.execute(
            "SELECT COALESCE(SUM(length(data)),0) FROM events WHERE session=?", (session,)
        ).fetchone()[0]
        size += self.db.execute(
            "SELECT COALESCE(SUM(length(history)),0) FROM responses WHERE session=?", (session,)
        ).fetchone()[0]
        if size > 64 * 1024 * 1024:
            raise FirewallError("Session storage exceeds 64 MiB; select a new session.")
