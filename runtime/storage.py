"""Open the small SQLite store and apply local migrations atomically."""
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading

from runtime.errors import BusinessError

BASE = Path(__file__).resolve().parents[1]
DOMAIN = BASE / "domain"

# Schema initialization is process-local and path-keyed. Store the file identity so
# a test harness that deletes and recreates a database at the same path is seen
# as a new store rather than incorrectly skipping migration.
_INITIALIZED_FILES: dict[str, tuple[int, int]] = {}

# Keep one idle peer connection per file database. Closing the last connection in
# WAL mode can run a checkpoint and remove WAL files; retaining an anchor makes
# short-lived command connections cheap enough for the millisecond lookup SLA.
_ANCHORS: dict[str, sqlite3.Connection] = {}
_ANCHOR_LOCK = threading.Lock()


def location():
    return Path(os.environ.get("SERVICE_DATABASE", "./data/service.sqlite3"))


def db_key(path=None):
    path = Path(path) if path is not None else location()
    return str(path.resolve())


def statements(path):
    buffer = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        buffer.append(line)
        value = "".join(buffer)
        if sqlite3.complete_statement(value):
            yield value.strip()
            buffer.clear()
    if any(line.strip() and not line.lstrip().startswith("--") for line in buffer):
        raise RuntimeError(f"Incomplete SQL in {path.name}")


def _file_identity(path: str) -> tuple[int, int] | None:
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return stat.st_dev, stat.st_ino


def initialize(conn):
    db_file = conn.execute("PRAGMA database_list").fetchone()[2] or ""
    identity = _file_identity(db_file) if db_file and db_file != ":memory:" else None
    if identity is not None and _INITIALIZED_FILES.get(db_file) == identity:
        return
    schema = DOMAIN / "schema.sql"
    migrations = sorted((DOMAIN / "migrations").glob("*.sql"))
    known = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='service_metadata'"
    ).fetchone()
    if known and not migrations and conn.execute(
        "SELECT 1 FROM service_metadata WHERE name='schema:domain'"
    ).fetchone():
        if identity is not None:
            _INITIALIZED_FILES[db_file] = identity
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sql in statements(BASE / "runtime" / "schema.sql"):
            conn.execute(sql)
        for key, path in [("schema:domain", schema), *((f"schema:{p.name}", p) for p in migrations)]:
            if not path.is_file() or conn.execute(
                "SELECT 1 FROM service_metadata WHERE name=?", (key,),
            ).fetchone():
                continue
            for sql in statements(path):
                conn.execute(sql)
            conn.execute("INSERT INTO service_metadata VALUES (?, 'applied')", (key,))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    if identity is not None:
        _INITIALIZED_FILES[db_file] = identity


def connect(path=None):
    path = Path(path) if path is not None else location()
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
        path = path.resolve()
    conn = sqlite3.connect(path, timeout=8)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        # NORMAL is durable enough for this local command store and avoids an
        # fsync on every short event/order commit during latency-sensitive loops.
        conn.execute("PRAGMA synchronous=NORMAL")
        initialize(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def anchor(path=None):
    """Return the process-wide idle anchor connection for a file database."""
    key = db_key(path)
    with _ANCHOR_LOCK:
        conn = _ANCHORS.get(key)
        if conn is None:
            conn = connect(key)
            _ANCHORS[key] = conn
        return conn


@contextmanager
def transaction(path=None, *, write=True):
    raw_path = Path(path) if path is not None else location()
    if str(raw_path) != ":memory:":
        anchor(path)
    conn = connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.commit()
    except sqlite3.IntegrityError as error:
        conn.rollback()
        raise BusinessError("This record conflicts with persistent constraints", code="constraint") from error
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
