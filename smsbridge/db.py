"""SQLite-хранилище: сообщения, маппинг телеграм-сообщений, баны, состояние."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any

from .async_sqlite import AsyncConnection, Row

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    direction       TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    phone           TEXT NOT NULL,
    text            TEXT NOT NULL,
    gateway_id      TEXT,
    device_id       TEXT,
    status          TEXT NOT NULL,
    parts           INTEGER NOT NULL DEFAULT 1,
    delivered_parts INTEGER NOT NULL DEFAULT 0,
    author_id       INTEGER,
    created_at      TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_in_gateway
    ON messages(gateway_id) WHERE direction = 'in' AND gateway_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_messages_phone ON messages(phone, id);
CREATE INDEX IF NOT EXISTS ix_messages_gateway ON messages(gateway_id);
CREATE INDEX IF NOT EXISTS ix_messages_created ON messages(created_at);

CREATE TABLE IF NOT EXISTS tg_map (
    chat_id       INTEGER NOT NULL,
    tg_message_id INTEGER NOT NULL,
    message_id    INTEGER NOT NULL,
    PRIMARY KEY (chat_id, tg_message_id)
);
CREATE INDEX IF NOT EXISTS ix_tg_map_message ON tg_map(message_id);

CREATE TABLE IF NOT EXISTS bans (
    phone      TEXT PRIMARY KEY,
    reason     TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS state (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outbox (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    phone      TEXT NOT NULL,
    text       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'pending',
    error      TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_outbox_status ON outbox(status, id);
"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str) -> None:
        self.path = path
        self._conn: AsyncConnection | None = None

    async def connect(self) -> None:
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        self._conn = await AsyncConnection.open(self.path)
        self._conn.row_factory = Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> AsyncConnection:
        if self._conn is None:
            raise RuntimeError("Database.connect() не вызван")
        return self._conn

    # ------------------------------------------------------------------ in

    async def add_inbound(
        self,
        phone: str,
        text: str,
        gateway_id: str | None,
        device_id: str | None = None,
    ) -> tuple[int, bool]:
        """Возвращает (id, создано_ли). Повторный вебхук не создаёт дубль."""
        cur = await self.conn.execute(
            """INSERT OR IGNORE INTO messages
               (direction, phone, text, gateway_id, device_id, status, created_at)
               VALUES ('in', ?, ?, ?, ?, 'received', ?)""",
            (phone, text, gateway_id, device_id, iso(utcnow())),
        )
        created = cur.rowcount > 0
        row_id = cur.lastrowid if created else await self._id_by_gateway(gateway_id)
        await self.conn.commit()
        return int(row_id or 0), created

    async def _id_by_gateway(self, gateway_id: str | None) -> int | None:
        if not gateway_id:
            return None
        cur = await self.conn.execute(
            "SELECT id FROM messages WHERE direction = 'in' AND gateway_id = ?",
            (gateway_id,),
        )
        row = await cur.fetchone()
        return int(row["id"]) if row else None

    # ----------------------------------------------------------------- out

    async def add_outbound(
        self,
        phone: str,
        text: str,
        author_id: int | None,
        gateway_id: str | None = None,
        status: str = "pending",
        parts: int = 1,
    ) -> int:
        cur = await self.conn.execute(
            """INSERT INTO messages
               (direction, phone, text, gateway_id, status, parts, author_id, created_at)
               VALUES ('out', ?, ?, ?, ?, ?, ?, ?)""",
            (phone, text, gateway_id, status, parts, author_id, iso(utcnow())),
        )
        await self.conn.commit()
        return int(cur.lastrowid or 0)

    async def set_outbound_gateway_id(self, row_id: int, gateway_id: str | None) -> None:
        await self.conn.execute(
            "UPDATE messages SET gateway_id = ? WHERE id = ?", (gateway_id, row_id)
        )
        await self.conn.commit()

    async def apply_status(self, gateway_id: str, status: str, parts: int | None = None) -> list[int]:
        """Обновляет исходящее по id шлюза. Возвращает id затронутых строк."""
        cur = await self.conn.execute(
            "SELECT id, status, parts, delivered_parts FROM messages "
            "WHERE direction = 'out' AND gateway_id = ?",
            (gateway_id,),
        )
        rows = await cur.fetchall()
        if not rows:
            return []

        touched: list[int] = []
        for row in rows:
            row_id = int(row["id"])
            if status == "failed":
                await self.conn.execute(
                    "UPDATE messages SET status = 'failed' WHERE id = ?", (row_id,)
                )
            elif status == "sent":
                await self.conn.execute(
                    "UPDATE messages SET status = 'sent' WHERE id = ? AND status = 'pending'",
                    (row_id,),
                )
            elif status == "delivered":
                delivered = int(row["delivered_parts"]) + 1
                total = parts or int(row["parts"]) or 1
                new_status = "delivered" if delivered >= total else "partially_delivered"
                await self.conn.execute(
                    "UPDATE messages SET delivered_parts = ?, status = ? WHERE id = ?",
                    (delivered, new_status, row_id),
                )
            else:
                await self.conn.execute(
                    "UPDATE messages SET status = ? WHERE id = ?", (status, row_id)
                )
            touched.append(row_id)
        await self.conn.commit()
        return touched

    async def get_message(self, row_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM messages WHERE id = ?", (row_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------- tg map

    async def map_tg(self, chat_id: int, tg_message_id: int, message_id: int) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO tg_map (chat_id, tg_message_id, message_id) VALUES (?, ?, ?)",
            (chat_id, tg_message_id, message_id),
        )
        await self.conn.commit()

    async def resolve_tg(self, chat_id: int, tg_message_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute(
            """SELECT m.* FROM tg_map t JOIN messages m ON m.id = t.message_id
               WHERE t.chat_id = ? AND t.tg_message_id = ?""",
            (chat_id, tg_message_id),
        )
        row = await cur.fetchone()
        return dict(row) if row else None

    async def tg_targets(self, message_id: int) -> list[tuple[int, int]]:
        cur = await self.conn.execute(
            "SELECT chat_id, tg_message_id FROM tg_map WHERE message_id = ?", (message_id,)
        )
        return [(int(r["chat_id"]), int(r["tg_message_id"])) for r in await cur.fetchall()]

    # ----------------------------------------------------- active thread

    async def set_active_thread(self, chat_id: int, phone: str) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO state (key, value) VALUES (?, ?)",
            (f"active:{chat_id}", phone),
        )
        await self.conn.commit()

    async def get_active_thread(self, chat_id: int) -> str | None:
        cur = await self.conn.execute("SELECT value FROM state WHERE key = ?", (f"active:{chat_id}",))
        row = await cur.fetchone()
        return str(row["value"]) if row else None

    # -------------------------------------------------------------- limits

    async def count_outbound(self, seconds: int) -> int:
        since = iso(utcnow() - timedelta(seconds=seconds))
        cur = await self.conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE direction = 'out' AND created_at >= ?",
            (since,),
        )
        row = await cur.fetchone()
        return int(row["n"]) if row else 0

    # ---------------------------------------------------------------- bans

    async def ban(self, phone: str, reason: str = "") -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO bans (phone, reason, created_at) VALUES (?, ?, ?)",
            (phone, reason, iso(utcnow())),
        )
        await self.conn.commit()

    async def unban(self, phone: str) -> None:
        await self.conn.execute("DELETE FROM bans WHERE phone = ?", (phone,))
        await self.conn.commit()

    async def is_banned(self, phone: str) -> bool:
        cur = await self.conn.execute("SELECT 1 FROM bans WHERE phone = ?", (phone,))
        return await cur.fetchone() is not None

    async def list_bans(self) -> list[str]:
        cur = await self.conn.execute("SELECT phone FROM bans ORDER BY created_at DESC")
        return [str(r["phone"]) for r in await cur.fetchall()]

    # ------------------------------------------------------------- outbox

    async def outbox_add(self, phone: str, text: str) -> int:
        now = iso(utcnow())
        cur = await self.conn.execute(
            "INSERT INTO outbox (phone, text, status, created_at, updated_at) "
            "VALUES (?, ?, 'pending', ?, ?)",
            (phone, text, now, now),
        )
        await self.conn.commit()
        return int(cur.lastrowid or 0)

    async def outbox_take(self) -> dict[str, Any] | None:
        """Забрать старейшее pending и пометить taken — чтобы не отдать дважды."""
        cur = await self.conn.execute(
            "SELECT id FROM outbox WHERE status = 'pending' ORDER BY id LIMIT 1"
        )
        row = await cur.fetchone()
        if row is None:
            return None
        out_id = int(row["id"])
        upd = await self.conn.execute(
            "UPDATE outbox SET status = 'taken', updated_at = ? WHERE id = ? AND status = 'pending'",
            (iso(utcnow()), out_id),
        )
        await self.conn.commit()
        if upd.rowcount == 0:
            return None
        return await self.outbox_get(out_id)

    async def outbox_ack(self, out_id: int, status: str, error: str | None = None) -> None:
        await self.conn.execute(
            "UPDATE outbox SET status = ?, error = ?, updated_at = ? WHERE id = ?",
            (status, error, iso(utcnow()), out_id),
        )
        await self.conn.commit()

    async def outbox_get(self, out_id: int) -> dict[str, Any] | None:
        cur = await self.conn.execute("SELECT * FROM outbox WHERE id = ?", (out_id,))
        row = await cur.fetchone()
        return dict(row) if row else None

    async def outbox_return_stale(self, older_than_seconds: int = 120) -> int:
        """Вернуть в очередь задания, которые телефон взял и не подтвердил."""
        since = iso(utcnow() - timedelta(seconds=older_than_seconds))
        cur = await self.conn.execute(
            "UPDATE outbox SET status = 'pending', updated_at = ? "
            "WHERE status = 'taken' AND updated_at < ?",
            (iso(utcnow()), since),
        )
        await self.conn.commit()
        return cur.rowcount or 0

    # -------------------------------------------------------------- views

    async def recent_threads(self, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            """SELECT phone, MAX(id) AS last_id, COUNT(*) AS total
               FROM messages GROUP BY phone ORDER BY last_id DESC LIMIT ?""",
            (limit,),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def thread(self, phone: str, limit: int = 10) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT * FROM messages WHERE phone = ? ORDER BY id DESC LIMIT ?",
            (phone, limit),
        )
        return [dict(r) for r in await cur.fetchall()]

    async def stats(self) -> dict[str, int]:
        cur = await self.conn.execute(
            """SELECT
                 SUM(direction = 'in')  AS inbound,
                 SUM(direction = 'out') AS outbound,
                 SUM(status = 'failed') AS failed
               FROM messages"""
        )
        row = await cur.fetchone()
        return {
            "inbound": int(row["inbound"] or 0),
            "outbound": int(row["outbound"] or 0),
            "failed": int(row["failed"] or 0),
        }
