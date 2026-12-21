"""SQLite persistence for named PV simulation projects."""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import SimulationConfig
from .project_schema import (
    SCHEMA_VERSION,
    config_from_dict,
    config_to_dict,
    project_from_dict,
    project_to_dict,
)


def default_database_path() -> Path:
    override = os.environ.get("CURTAILSIM_DB_PATH")
    if override:
        return Path(override).expanduser()
    return Path(__file__).resolve().parents[1] / "data" / "projects.sqlite3"


class ProjectStore:
    """Small transactional SQLite repository; the database is never stored in Git."""

    def __init__(self, database_path: str | Path | None = None) -> None:
        self.database_path = Path(database_path) if database_path else default_database_path()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    location TEXT NOT NULL DEFAULT '',
                    schema_version INTEGER NOT NULL,
                    config_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_projects_updated ON projects(updated_at DESC)"
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _search_pattern(search: str | None) -> str | None:
        if search is None or not str(search).strip():
            return None
        # Treat %, _ and ! as literal user input rather than SQL wildcards.
        escaped = str(search).strip().casefold().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        return f"%{escaped}%"

    def list_projects(self, search: str | None = None) -> list[dict[str, Any]]:
        """Return every project, optionally filtered by name or location.

        No LIMIT or fixed page size is applied. Results are ordered with the
        most recently updated project first.
        """
        pattern = self._search_pattern(search)
        query = (
            "SELECT id, name, location, schema_version, created_at, updated_at "
            "FROM projects"
        )
        parameters: tuple[Any, ...] = ()
        if pattern is not None:
            query += " WHERE LOWER(name) LIKE ? ESCAPE '!' OR LOWER(location) LIKE ? ESCAPE '!'"
            parameters = (pattern, pattern)
        query += " ORDER BY updated_at DESC, name COLLATE NOCASE"
        with self._connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def count_projects(self, search: str | None = None) -> int:
        """Count all projects or the subset matching the optional search."""
        pattern = self._search_pattern(search)
        query = "SELECT COUNT(*) FROM projects"
        parameters: tuple[Any, ...] = ()
        if pattern is not None:
            query += " WHERE LOWER(name) LIKE ? ESCAPE '!' OR LOWER(location) LIKE ? ESCAPE '!'"
            parameters = (pattern, pattern)
        with self._connect() as connection:
            return int(connection.execute(query, parameters).fetchone()[0])

    def database_status(self) -> dict[str, Any]:
        """Return non-sensitive diagnostics for the active SQLite project database."""
        with self._connect() as connection:
            integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
            total = connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        return {
            "path": str(self.database_path.expanduser().resolve()),
            "exists": self.database_path.exists(),
            "connection": "connected" if integrity == "ok" else f"integrity check: {integrity}",
            "total_projects": int(total),
        }

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (str(project_id),)
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["config"] = config_from_dict(json.loads(result.pop("config_json")))
        return result

    def create_project(
        self, name: str, location: str, config: SimulationConfig
    ) -> str:
        clean_name = str(name).strip()
        if not clean_name:
            raise ValueError("Project name cannot be empty.")
        config.validate()
        project_id = str(uuid.uuid4())
        now = self._now()
        payload = json.dumps(config_to_dict(config), separators=(",", ":"), allow_nan=False)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO projects "
                "(id, name, location, schema_version, config_json, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (project_id, clean_name, str(location).strip(), SCHEMA_VERSION, payload, now, now),
            )
        return project_id

    def update_project(
        self, project_id: str, name: str, location: str, config: SimulationConfig
    ) -> None:
        clean_name = str(name).strip()
        if not clean_name:
            raise ValueError("Project name cannot be empty.")
        config.validate()
        payload = json.dumps(config_to_dict(config), separators=(",", ":"), allow_nan=False)
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE projects SET name = ?, location = ?, schema_version = ?, "
                "config_json = ?, updated_at = ? WHERE id = ?",
                (clean_name, str(location).strip(), SCHEMA_VERSION, payload, self._now(), str(project_id)),
            )
            if cursor.rowcount != 1:
                raise KeyError("Project not found; it was not updated.")

    def rename_project(self, project_id: str, new_name: str) -> None:
        clean_name = str(new_name).strip()
        if not clean_name:
            raise ValueError("Project name cannot be empty.")
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE projects SET name = ?, updated_at = ? WHERE id = ?",
                (clean_name, self._now(), str(project_id)),
            )
            if cursor.rowcount != 1:
                raise KeyError("Project not found; it was not renamed.")

    def delete_project(self, project_id: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM projects WHERE id = ?", (str(project_id),)
            )
            if cursor.rowcount != 1:
                raise KeyError("Project not found; it was not deleted.")

    def duplicate_project(self, project_id: str, new_name: str) -> str:
        source = self.get_project(project_id)
        if source is None:
            raise KeyError("Project not found; it was not duplicated.")
        return self.create_project(new_name, source["location"], source["config"])

    def export_project(self, project_id: str) -> str:
        source = self.get_project(project_id)
        if source is None:
            raise KeyError("Project not found; it was not exported.")
        payload = project_to_dict(source["name"], source["location"], source["config"])
        payload["exported_at"] = self._now()
        return json.dumps(payload, indent=2, allow_nan=False)

    def import_project(self, json_text: str) -> str:
        try:
            payload = json.loads(json_text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid project JSON: {exc.msg}") from exc
        name, location, config = project_from_dict(payload)
        return self.create_project(name, location, config)
