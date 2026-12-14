
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
REPORT_DIR = BASE_DIR / "reports"
DB_PATH = REPORT_DIR / "health_history.db"


def init_db():
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(DB_PATH) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS server_health (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_time TEXT NOT NULL,
                server TEXT NOT NULL,
                cpu_usage REAL,
                cpu_status TEXT,
                memory_usage REAL,
                memory_status TEXT,
                disk_usage REAL,
                disk_status TEXT,
                docker_status TEXT,
                nginx_status TEXT,
                uptime TEXT,
                overall_status TEXT,
                error TEXT
            )
        """)

        connection.execute("""
            CREATE INDEX IF NOT EXISTS idx_server_scan_time
            ON server_health (server, scan_time)
        """)


def save_scan(records):
    if not records:
        return

    rows = [
        (
            record["Last Scan"],
            record["Server"],
            record["CPU %"],
            record["CPU Status"],
            record["Memory %"],
            record["Memory Status"],
            record["Disk %"],
            record["Disk Status"],
            record["Docker"],
            record["Nginx"],
            record["Uptime"],
            record["Overall Status"],
            record["Error"]
        )
        for record in records
    ]

    with sqlite3.connect(DB_PATH) as connection:
        connection.executemany("""
            INSERT INTO server_health (
                scan_time,
                server,
                cpu_usage,
                cpu_status,
                memory_usage,
                memory_status,
                disk_usage,
                disk_status,
                docker_status,
                nginx_status,
                uptime,
                overall_status,
                error
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, rows)
