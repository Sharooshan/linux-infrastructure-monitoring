

import sqlite3
from pathlib import Path
from datetime import datetime, timezone

PROJECT_ROOT = Path(__file__).resolve().parent.parent

LOG_DIRECTORY = PROJECT_ROOT / "reports"
DATABASE_PATH = LOG_DIRECTORY / "service_history.db"


def get_connection():
    LOG_DIRECTORY.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row

    return connection


def initialize_service_logger():
    """Create the service history table if it does not exist."""

    with get_connection() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS service_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                server_ip TEXT NOT NULL,
                service_name TEXT NOT NULL,
                action TEXT NOT NULL,
                previous_status TEXT,
                final_status TEXT,
                success INTEGER NOT NULL,
                message TEXT,
                created_at TEXT NOT NULL
            )
        """)

        connection.commit()


def log_service_action(
    server_ip,
    service_name,
    action,
    previous_status=None,
    final_status=None,
    success=False,
    message=""
):
    """Save one service management operation."""

    initialize_service_logger()

    created_at = datetime.now(timezone.utc).isoformat()

    with get_connection() as connection:
        cursor = connection.execute("""
            INSERT INTO service_history (
                server_ip,
                service_name,
                action,
                previous_status,
                final_status,
                success,
                message,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            server_ip,
            service_name,
            action,
            previous_status,
            final_status,
            1 if success else 0,
            message,
            created_at
        ))

        connection.commit()

        return cursor.lastrowid


def get_service_history(server_ip=None, limit=100):
    """Retrieve recent service management records."""

    initialize_service_logger()

    limit = max(1, min(int(limit), 1000))

    with get_connection() as connection:

        if server_ip:
            rows = connection.execute("""
                SELECT *
                FROM service_history
                WHERE server_ip = ?
                ORDER BY id DESC
                LIMIT ?
            """, (server_ip, limit)).fetchall()

        else:
            rows = connection.execute("""
                SELECT *
                FROM service_history
                ORDER BY id DESC
                LIMIT ?
            """, (limit,)).fetchall()

    return [dict(row) for row in rows]


def clear_service_history():
    """Delete all service management history."""

    initialize_service_logger()

    with get_connection() as connection:
        connection.execute("DELETE FROM service_history")
        connection.commit()
