"""Мини-обёртка над sqlite3 с async-интерфейсом.

Зачем не aiosqlite: в режиме «всё на телефоне» нужен ноль установок из pip.
Один процесс, один поток записи — `asyncio.to_thread` плюс блокировка дают
поведение, достаточное для этого проекта, и ничего не надо ставить.

API совпадает с тем, что использовалось раньше: `await conn.execute(...)`,
`cur.rowcount`, `cur.lastrowid`, `await cur.fetchone()`, `await cur.fetchall()`,
`conn.row_factory`, `await conn.commit()`.
"""

from __future__ import annotations

import asyncio
import sqlite3
from typing import Any, Sequence

Row = sqlite3.Row


class AsyncCursor:
    """Результат уже выбран в потоке: fetch-методы просто отдают строки."""

    __slots__ = ("rowcount", "lastrowid", "_rows", "_pos")

    def __init__(self, cursor: sqlite3.Cursor, rows: list[Any]) -> None:
        self.rowcount = cursor.rowcount
        self.lastrowid = cursor.lastrowid
        self._rows = rows
        self._pos = 0

    async def fetchone(self) -> Any | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    async def fetchall(self) -> list[Any]:
        rows = self._rows[self._pos :]
        self._pos = len(self._rows)
        return list(rows)


class AsyncConnection:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    @classmethod
    async def open(cls, path: str) -> "AsyncConnection":
        conn = await asyncio.to_thread(
            sqlite3.connect, path, check_same_thread=False
        )
        return cls(conn)

    @property
    def row_factory(self) -> Any:
        return self._conn.row_factory

    @row_factory.setter
    def row_factory(self, value: Any) -> None:
        self._conn.row_factory = value

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> AsyncCursor:
        async with self._lock:
            cursor = await asyncio.to_thread(self._conn.execute, sql, tuple(params))
            rows = await asyncio.to_thread(cursor.fetchall) if cursor.description else []
            return AsyncCursor(cursor, rows)

    async def executescript(self, script: str) -> None:
        async with self._lock:
            await asyncio.to_thread(self._conn.executescript, script)

    async def commit(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._conn.commit)

    async def close(self) -> None:
        async with self._lock:
            await asyncio.to_thread(self._conn.close)
