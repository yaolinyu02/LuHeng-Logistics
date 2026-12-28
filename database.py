"""SQLite storage, schema and online backups for the logistics dispatch system.

Only Python's standard library is used.  The database lives on the host PC;
desktop clients talk to the host over HTTP and never keep a local copy.
"""
from __future__ import annotations

import os
import re
import shutil
import sqlite3
import threading
from contextlib import closing
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

APP_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")
SCHEMA_VERSION = 3
APP_NAME = "物流调度管理系统"
APP_VERSION = "1.0.1-rc.2"

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("LOGISTICS_DATA_DIR") or (BASE_DIR / "data")).resolve()
DB_PATH = DATA_DIR / "logistics.db"
BACKUP_DIR = DATA_DIR / "backups"
WRITE_LOCK = threading.RLock()

DEFAULT_SETTINGS = {
    "stale_hours": "4",
    "pending_hours": "4",
    "confirm_hours": "2",
    "backup_interval_hours": "6",
    "backup_retention": "40",
    "is_demo": "0",
}

BODY_TYPES = {
    "box": "厢式",
    "high_fence": "高栏",
    "flatbed": "平板",
    "stake": "栏板",
}

SHIPMENT_STATUS = {
    "pending_dispatch": "待调度",
    "pending_confirmation": "待司机确认",
    "assigned": "已派车",
    "loaded": "已装货",
    "in_transit": "运输中",
    "arrived": "已到达卸货地",
    "completed": "已签收/已完成",
    "cancelled": "已取消",
    "exception": "运输异常",
    "superseded": "已拆分",
}
ACTIVE_ASSIGNMENT_STATUSES = (
    "pending_confirmation", "assigned", "loaded", "in_transit", "arrived", "exception"
)
TRACKING_STATUSES = ("assigned", "loaded", "in_transit", "arrived", "completed", "exception")
FORWARD_STATUSES = ("assigned", "loaded", "in_transit", "arrived", "completed")
TERMINAL_STATUSES = ("completed", "cancelled", "superseded")


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def local_now() -> datetime:
    return datetime.now(APP_TZ)


def parse_utc(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


REQUEST_SCHEMA = """CREATE TABLE IF NOT EXISTS order_requests (
    actor_id INTEGER NOT NULL REFERENCES users(id),
    request_key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    order_id INTEGER NOT NULL REFERENCES customer_orders(id),
    PRIMARY KEY(actor_id,request_key)
)"""

SCHEMA = r"""
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_by INTEGER,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('general_manager','dispatcher')),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip_address TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);

CREATE TABLE IF NOT EXISTS regions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS factories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    contact_name TEXT NOT NULL DEFAULT '',
    contact_phone TEXT NOT NULL DEFAULT '',
    province TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    usual_cargo TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS factory_assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    factory_id INTEGER NOT NULL REFERENCES factories(id),
    dispatcher_user_id INTEGER NOT NULL REFERENCES users(id),
    assigned_by INTEGER REFERENCES users(id),
    assigned_at TEXT NOT NULL,
    ended_at TEXT,
    ended_by INTEGER REFERENCES users(id),
    reason TEXT NOT NULL DEFAULT '',
    end_reason TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_factory_active_dispatcher
    ON factory_assignments(factory_id) WHERE ended_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_factory_assign_user
    ON factory_assignments(dispatcher_user_id, ended_at);

CREATE TABLE IF NOT EXISTS vehicle_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    body_type TEXT NOT NULL CHECK (body_type IN ('box','high_fence','flatbed','stake')),
    length_m REAL NOT NULL CHECK (length_m > 0),
    inner_length_m REAL,
    inner_width_m REAL,
    inner_height_m REAL,
    rated_load_kg REAL NOT NULL CHECK (rated_load_kg > 0),
    volume_m3 REAL,
    rain_protected INTEGER NOT NULL DEFAULT 0,
    shock_protected INTEGER NOT NULL DEFAULT 0,
    precision_suitable INTEGER NOT NULL DEFAULT 0,
    machinery_suitable INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    source_title TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plate_no TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL DEFAULT '',
    template_id INTEGER REFERENCES vehicle_templates(id),
    body_type TEXT NOT NULL CHECK (body_type IN ('box','high_fence','flatbed','stake')),
    length_m REAL NOT NULL CHECK (length_m > 0),
    inner_length_m REAL,
    inner_width_m REAL,
    inner_height_m REAL,
    rated_load_kg REAL NOT NULL CHECK (rated_load_kg > 0),
    volume_m3 REAL,
    rain_protected INTEGER NOT NULL DEFAULT 0,
    shock_protected INTEGER NOT NULL DEFAULT 0,
    precision_suitable INTEGER NOT NULL DEFAULT 0,
    machinery_suitable INTEGER NOT NULL DEFAULT 0,
    manual_status TEXT NOT NULL DEFAULT 'available'
        CHECK (manual_status IN ('available','maintenance','disabled')),
    status_note TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS drivers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_no TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    phone TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL CHECK (category IN ('internal','partner')),
    manual_status TEXT NOT NULL DEFAULT 'available'
        CHECK (manual_status IN ('available','unavailable','disabled')),
    status_note TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS driver_regions (
    driver_id INTEGER NOT NULL REFERENCES drivers(id) ON DELETE CASCADE,
    region_id INTEGER NOT NULL REFERENCES regions(id),
    PRIMARY KEY (driver_id, region_id)
);

CREATE TABLE IF NOT EXISTS driver_vehicle_bindings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    driver_id INTEGER NOT NULL REFERENCES drivers(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    changed_by INTEGER REFERENCES users(id),
    reason TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_driver_active_binding
    ON driver_vehicle_bindings(driver_id) WHERE ended_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_vehicle_active_binding
    ON driver_vehicle_bindings(vehicle_id) WHERE ended_at IS NULL;

CREATE TABLE IF NOT EXISTS customer_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT NOT NULL UNIQUE,
    factory_id INTEGER NOT NULL REFERENCES factories(id),
    factory_code_snapshot TEXT NOT NULL,
    factory_name_snapshot TEXT NOT NULL,
    origin TEXT NOT NULL,
    destination TEXT NOT NULL,
    destination_region_id INTEGER REFERENCES regions(id),
    pickup_start_at TEXT NOT NULL,
    pickup_end_at TEXT NOT NULL,
    delivery_deadline_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    customer_freight_cents INTEGER NOT NULL DEFAULT 0 CHECK (customer_freight_cents >= 0),
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    cancelled_at TEXT,
    cancelled_by INTEGER REFERENCES users(id),
    cancel_reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_orders_factory_created
    ON customer_orders(factory_id, created_at);
CREATE INDEX IF NOT EXISTS idx_orders_created ON customer_orders(created_at);

CREATE TABLE IF NOT EXISTS shipments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_order_id INTEGER NOT NULL REFERENCES customer_orders(id),
    seq_no INTEGER NOT NULL,
    shipment_no TEXT NOT NULL UNIQUE,
    cargo_name TEXT NOT NULL,
    cargo_description TEXT NOT NULL DEFAULT '',
    weight_kg REAL NOT NULL CHECK (weight_kg > 0),
    volume_m3 REAL NOT NULL CHECK (volume_m3 > 0),
    min_length_m REAL NOT NULL CHECK (min_length_m >= 0),
    required_body_type TEXT CHECK (required_body_type IS NULL OR required_body_type IN ('box','high_fence','flatbed','stake')),
    rain_sensitive INTEGER NOT NULL DEFAULT 0,
    shock_sensitive INTEGER NOT NULL DEFAULT 0,
    precision_sensitive INTEGER NOT NULL DEFAULT 0,
    large_machinery INTEGER NOT NULL DEFAULT 0,
    pickup_start_at TEXT NOT NULL,
    pickup_end_at TEXT NOT NULL,
    delivery_deadline_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    customer_freight_cents INTEGER NOT NULL DEFAULT 0 CHECK (customer_freight_cents >= 0),
    driver_freight_cents INTEGER NOT NULL DEFAULT 0 CHECK (driver_freight_cents >= 0),
    status TEXT NOT NULL DEFAULT 'pending_dispatch'
        CHECK (status IN ('pending_dispatch','pending_confirmation','assigned','loaded','in_transit',
                          'arrived','completed','cancelled','exception','superseded')),
    status_since_at TEXT NOT NULL,
    eta_at TEXT,
    last_tracking_at TEXT,
    last_location_text TEXT,
    latest_tracking_id INTEGER,
    completed_at TEXT,
    completed_by INTEGER REFERENCES users(id),
    cancelled_at TEXT,
    cancelled_by INTEGER REFERENCES users(id),
    cancel_reason TEXT NOT NULL DEFAULT '',
    superseded_at TEXT,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (customer_order_id, seq_no)
);
CREATE INDEX IF NOT EXISTS idx_shipments_order ON shipments(customer_order_id);
CREATE INDEX IF NOT EXISTS idx_shipments_status ON shipments(status);

CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shipment_id INTEGER NOT NULL REFERENCES shipments(id),
    seq_no INTEGER NOT NULL,
    driver_id INTEGER NOT NULL REFERENCES drivers(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    driver_name_snapshot TEXT NOT NULL,
    driver_category_snapshot TEXT NOT NULL,
    driver_regions_snapshot TEXT NOT NULL DEFAULT '',
    vehicle_plate_snapshot TEXT NOT NULL,
    vehicle_name_snapshot TEXT NOT NULL DEFAULT '',
    vehicle_body_type_snapshot TEXT NOT NULL,
    vehicle_length_snapshot REAL NOT NULL,
    vehicle_rated_load_snapshot REAL NOT NULL,
    is_temp_vehicle INTEGER NOT NULL DEFAULT 0,
    vehicle_change_reason TEXT NOT NULL DEFAULT '',
    driver_freight_cents INTEGER NOT NULL DEFAULT 0 CHECK (driver_freight_cents >= 0),
    proposed_by INTEGER NOT NULL REFERENCES users(id),
    proposed_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('pending_confirmation','assigned','loaded','in_transit','arrived','exception','completed',
         'refused','unable','cancelled','reassigned')),
    active INTEGER NOT NULL DEFAULT 1,
    reserved_from_at TEXT NOT NULL,
    reserved_until_at TEXT NOT NULL,
    response_by INTEGER REFERENCES users(id),
    responded_at TEXT,
    response_reason TEXT NOT NULL DEFAULT '',
    completed_at TEXT,
    released_at TEXT,
    release_reason TEXT NOT NULL DEFAULT '',
    UNIQUE (shipment_id, seq_no)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_assignment_active_per_shipment
    ON assignments(shipment_id) WHERE active = 1;
CREATE INDEX IF NOT EXISTS idx_assignments_driver_active
    ON assignments(driver_id, active, reserved_from_at, reserved_until_at);
CREATE INDEX IF NOT EXISTS idx_assignments_vehicle_active
    ON assignments(vehicle_id, active, reserved_from_at, reserved_until_at);

CREATE TABLE IF NOT EXISTS tracking_updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shipment_id INTEGER NOT NULL REFERENCES shipments(id),
    assignment_id INTEGER REFERENCES assignments(id),
    location_text TEXT NOT NULL,
    location_province TEXT NOT NULL DEFAULT '',
    location_city TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('assigned','loaded','in_transit','arrived','completed','exception')),
    eta_at TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL REFERENCES users(id),
    actor_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tracking_shipment ON tracking_updates(shipment_id, created_at);

CREATE TABLE IF NOT EXISTS timeline_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_order_id INTEGER NOT NULL REFERENCES customer_orders(id),
    shipment_id INTEGER REFERENCES shipments(id),
    event_type TEXT NOT NULL,
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    created_by INTEGER REFERENCES users(id),
    actor_name TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_timeline_order ON timeline_events(customer_order_id, created_at);
CREATE INDEX IF NOT EXISTS idx_timeline_shipment ON timeline_events(shipment_id, created_at);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    actor_user_id INTEGER REFERENCES users(id),
    actor_name TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL DEFAULT '',
    target_id TEXT NOT NULL DEFAULT '',
    target_label TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    ip_address TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_logs(actor_user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_logs(action, created_at);

CREATE TRIGGER IF NOT EXISTS trg_audit_no_update BEFORE UPDATE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'AUDIT_LOG_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete BEFORE DELETE ON audit_logs
BEGIN SELECT RAISE(ABORT, 'AUDIT_LOG_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_tracking_no_update BEFORE UPDATE ON tracking_updates
BEGIN SELECT RAISE(ABORT, 'TRACKING_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_tracking_no_delete BEFORE DELETE ON tracking_updates
BEGIN SELECT RAISE(ABORT, 'TRACKING_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_timeline_no_update BEFORE UPDATE ON timeline_events
BEGIN SELECT RAISE(ABORT, 'TIMELINE_IMMUTABLE'); END;
CREATE TRIGGER IF NOT EXISTS trg_timeline_no_delete BEFORE DELETE ON timeline_events
BEGIN SELECT RAISE(ABORT, 'TIMELINE_IMMUTABLE'); END;
"""

REQUIRED_TABLES = {
    "users", "settings", "factories", "factory_assignments", "vehicle_templates",
    "vehicles", "drivers", "driver_regions", "driver_vehicle_bindings",
    "customer_orders", "shipments", "assignments", "tracking_updates",
    "timeline_events", "audit_logs", "sessions",
}


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def write_tx() -> Iterator[sqlite3.Connection]:
    """Serialize writers in this process and take SQLite's write reservation."""
    with WRITE_LOCK:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()


@contextmanager
def read_conn() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def _schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def _migrate_schema(conn: sqlite3.Connection, version: int) -> None:
    """In-place, additive migrations. Every pre-migration state is backed up first."""
    if version >= SCHEMA_VERSION:
        return
    if version < 2:
        # v2 introduces money.  Values are stored as integer fen (1 yuan = 100 fen)
        # so sums, margin and audit history never suffer floating point drift.
        additions = (
            ("customer_orders", "customer_freight_cents",
             "INTEGER NOT NULL DEFAULT 0 CHECK (customer_freight_cents >= 0)"),
            ("shipments", "driver_freight_cents",
             "INTEGER NOT NULL DEFAULT 0 CHECK (driver_freight_cents >= 0)"),
            ("assignments", "driver_freight_cents",
             "INTEGER NOT NULL DEFAULT 0 CHECK (driver_freight_cents >= 0)"),
        )
        for table, column, definition in additions:
            columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
            if column not in columns:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    if version < 3:
        # v3 allocates the customer's contract freight to each shipment, so a
        # cancelled vehicle no longer leaves its revenue in the order margin.
        columns = {r[1] for r in conn.execute("PRAGMA table_info(shipments)").fetchall()}
        if "customer_freight_cents" not in columns:
            conn.execute(
                "ALTER TABLE shipments ADD COLUMN customer_freight_cents "
                "INTEGER NOT NULL DEFAULT 0 CHECK (customer_freight_cents >= 0)"
            )
        # Backfill legacy data. Single-vehicle orders carry the whole contract
        # price. For already-split orders allocate by planned driver cost (or
        # equally when all costs are zero), only across non-cancelled tasks.
        # Integer cents are preserved exactly by assigning rounding remainder
        # to the final effective task.
        for order in conn.execute("SELECT id, customer_freight_cents FROM customer_orders ORDER BY id").fetchall():
            total = int(order["customer_freight_cents"] or 0)
            effective = conn.execute(
                "SELECT id, driver_freight_cents FROM shipments "
                "WHERE customer_order_id=? AND status NOT IN ('cancelled','superseded') ORDER BY seq_no, id",
                (order["id"],),
            ).fetchall()
            if not effective or total <= 0:
                continue
            if len(effective) == 1:
                shares = [total]
            else:
                weights = [max(0, int(s["driver_freight_cents"] or 0)) for s in effective]
                weight_sum = sum(weights)
                if weight_sum > 0:
                    shares = [total * w // weight_sum for w in weights]
                else:
                    shares = [total // len(effective)] * len(effective)
                shares[-1] += total - sum(shares)
            for shipment, share in zip(effective, shares):
                conn.execute("UPDATE shipments SET customer_freight_cents=? WHERE id=?", (share, shipment["id"]))
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def init_schema() -> None:
    """Create/upgrade schema.  Existing databases are backed up before migration."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    existing = DB_PATH.exists() and DB_PATH.stat().st_size > 0
    if existing:
        with read_conn() as probe:
            name = probe.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
            version = _schema_version(probe) if name else 0
        if version > SCHEMA_VERSION:
            raise ValueError("数据库版本高于当前程序，请使用新版程序打开")
        if name and version < SCHEMA_VERSION:
            backup_database("pre-migration")
    with WRITE_LOCK:
        conn = connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            conn.execute(REQUEST_SCHEMA)
            now = utcnow()
            for key, value in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO settings(key,value,updated_at) VALUES (?,?,?)",
                    (key, value, now),
                )
            current_version = _schema_version(conn)
            _migrate_schema(conn, current_version)
            _verify_structure(conn)
            conn.commit()
        finally:
            conn.close()


_BACKUP_NAME_RE = re.compile(r"^logistics-(\d{8}-\d{6}-\d{6})-(manual|startup|scheduled|pre-migration|pre-restore|upload)\.db$")
BACKUP_REASON_LABELS = {
    "manual": "手动备份",
    "startup": "启动自动备份",
    "scheduled": "定时自动备份",
    "pre-migration": "升级前备份",
    "pre-restore": "恢复前安全备份",
    "upload": "上传的备份",
}


def _new_backup_path(reason: str) -> Path:
    safe_reason = reason if reason in BACKUP_REASON_LABELS else "manual"
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f")
    return BACKUP_DIR / f"logistics-{stamp}-{safe_reason}.db"


def _backup_unlocked(reason: str) -> Path:
    if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
        raise RuntimeError("数据库尚未创建，无法备份")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    target = _new_backup_path(reason)
    tmp = target.with_suffix(".tmp")
    source = connect()
    try:
        destination = sqlite3.connect(str(tmp))
        try:
            source.backup(destination)
        finally:
            destination.close()
        os.replace(tmp, target)
    finally:
        source.close()
        if tmp.exists():
            tmp.unlink()
    if reason != "pre-restore":
        _prune_automatic_backups(reason)
    return target


def backup_database(reason: str = "manual") -> Path:
    """Create a transactionally consistent backup using SQLite's online API."""
    with WRITE_LOCK:
        path = _backup_unlocked(reason)
    return path


def _automatic_retention() -> int:
    try:
        with read_conn() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key='backup_retention'").fetchone()
        return max(5, min(200, int(row["value"]) if row else 40))
    except Exception:
        return 40


def _prune_automatic_backups(reason: str, protected=()) -> None:
    # Manual backups and uploaded recovery points are kept until the manager removes them.
    if reason not in ("startup", "scheduled", "pre-migration", "pre-restore"):
        return
    keep = _automatic_retention()
    auto = []
    for path in BACKUP_DIR.glob("logistics-*.db"):
        m = _BACKUP_NAME_RE.match(path.name)
        if m and m.group(2) in ("startup", "scheduled", "pre-migration", "pre-restore"):
            auto.append(path)
    auto.sort(key=lambda p: p.name, reverse=True)
    excess = len(auto) - keep
    for old in reversed(auto):
        if excess <= 0:
            break
        if old in protected:
            continue
        try:
            old.unlink()
            excess -= 1
        except OSError:
            pass


def list_backup_files() -> list[dict]:
    backups: list[dict] = []
    if not BACKUP_DIR.exists():
        return backups
    for path in BACKUP_DIR.glob("logistics-*.db"):
        m = _BACKUP_NAME_RE.match(path.name)
        if not m:
            continue
        reason = m.group(2)
        stat = path.stat()
        backups.append({
            "name": path.name,
            "reason": reason,
            "reason_label": BACKUP_REASON_LABELS.get(reason, reason),
            "size_bytes": stat.st_size,
            "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "manual": reason in ("manual", "upload"),
        })
    backups.sort(key=lambda b: b["name"], reverse=True)
    return backups


def backup_path_for(name: str) -> Path | None:
    if not isinstance(name, str) or not _BACKUP_NAME_RE.match(name):
        return None
    path = (BACKUP_DIR / name).resolve()
    if path.parent != BACKUP_DIR.resolve() or not path.is_file():
        return None
    return path


def validate_backup_file(path: Path) -> None:
    """Raise ValueError with a user-facing explanation if a file is not restorable."""
    if not path.exists() or path.stat().st_size == 0:
        raise ValueError("备份文件为空或不存在")
    probe = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        integrity = [r[0] for r in probe.execute("PRAGMA integrity_check").fetchall()]
        if integrity != ["ok"]:
            raise ValueError("备份文件未通过 SQLite 完整性检查")
        tables = {r[0] for r in probe.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        missing = sorted(REQUIRED_TABLES - tables)
        if missing:
            raise ValueError("该文件不是本系统的完整备份，缺少必要数据表")
        version = int(probe.execute("PRAGMA user_version").fetchone()[0])
        if version < 1 or version > SCHEMA_VERSION:
            raise ValueError(f"备份的数据版本为 {version}，当前程序支持恢复版本 1 至 {SCHEMA_VERSION}")
    except sqlite3.DatabaseError as exc:
        raise ValueError("备份文件已损坏或不是有效的 SQLite 数据库") from exc
    finally:
        probe.close()


def _verify_structure(conn: sqlite3.Connection) -> None:
    """Compare by name so older migrations may append columns in a different order."""
    with closing(sqlite3.connect(":memory:")) as model:
        model.executescript(SCHEMA)
        model.execute(REQUEST_SCHEMA)
        for (table,) in model.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
            def fields(db):
                return {r[1]: (r[2].upper(), r[3], r[5]) for r in db.execute(f'PRAGMA table_info("{table}")')}
            actual = fields(conn)
            if any(actual.get(k) != v for k, v in fields(model).items()):
                raise ValueError(f"数据库表 {table} 字段或主键不完整，已停止操作")
        for kind, name in model.execute("SELECT type,name FROM sqlite_master WHERE type IN ('index','trigger') AND sql IS NOT NULL"):
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type=? AND name=?", (kind, name)).fetchone():
                raise ValueError(f"数据库缺少必要索引或触发器 {name}")


def restore_from_file(source_path: Path) -> str:
    # Stage in a private temporary SQLite file. SQLite backup commits the
    # destination atomically only after all pages have been copied.
    with WRITE_LOCK, closing(sqlite3.connect("", isolation_level=None)) as stage:
        validate_backup_file(source_path)
        with closing(sqlite3.connect(source_path.resolve().as_uri() + "?mode=ro", uri=True)) as source:
            source.backup(stage)
        stage.execute("PRAGMA foreign_keys=ON")
        stage.row_factory = sqlite3.Row
        stage.execute("BEGIN")
        _migrate_schema(stage, _schema_version(stage))
        stage.execute(REQUEST_SCHEMA)
        _verify_structure(stage)
        if stage.execute("PRAGMA foreign_key_check").fetchone() or stage.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("备份存在关联或完整性错误，原库未变更")
        stage.execute("DELETE FROM sessions")
        stage.commit()
        safety = _backup_unlocked("pre-restore")
        with closing(connect()) as dest:
            stage.backup(dest)
        _prune_automatic_backups("pre-restore", (source_path.resolve(), safety))
        return safety.name


def reset_database_files() -> None:
    """Destructive helper used only by explicit CLI demo reset, never by web APIs."""
    with WRITE_LOCK:
        for suffix in ("", "-wal", "-shm"):
            path = Path(str(DB_PATH) + suffix)
            if path.exists():
                path.unlink()


__all__ = [
    "APP_TZ", "SCHEMA_VERSION", "APP_NAME", "APP_VERSION", "BASE_DIR", "DATA_DIR",
    "DB_PATH", "BACKUP_DIR", "WRITE_LOCK", "BODY_TYPES", "SHIPMENT_STATUS",
    "ACTIVE_ASSIGNMENT_STATUSES", "TRACKING_STATUSES", "FORWARD_STATUSES", "TERMINAL_STATUSES",
    "utcnow", "local_now", "parse_utc", "connect", "write_tx", "read_conn", "init_schema",
    "backup_database", "list_backup_files", "backup_path_for", "validate_backup_file",
    "restore_from_file", "reset_database_files", "BACKUP_REASON_LABELS",
]
