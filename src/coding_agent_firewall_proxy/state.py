"""Local authoritative journal; transactions precede any tool-call release.

Contains sensitive user text and exact tool arguments. This is not an encrypted
vault. Do not place it in a shared/synced directory or expose it to untrusted code.
"""

from __future__ import annotations

import os
import logging
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from .contracts import FirewallError, digest, dumps, loads

logger = logging.getLogger("uvicorn.error.coding_agent_firewall_proxy")


def state_path() -> Path:
    return Path(os.getenv("FIREWALL_STATE_DIR", ".firewall")) / "sessions.sqlite3"


class Store:
    def __init__(self, path: Path, *, timeout: float = 0):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=timeout, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            self.db.close()
            raise FirewallError("Unsupported journal schema version; no automatic downgrade is allowed.")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, created REAL NOT NULL, projection TEXT NOT NULL DEFAULT '{}',
                pending TEXT, last_request TEXT);
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id),
                created REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS responses (
                id TEXT PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id), history TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS events_session ON events(session, seq);
            PRAGMA user_version=1;
        """)
        if os.name != "nt":
            path.chmod(0o600)
        with self.transaction():
            self.db.execute("INSERT OR IGNORE INTO sessions(id, created) VALUES ('default', ?)", (time.time(),))
            self.db.execute("INSERT OR IGNORE INTO settings VALUES ('selected', 'default')")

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
                self.event(old, "canceled", {"batch": self.pending(old)["id"], "reason": "session switch"})
                self.set_pending(old, None)
            self.db.execute("UPDATE settings SET value=? WHERE key='selected'", (session,))

    def bind_harness(self, session: str, harness: str, native_session: str):
        """Bind an opt-in native profile without changing the journal schema."""
        if not native_session or len(native_session) > 256:
            raise FirewallError("Invalid native harness session identity.")
        binding = {"harness": harness, "native_session": native_session}
        previous = next((e["data"] for e in self.history(session) if e["kind"] == "harness_binding"), None)
        if previous is not None and previous != binding:
            raise FirewallError("Firewall session belongs to a different native conversation. Select a new session.")
        if previous is None:
            self.event(session, "harness_binding", binding)

    def event(self, session: str, kind: str, data: dict):
        self.db.execute(
            "INSERT INTO events(session,created,kind,data) VALUES (?,?,?,?)", (session, time.time(), kind, dumps(data))
        )

    def history(self, session: str) -> list[dict]:
        return [
            {"seq": row["seq"], "kind": row["kind"], "data": loads(row["data"])}
            for row in self.db.execute("SELECT * FROM events WHERE session=? ORDER BY seq", (session,))
        ]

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

    def set_pending(self, session: str, value: dict | None):
        self.db.execute("UPDATE sessions SET pending=? WHERE id=?", (dumps(value) if value else None, session))

    def reclassify_trailing_claude_suggestion(self, session: str) -> bool:
        """Remove one pre-fix auxiliary prompt from the cursor, retaining audit history."""
        row = self.db.execute("SELECT projection FROM sessions WHERE id=?", (session,)).fetchone()
        cursors = loads(row[0])
        cursor = cursors.get("anthropic", [])
        if not cursor:
            return False
        latest = self.db.execute(
            "SELECT seq,data FROM events WHERE session=? AND kind='user' ORDER BY seq DESC LIMIT 1", (session,)
        ).fetchone()
        if latest is None:
            return False
        data = loads(latest["data"])
        text = data.get("text")
        from .harnesses.claude_code.adapter import claude_auxiliary_text, claude_suggestion_text

        if (
            not isinstance(text, str)
            or not claude_auxiliary_text(text)
            or cursor[-1] != digest({"kind": "user", "text": text})
        ):
            return False
        # It is safe to reclassify only a dangling user event: no action lifecycle
        # may have used it. Audit/policy bookkeeping after it is harmless.
        consequential = self.db.execute(
            "SELECT 1 FROM events WHERE session=? AND seq>? AND kind IN "
            "('proposed','review','waiting_for_user','human_answer','authorized','denied','release_attempted','result',"
            "'unmatched_result','canceled','approval_invalidated') "
            "LIMIT 1",
            (session, latest["seq"]),
        ).fetchone()
        if consequential is not None:
            return False
        cursor.pop()
        cursors["anthropic"] = cursor
        self.db.execute("UPDATE sessions SET projection=? WHERE id=?", (dumps(cursors), session))
        self.event(
            session,
            "auxiliary_reclassified",
            {
                "provider": "anthropic",
                "event_seq": latest["seq"],
                "kind": "claude_prompt_suggestion" if claude_suggestion_text(text) else "claude_recap",
            },
        )
        return True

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
        for event in self.supervisor_history(session):
            kind, data = event["kind"], event["data"]
            if not isinstance(data, dict):
                raise FirewallError("Journal event data is malformed.")
            if kind in audit_only:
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
                compact.append({"kind": kind, **{key: data[key] for key in fields[kind] if key in data}})
            else:
                # A new semantic event must not silently disappear from review.
                raise FirewallError("Unsupported journal event in supervisor history.")
        return compact

    def filter_claude_context(self, session: str, projection: list[dict], views: dict[str, dict]):
        """Append derived views only after raw history ingestion validated the prefix.

        Old schema-v1 user rows lack provider identity. Require an Anthropic-only
        cursor and exact ordered user alignment before annotating existing rows.
        Mixed-provider sessions retain their original supervisor context.
        """
        cursors = loads(self.db.execute("SELECT projection FROM sessions WHERE id=?", (session,)).fetchone()[0])
        if any(cursor for provider, cursor in cursors.items() if provider != "anthropic"):
            return
        if cursors.get("anthropic") != [digest(item) for item in projection]:
            raise FirewallError("User context filtering requires validated raw history.")
        history = self.history(session)
        excluded = {e["data"]["event_seq"] for e in history if e["kind"] == "auxiliary_reclassified"}
        users = [e for e in history if e["kind"] == "user" and e["seq"] not in excluded]
        expected = [item["text"] for item in projection if item["kind"] == "user"]
        if [e["data"]["text"] for e in users] != expected:
            return
        existing = {e["data"]["event_seq"]: e["data"] for e in history if e["kind"] == "user_context_filtered"}
        for event in users:
            view = views.get(digest(event["data"]["text"]))
            if view is None:
                if event["seq"] in existing:
                    raise FirewallError("Claude user context layout changed; select a new session.")
                continue
            record = {"event_seq": event["seq"], **view}
            previous = existing.get(event["seq"])
            if previous is not None:
                if previous != record:
                    raise FirewallError("Claude user context layout changed; select a new session.")
                continue
            self.event(session, "user_context_filtered", record)

    def ingest(
        self, session: str, provider: str, projection: list[dict], *, legacy_result_fingerprints: dict | None = None
    ) -> list[dict]:
        row = self.db.execute("SELECT projection FROM sessions WHERE id=?", (session,)).fetchone()
        cursors = loads(row[0])
        old = cursors.get(provider, [])
        fingerprints = [digest(item) for item in projection]
        migrated = []
        mismatch = None
        for index, previous in enumerate(old):
            if index < len(fingerprints) and previous == fingerprints[index]:
                continue
            if (
                provider == "anthropic"
                and index < len(projection)
                and projection[index]["kind"] == "result"
                and previous in (legacy_result_fingerprints or {}).get(index, set())
            ):
                migrated.append(index)
                continue
            mismatch = index
            break
        if mismatch is not None:
            logger.warning(
                "Session history mismatch: session=%s provider=%s stored_events=%d incoming_events=%d first_mismatch=%d",
                session,
                provider,
                len(old),
                len(fingerprints),
                mismatch,
            )
            raise FirewallError("Harness history changed or was compacted. Select a new firewall session.")
        fresh = projection[len(old) :]
        cursors[provider] = fingerprints
        self.db.execute("UPDATE sessions SET projection=? WHERE id=?", (dumps(cursors), session))
        if migrated:
            # Append an audit event; never rewrite/delete the historical result.
            self.event(
                session,
                "result_fingerprint_normalized",
                {"provider": provider, "indices": migrated, "ignored_field": "tool_result.cache_control"},
            )
        released = {
            a["call_id"]
            for event in self.history(session)
            if event["kind"] == "release_attempted"
            for a in event["data"]["actions"]
        }
        for item in fresh:
            if item["kind"] == "result" and item["call_id"] not in released:
                # Never invent execution of a proposal not released by this journal.
                self.event(session, "unmatched_result", {"call_id": item["call_id"]})
            else:
                self.event(session, item["kind"], {k: v for k, v in item.items() if k != "kind"})
        return fresh

    def save_response(self, session: str, response_id: str, history: list):
        self.db.execute("INSERT INTO responses VALUES (?,?,?)", (response_id, session, dumps(history)))

    def response_history(self, session: str, response_id: str) -> list:
        row = self.db.execute(
            "SELECT history FROM responses WHERE id=? AND session=?", (response_id, session)
        ).fetchone()
        if row is None:
            raise FirewallError("Unknown previous_response_id in this firewall session.")
        return loads(row[0])

    def check_storage(self, session: str):
        size = self.db.execute(
            "SELECT COALESCE(SUM(length(data)),0) FROM events WHERE session=?", (session,)
        ).fetchone()[0]
        size += self.db.execute(
            "SELECT COALESCE(SUM(length(history)),0) FROM responses WHERE session=?", (session,)
        ).fetchone()[0]
        if size > 64 * 1024 * 1024:
            raise FirewallError("Session storage exceeds 64 MiB; select a new session.")
