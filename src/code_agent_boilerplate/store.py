"""Durable run state, so a pending approval survives a restart."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .models import RunState


class RunStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).expanduser()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS runs ("
                "run_id TEXT PRIMARY KEY, status TEXT NOT NULL, workspace TEXT NOT NULL, "
                "pending TEXT NOT NULL DEFAULT '[]', output TEXT)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def save(self, state: RunState) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO runs (run_id, status, workspace, pending, output) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(run_id) DO UPDATE SET "
                "status=excluded.status, pending=excluded.pending, output=excluded.output",
                (
                    state.run_id,
                    state.status,
                    state.workspace,
                    json.dumps(state.pending_actions),
                    state.output,
                ),
            )

    def get(self, run_id: str) -> RunState | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT run_id, status, workspace, pending, output FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return RunState(
            run_id=row[0],
            status=row[1],
            workspace=row[2],
            pending_actions=json.loads(row[3]),
            output=row[4],
        )
