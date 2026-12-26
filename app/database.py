from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.models import (
    IncomingMessage,
    MessageDirection,
    RoutingDecision,
    TriageResult,
    utc_now_iso,
)


class TriageDatabase:
    """Thread-safe SQLite store for WhatsApp tickets, messages, and triage audit logs."""

    def __init__(self, db_path: str) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender_wa_id TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    category TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    sentiment TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    confidence REAL NOT NULL DEFAULT 0.0,
                    assigned_queue TEXT NOT NULL,
                    sla_minutes INTEGER NOT NULL DEFAULT 60,
                    summary TEXT NOT NULL,
                    extracted_entities TEXT NOT NULL DEFAULT '{}',
                    escalation_reason TEXT,
                    engine_used TEXT NOT NULL DEFAULT 'rules',
                    last_message_preview TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_tickets_sender_status
                    ON tickets(sender_wa_id, status);
                CREATE INDEX IF NOT EXISTS idx_tickets_updated_at
                    ON tickets(updated_at DESC);

                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id INTEGER NOT NULL,
                    wa_message_id TEXT UNIQUE,
                    direction TEXT NOT NULL,
                    body TEXT NOT NULL,
                    message_type TEXT NOT NULL DEFAULT 'text',
                    sender_label TEXT NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_messages_ticket_id
                    ON messages(ticket_id, id ASC);

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(ticket_id) REFERENCES tickets(id) ON DELETE CASCADE
                );
                """
            )

    def message_exists(self, wa_message_id: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM messages WHERE wa_message_id = ?",
                (wa_message_id,),
            ).fetchone()
            return row is not None

    def find_active_ticket(self, sender_wa_id: str) -> dict[str, Any] | None:
        """Return the most recent non-resolved ticket for a WhatsApp user, if any."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM tickets
                WHERE sender_wa_id = ? AND status IN ('open', 'escalated')
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (sender_wa_id,),
            ).fetchone()
            return self._row_to_ticket(row) if row else None

    def get_recent_messages(self, ticket_id: int, limit: int = 8) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT direction, body, sender_label, created_at
                FROM messages
                WHERE ticket_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (ticket_id, limit),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def upsert_ticket_from_triage(
        self,
        incoming: IncomingMessage,
        triage: TriageResult,
        routing: RoutingDecision,
        existing_ticket_id: int | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        entities_json = json.dumps(triage.extracted_entities)
        preview = " ".join(incoming.text.split())[:140]

        with self._lock, self._connect() as conn:
            if existing_ticket_id is not None:
                # Merge existing entities with newly extracted ones
                old_row = conn.execute(
                    "SELECT extracted_entities, priority, status FROM tickets WHERE id = ?",
                    (existing_ticket_id,),
                ).fetchone()
                if old_row:
                    merged_entities = json.loads(old_row["extracted_entities"] or "{}")
                    merged_entities.update(triage.extracted_entities)
                    entities_json = json.dumps(merged_entities)

                    # Keep highest urgency if already escalated or urgent
                    priority_rank = {"urgent": 4, "high": 3, "medium": 2, "low": 1}
                    old_prio = old_row["priority"]
                    new_prio = (
                        old_prio
                        if priority_rank.get(old_prio, 0) > priority_rank.get(triage.priority.value, 0)
                        else triage.priority.value
                    )
                    new_status = (
                        "escalated"
                        if old_row["status"] == "escalated" or routing.status.value == "escalated"
                        else routing.status.value
                    )

                    conn.execute(
                        """
                        UPDATE tickets SET
                            sender_name = ?,
                            status = ?,
                            category = ?,
                            priority = ?,
                            sentiment = ?,
                            language = ?,
                            confidence = ?,
                            assigned_queue = ?,
                            sla_minutes = ?,
                            summary = ?,
                            extracted_entities = ?,
                            escalation_reason = COALESCE(?, escalation_reason),
                            engine_used = ?,
                            last_message_preview = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            incoming.sender_name,
                            new_status,
                            triage.category.value,
                            new_prio,
                            triage.sentiment.value,
                            triage.language,
                            triage.confidence,
                            routing.queue,
                            routing.sla_minutes,
                            triage.summary,
                            entities_json,
                            routing.escalation_reason,
                            triage.engine_used,
                            preview,
                            now,
                            existing_ticket_id,
                        ),
                    )
                    ticket_id = existing_ticket_id
                else:
                    existing_ticket_id = None

            if existing_ticket_id is None:
                cursor = conn.execute(
                    """
                    INSERT INTO tickets (
                        sender_wa_id, sender_name, status, category, priority,
                        sentiment, language, confidence, assigned_queue, sla_minutes,
                        summary, extracted_entities, escalation_reason, engine_used,
                        last_message_preview, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        incoming.sender_wa_id,
                        incoming.sender_name,
                        routing.status.value,
                        triage.category.value,
                        triage.priority.value,
                        triage.sentiment.value,
                        triage.language,
                        triage.confidence,
                        routing.queue,
                        routing.sla_minutes,
                        triage.summary,
                        entities_json,
                        routing.escalation_reason,
                        triage.engine_used,
                        preview,
                        now,
                        now,
                    ),
                )
                ticket_id = int(cursor.lastrowid)

            # Store inbound message
            conn.execute(
                """
                INSERT INTO messages (
                    ticket_id, wa_message_id, direction, body, message_type,
                    sender_label, metadata, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket_id,
                    incoming.message_id,
                    MessageDirection.INBOUND.value,
                    incoming.text,
                    incoming.message_type,
                    incoming.sender_name,
                    json.dumps({"triage_engine": triage.engine_used}),
                    incoming.timestamp,
                ),
            )

            conn.execute(
                "INSERT INTO events (ticket_id, event_type, detail, created_at) VALUES (?, ?, ?, ?)",
                (
                    ticket_id,
                    "triaged",
                    f"Classified as {triage.category.value} ({triage.priority.value}) → queue '{routing.queue}' via {triage.engine_used}",
                    now,
                ),
            )

            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            return self._row_to_ticket(row)

    def add_message(
        self,
        ticket_id: int,
        direction: MessageDirection,
        body: str,
        sender_label: str,
        wa_message_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        preview = " ".join(body.split())[:140]
        with self._lock, self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO messages (
                    ticket_id, wa_message_id, direction, body, message_type,
                    sender_label, metadata, created_at
                ) VALUES (?, ?, ?, ?, 'text', ?, ?, ?)
                """,
                (
                    ticket_id,
                    wa_message_id,
                    direction.value,
                    body,
                    sender_label,
                    json.dumps(metadata or {}),
                    now,
                ),
            )
            conn.execute(
                "UPDATE tickets SET updated_at = ?, last_message_preview = ? WHERE id = ?",
                (now, preview, ticket_id),
            )
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return self._row_to_message(row)

    def add_event(self, ticket_id: int, event_type: str, detail: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO events (ticket_id, event_type, detail, created_at) VALUES (?, ?, ?, ?)",
                (ticket_id, event_type, detail, utc_now_iso()),
            )

    def update_ticket(self, ticket_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"status", "priority", "assigned_queue", "category"}
        filtered = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if not filtered:
            return self.get_ticket(ticket_id)

        filtered["updated_at"] = utc_now_iso()
        set_clause = ", ".join(f"{k} = ?" for k in filtered)
        values = list(filtered.values()) + [ticket_id]

        with self._lock, self._connect() as conn:
            cursor = conn.execute(f"UPDATE tickets SET {set_clause} WHERE id = ?", values)
            if cursor.rowcount == 0:
                return None
            summary = ", ".join(f"{k}={v}" for k, v in filtered.items() if k != "updated_at")
            conn.execute(
                "INSERT INTO events (ticket_id, event_type, detail, created_at) VALUES (?, ?, ?, ?)",
                (ticket_id, "updated", f"Agent updated: {summary}", filtered["updated_at"]),
            )
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            return self._row_to_ticket(row)

    def list_tickets(
        self,
        status: str | None = None,
        priority: str | None = None,
        queue: str | None = None,
        category: str | None = None,
        search: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if priority:
            clauses.append("priority = ?")
            params.append(priority)
        if queue:
            clauses.append("assigned_queue = ?")
            params.append(queue)
        if category:
            clauses.append("category = ?")
            params.append(category)
        if search:
            clauses.append(
                "(sender_name LIKE ? OR sender_wa_id LIKE ? OR summary LIKE ? OR last_message_preview LIKE ?)"
            )
            term = f"%{search.strip()}%"
            params.extend([term, term, term, term])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM tickets
            {where}
            ORDER BY
                CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                updated_at DESC
            LIMIT ?
        """
        params.append(limit)
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_ticket(r) for r in rows]

    def get_ticket(self, ticket_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
            if not row:
                return None
            ticket = self._row_to_ticket(row)
            msgs = conn.execute(
                "SELECT * FROM messages WHERE ticket_id = ? ORDER BY id ASC",
                (ticket_id,),
            ).fetchall()
            events = conn.execute(
                "SELECT * FROM events WHERE ticket_id = ? ORDER BY id DESC",
                (ticket_id,),
            ).fetchall()
            ticket["messages"] = [self._row_to_message(m) for m in msgs]
            ticket["events"] = [dict(e) for e in events]
            return ticket

    def get_stats(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            by_status = {
                r["status"]: r["cnt"]
                for r in conn.execute("SELECT status, COUNT(*) AS cnt FROM tickets GROUP BY status")
            }
            by_priority = {
                r["priority"]: r["cnt"]
                for r in conn.execute("SELECT priority, COUNT(*) AS cnt FROM tickets GROUP BY priority")
            }
            by_category = {
                r["category"]: r["cnt"]
                for r in conn.execute("SELECT category, COUNT(*) AS cnt FROM tickets GROUP BY category")
            }
            by_queue = {
                r["assigned_queue"]: r["cnt"]
                for r in conn.execute(
                    "SELECT assigned_queue, COUNT(*) AS cnt FROM tickets GROUP BY assigned_queue"
                )
            }
            total_messages = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]

        auto_resolved = by_status.get("auto_resolved", 0)
        auto_resolution_rate = round((auto_resolved / total) * 100, 1) if total else 0.0
        return {
            "total_tickets": total,
            "total_messages": total_messages,
            "open_tickets": by_status.get("open", 0),
            "escalated_tickets": by_status.get("escalated", 0),
            "auto_resolved_tickets": auto_resolved,
            "resolved_tickets": by_status.get("resolved", 0),
            "urgent_tickets": by_priority.get("urgent", 0),
            "auto_resolution_rate": auto_resolution_rate,
            "by_status": by_status,
            "by_priority": by_priority,
            "by_category": by_category,
            "by_queue": by_queue,
        }

    def _row_to_ticket(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["extracted_entities"] = json.loads(item.get("extracted_entities") or "{}")
        except json.JSONDecodeError:
            item["extracted_entities"] = {}
        return item

    def _row_to_message(self, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["metadata"] = json.loads(item.get("metadata") or "{}")
        except json.JSONDecodeError:
            item["metadata"] = {}
        return item
