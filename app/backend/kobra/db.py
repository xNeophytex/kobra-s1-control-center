"""SQLite-Datenbank mit Schemaversion und Migrationen."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

# Jede Migration erhöht die Version um 1. Nie eine alte Migration ändern.
MIGRATIONS: list[tuple[int, list[str]]] = [
    (
        1,
        [
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
        ],
    ),
    (
        2,
        [
            """
            CREATE TABLE IF NOT EXISTS spools (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL DEFAULT '',
                manufacturer TEXT,
                material TEXT,
                color_name TEXT,
                color_hex TEXT,
                multi_color INTEGER NOT NULL DEFAULT 0,
                color_style TEXT,
                net_weight_g REAL,
                tare_weight_g REAL,
                remaining_g REAL,
                remaining_source TEXT,
                diameter_mm REAL NOT NULL DEFAULT 1.75,
                purchase_price_eur REAL,
                price_per_kg_eur REAL,
                purchase_date TEXT,
                vendor TEXT,
                storage_location TEXT,
                shelf TEXT,
                lot TEXT,
                notes TEXT,
                last_dried_at TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_spools_code ON spools(code)",
            """
            CREATE TABLE IF NOT EXISTS spool_dryings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                spool_id INTEGER NOT NULL REFERENCES spools(id) ON DELETE CASCADE,
                dried_at TEXT NOT NULL,
                temp_c REAL,
                duration_min REAL,
                note TEXT,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_spool_dryings_spool ON spool_dryings(spool_id)",
            """
            CREATE TABLE IF NOT EXISTS spool_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                spool_id INTEGER REFERENCES spools(id) ON DELETE SET NULL,
                slot_index INTEGER,
                grams REAL NOT NULL,
                cost_eur REAL,
                material TEXT,
                source TEXT NOT NULL,
                job_ref TEXT,
                note TEXT,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_spool_usage_spool ON spool_usage(spool_id)",
            """
            CREATE TABLE IF NOT EXISTS ace_assignments (
                slot_index INTEGER PRIMARY KEY,
                spool_id INTEGER REFERENCES spools(id) ON DELETE SET NULL,
                assigned_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS nozzle_state (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                total_g REAL NOT NULL DEFAULT 0,
                abrasive_g REAL NOT NULL DEFAULT 0,
                nozzle_type TEXT NOT NULL DEFAULT 'brass',
                diameter_mm REAL NOT NULL DEFAULT 0.4,
                last_changed_at TEXT,
                installed_at TEXT,
                updated_at TEXT NOT NULL
            )
            """,
            """
            INSERT OR IGNORE INTO nozzle_state(id, total_g, abrasive_g, nozzle_type, diameter_mm, updated_at)
            VALUES (1, 0, 0, 'brass', 0.4, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
            """,
            """
            CREATE TABLE IF NOT EXISTS nozzle_resets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nozzle_id INTEGER NOT NULL DEFAULT 1,
                reset_at TEXT NOT NULL,
                old_total_g REAL,
                old_abrasive_g REAL,
                old_nozzle_type TEXT,
                note TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS job_tracking (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_ref TEXT NOT NULL UNIQUE,
                source TEXT NOT NULL,
                filename TEXT,
                status TEXT NOT NULL,
                progress_pct REAL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                supplies_usage_mm REAL,
                fed_mm_json TEXT,
                loaded_slot INTEGER,
                charged INTEGER NOT NULL DEFAULT 0,
                attributed_json TEXT,
                note TEXT,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_job_tracking_status ON job_tracking(status)",
            """
            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                stored_name TEXT NOT NULL UNIQUE,
                size_bytes INTEGER NOT NULL,
                sha256 TEXT,
                uploaded_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                analysis_json TEXT,
                analysis_error TEXT,
                preview_name TEXT,
                preview_mime TEXT,
                cloud_file_id INTEGER,
                cloud_uploaded_at TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS cloud_files_cache (
                cloud_file_id INTEGER PRIMARY KEY,
                data_json TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS queue_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                position INTEGER NOT NULL,
                source TEXT NOT NULL,
                file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
                cloud_file_id INTEGER,
                gcode_id INTEGER,
                filename TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                slot_map_json TEXT,
                required_json TEXT,
                check_json TEXT,
                error TEXT,
                note TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                ended_at TEXT,
                job_ref TEXT,
                attempts INTEGER NOT NULL DEFAULT 0
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_queue_items_status ON queue_items(status, position)",
        ],
    ),
    (
        3,
        [
            # Welle 5: Druckhistorie, Benachrichtigungen, Wartung, Materialprofile,
            # Datei-Favoriten/Notizen sowie Fehlercodes im Job-Tracking.
            """
            CREATE TABLE IF NOT EXISTS print_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_ref TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                source TEXT,
                filename TEXT,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                duration_s REAL,
                progress_pct REAL,
                supplies_usage_mm REAL,
                error_code INTEGER,
                error_message TEXT,
                note TEXT,
                attributed_json TEXT,
                usage_json TEXT,
                file_id INTEGER,
                queue_item_id INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_print_history_ended ON print_history(ended_at)",
            "CREATE INDEX IF NOT EXISTS idx_print_history_status ON print_history(status)",
            "ALTER TABLE job_tracking ADD COLUMN error_code INTEGER",
            "ALTER TABLE job_tracking ADD COLUMN error_message TEXT",
            "ALTER TABLE files ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE files ADD COLUMN notes TEXT",
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                kind TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'info',
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                data_json TEXT NOT NULL DEFAULT '{}',
                read INTEGER NOT NULL DEFAULT 0,
                dedupe_key TEXT UNIQUE,
                delivery_json TEXT
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at)",
            "CREATE INDEX IF NOT EXISTS idx_notifications_read ON notifications(read)",
            """
            CREATE TABLE IF NOT EXISTS maintenance_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                interval_hours REAL,
                interval_days INTEGER,
                notes TEXT,
                last_done_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS maintenance_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL REFERENCES maintenance_tasks(id) ON DELETE CASCADE,
                done_at TEXT NOT NULL,
                prints_since INTEGER,
                hours_since REAL,
                note TEXT,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_maintenance_logs_task ON maintenance_logs(task_id, done_at)",
            """
            CREATE TABLE IF NOT EXISTS material_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                material TEXT NOT NULL UNIQUE,
                nozzle_temp_c INTEGER,
                bed_temp_c INTEGER,
                drying_temp_c INTEGER,
                drying_hours REAL,
                max_nozzle_temp_c INTEGER,
                max_bed_temp_c INTEGER,
                notes TEXT,
                is_builtin INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            "INSERT OR IGNORE INTO maintenance_tasks(name, created_at, updated_at) VALUES "
            "('Düsenwechsel', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('Düse reinigen', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('Druckbett reinigen', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('Druckplatte kontrollieren', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('Achsen schmieren', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('Riemen kontrollieren', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('Lüfter reinigen', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('ACE-Einheit reinigen', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now')), "
            "('Filamentreste entfernen', strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'), strftime('%Y-%m-%dT%H:%M:%S+00:00', 'now'))",
        ],
    ),
    (
        4,
        [
            # Welle 5 Nachbesserung: Dedupe-Marken getrennt von Meldungszeilen,
            # damit gelöschte Meldungen nicht sofort wieder erscheinen.
            """
            CREATE TABLE IF NOT EXISTS notification_dedupe (
                dedupe_key TEXT PRIMARY KEY,
                created_at TEXT NOT NULL
            )
            """,
            "INSERT OR IGNORE INTO notification_dedupe(dedupe_key, created_at) "
            "SELECT dedupe_key, created_at FROM notifications WHERE dedupe_key IS NOT NULL",
        ],
    ),
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._conn: aiosqlite.Connection | None = None

    @property
    def path(self) -> Path:
        return self._path

    @property
    def is_connected(self) -> bool:
        return self._conn is not None

    def _require(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Datenbank ist nicht verbunden.")
        return self._conn

    async def connect(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.execute("PRAGMA busy_timeout=5000")
        await self._conn.commit()
        await self._migrate()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _migrate(self) -> None:
        conn = self._require()
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL
            )
            """
        )
        await conn.commit()
        cursor = await conn.execute("SELECT version FROM schema_migrations")
        rows = await cursor.fetchall()
        await cursor.close()
        applied = {int(row["version"]) for row in rows}

        for version, statements in MIGRATIONS:
            if version in applied:
                continue
            for statement in statements:
                await conn.execute(statement)
            await conn.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                (version, _now_iso()),
            )
            await conn.commit()

    async def schema_version(self) -> int:
        conn = self._require()
        cursor = await conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM schema_migrations"
        )
        row = await cursor.fetchone()
        await cursor.close()
        return int(row["v"]) if row else 0

    async def get_setting(self, key: str) -> str | None:
        conn = self._require()
        cursor = await conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        )
        row = await cursor.fetchone()
        await cursor.close()
        return str(row["value"]) if row else None

    async def set_setting(self, key: str, value: str) -> None:
        conn = self._require()
        await conn.execute(
            """
            INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                           updated_at = excluded.updated_at
            """,
            (key, value, _now_iso()),
        )
        await conn.commit()

    async def set_settings(self, values: dict[str, str]) -> None:
        """Schreibt mehrere Einstellungen in einer Transaktion (alles oder nichts)."""
        if not values:
            return
        conn = self._require()
        now = _now_iso()
        try:
            await conn.executemany(
                """
                INSERT INTO settings(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                               updated_at = excluded.updated_at
                """,
                [(key, value, now) for key, value in values.items()],
            )
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise

    # ------------------------------------------------ Generische Helfer (Welle 4)
    async def execute(self, sql: str, params: tuple | list = ()) -> int:
        """Führt eine Anweisung aus, committet und liefert die lastrowid."""
        conn = self._require()
        cursor = await conn.execute(sql, params)
        await conn.commit()
        row_id = cursor.lastrowid
        await cursor.close()
        return int(row_id or 0)

    async def executemany(self, sql: str, rows: list | tuple) -> None:
        conn = self._require()
        await conn.executemany(sql, rows)
        await conn.commit()

    async def fetchone(self, sql: str, params: tuple | list = ()) -> dict | None:
        conn = self._require()
        cursor = await conn.execute(sql, params)
        row = await cursor.fetchone()
        await cursor.close()
        return dict(row) if row is not None else None

    async def fetchall(self, sql: str, params: tuple | list = ()) -> list[dict]:
        conn = self._require()
        cursor = await conn.execute(sql, params)
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

    def size_bytes(self) -> int:
        # Hauptdatei plus WAL/SHM, damit die Diagnose die tatsächliche
        # Größe der SQLite-Dateien zeigt.
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += (self._path.parent / (self._path.name + suffix)).stat().st_size
            except OSError:
                pass
        return total
