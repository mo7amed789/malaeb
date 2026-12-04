"""Database layer: SQLite by default, MySQL when a config file says so.

The app was written against sqlite3, so this module keeps that path untouched and
adds a MySQL path behind the same tiny surface the app uses:

    c = db()
    c.execute(sql, params) -> cursor (fetchone/fetchall/lastrowid/rowcount, iterable)
    c.executescript(sql)
    c.commit() / c.rollback() / c.close()

Queries stay written in the SQLite dialect (`?` placeholders, `insert or ignore`,
`insert or replace`, `on conflict ... do update`) and are translated for MySQL in
one place, `to_mysql()`. Nothing in the app has to know which backend is live.

Configuration comes from an INI file, because the panel's environment variables
do not reach the Python process on this host:

    [mysql]
    host = mysql.example.com
    port = 3306
    user = malaeb
    password = ...
    database = malaeb

    [app]
    secret_key = <64 hex characters>

The file is looked for at $MALAEB_DB_CONFIG first, then in the account folders
that a deploy does not replace (`www/db` first), then next to the app and in
$HOME. With no MySQL section the app keeps using SQLite exactly as before, so
local runs on a laptop are unchanged.

MySQL note: SQLite's partial unique index (`... where status in (...)`) has no
MySQL equivalent, so the MySQL schema enforces the same rule with a generated
column plus a unique index on it. That keeps the double-booking guard at the
database, not only in application code.
"""
import configparser
import errno
import os
import re
import sqlite3
import stat as statmod
import sys

BASE = os.path.dirname(os.path.abspath(__file__))

# SmarterASP Linux account layout. `www/site1` is the code tree that Deploy Now
# replaces wholesale, so a config file kept there disappears on every deploy.
ACCOUNT = "/srv/hosting/accounts/malaeb2026-001"

# Folders outside the deploy tree, most preferred first. The hosting panel's File
# Manager can write them and the app can read them, so a deploy cannot wipe the
# config; `www/db` is the one to use.
DURABLE_DIRS = [ACCOUNT + "/www/db", ACCOUNT + "/db", ACCOUNT, ACCOUNT + "/www"]

# The panel refuses .ini uploads into /db ("Only .sql, .bak, and backup files can
# be uploaded to /db"), so the same INI content is also accepted under those
# names. Same content, same decoding, only the file name differs.
CONFIG_EXTS = (".ini", ".bak", ".sql", ".backup")

# Search order matters when more than one copy exists. Everything outside the
# deploy folder comes before the copy next to the app: the durable file must not
# be shadowed by a stale one that a deploy will delete anyway.
CONFIG_PATHS = (
    [os.environ.get("MALAEB_DB_CONFIG", "")]
    + [os.path.join(d, "malaeb-db" + ext) for d in DURABLE_DIRS for ext in CONFIG_EXTS]
    # Next to the app: right for local runs, wiped by a folder deploy on the host.
    + [os.path.join(BASE, "malaeb-db.ini"), os.path.expanduser("~/malaeb-db.ini")]
)

_cfg = None
_cfg_path = ""


def _decode(raw):
    """Decode config bytes. Panel editors sometimes save UTF-16 (with a BOM) or add a UTF-8 BOM."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if len(raw) >= 4 and raw[1:2] == b"\x00" and raw[3:4] == b"\x00":      # UTF-16 LE, no BOM
        return raw.decode("utf-16-le")
    if len(raw) >= 4 and raw[0:1] == b"\x00" and raw[2:3] == b"\x00":      # UTF-16 BE, no BOM
        return raw.decode("utf-16-be")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


_status = []


def _parse(path):
    """Read one candidate and parse it as INI. Returns (configparser, byte count)."""
    with open(path, "rb") as fh:
        raw = fh.read()
    text = _decode(raw).replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    cp = configparser.ConfigParser()
    cp.read_string(text, source=path)
    return cp, len(raw)


def _usable(cp):
    """True for a config the MySQL backend can actually use."""
    if not cp.has_section("mysql"):
        return False
    sec = cp["mysql"]
    return bool((sec.get("host") or "").strip()) and bool((sec.get("database") or "").strip())


def config():
    """Parsed INI file, or an empty config when there is none. Logs what it found, once.

    Every candidate is read, not just the first one that parses, so a stray file in
    a durable folder (a real .sql dump, say) cannot shadow the real config: the
    first candidate with a usable [mysql] section wins. A config with only [app]
    is still honoured when nothing has MySQL, which is how local runs work.
    """
    global _cfg, _cfg_path
    if _cfg is not None:
        return _cfg
    del _status[:]
    found = []
    for path in CONFIG_PATHS:
        if not path or not os.path.isfile(path):
            continue
        try:
            cp, size = _parse(path)
        except Exception as exc:  # noqa: BLE001
            _status.append("%s: cannot parse (%s)" % (path, type(exc).__name__))
            continue
        found.append((path, cp))
        _status.append("%s: read %d bytes, sections=%s" % (path, size, ",".join(cp.sections()) or "none"))
    chosen = next(((p, c) for p, c in found if _usable(c)), found[0] if found else None)
    if chosen:
        _cfg_path, _cfg = chosen
    else:
        _cfg = configparser.ConfigParser()
    looked = len([p for p in CONFIG_PATHS if p])
    sys.stderr.write("malaeb-db: config: %s; mysql section: %s; %d candidates\n" % (
        "; ".join(_status) or "nothing at any of %d candidate paths" % looked,
        _cfg.has_section("mysql"), looked))
    if not found:
        sys.stderr.write("malaeb-db: looked for: %s\n" % ", ".join(p for p in CONFIG_PATHS if p))
    # A second copy is a trap: it is silently ignored, and editing it looks like it
    # should work. Name the winner and the ignored copies on every boot.
    _shadowed = [p for p, _c in found if p != _cfg_path]
    if _shadowed:
        sys.stderr.write("malaeb-db: WARNING: using %s and ignoring %s\n" % (_cfg_path or "no file", ", ".join(_shadowed)))
    if _cfg_path and os.path.dirname(_cfg_path) == BASE:
        sys.stderr.write("malaeb-db: WARNING: %s is inside the deployed folder; a deploy deletes it. "
                         "Move it to %s/www/db/malaeb-db.bak\n" % (_cfg_path, ACCOUNT))
    # Show what is actually in the durable folders. A file with the wrong name, or a
    # folder the panel writes somewhere else, is invisible in a list of candidates.
    for _dir in DURABLE_DIRS:
        try:
            _names = sorted(os.listdir(_dir))
        except OSError as exc:
            sys.stderr.write("malaeb-db: cannot list %s (%s)\n" % (_dir, errno.errorcode.get(exc.errno, exc.errno)))
            continue
        if not _names:
            sys.stderr.write("malaeb-db: %s is empty\n" % _dir)
            continue
        _shown = []
        for _n in _names[:20]:
            _full = os.path.join(_dir, _n)
            try:
                _st = os.stat(_full)
                _shown.append("%s (%04o %d)" % (_n, statmod.S_IMODE(_st.st_mode), _st.st_size))
            except OSError:
                _shown.append(_n)
        sys.stderr.write("malaeb-db: %s holds: %s%s\n" % (_dir, ", ".join(_shown), "" if len(_names) <= 20 else ", ..."))
    return _cfg


def config_source():
    """Which config file the app booted with, for the admin diagnostics line."""
    config()
    return {
        "path": _cfg_path,
        "backend": backend(),
        "inside_deploy": bool(_cfg_path) and os.path.dirname(_cfg_path) == BASE,
        "candidates": len([p for p in CONFIG_PATHS if p]),
    }


def mysql_settings():
    """A dict of MySQL settings, or None when the app should use SQLite."""
    cp = config()
    if not cp.has_section("mysql"):
        # Environment fallback, for hosts where env vars do reach the process.
        if os.environ.get("MALAEB_MYSQL_HOST") and os.environ.get("MALAEB_MYSQL_DATABASE"):
            return {
                "host": os.environ["MALAEB_MYSQL_HOST"],
                "port": int(os.environ.get("MALAEB_MYSQL_PORT", "3306")),
                "user": os.environ.get("MALAEB_MYSQL_USER", ""),
                "password": os.environ.get("MALAEB_MYSQL_PASSWORD", ""),
                "database": os.environ["MALAEB_MYSQL_DATABASE"],
            }
        return None
    sec = cp["mysql"]
    if not sec.get("host") or not sec.get("database"):
        return None
    return {
        "host": sec.get("host"),
        "port": int(sec.get("port") or 3306),
        "user": sec.get("user", ""),
        "password": sec.get("password", ""),
        "database": sec.get("database"),
    }


def backend():
    return "mysql" if mysql_settings() else "sqlite"


def config_secret():
    """Signing key from the config file, for hosts where no file can be written."""
    cp = config()
    if cp.has_section("app"):
        return (cp["app"].get("secret_key") or "").strip()
    return ""


# --------------------------------------------------------------------- MySQL SQL
def to_mysql(sql):
    """Translate one SQLite-dialect statement into MySQL dialect."""
    s = sql.strip()
    low = s.lower()
    if low.startswith("pragma"):
        return None
    if low in ("begin", "begin immediate", "begin exclusive", "begin transaction"):
        return "start transaction"
    s = re.sub(r"(?i)\binsert\s+or\s+replace\s+into\b", "replace into", s)
    s = re.sub(r"(?i)\binsert\s+or\s+ignore\s+into\b", "insert ignore into", s)
    s = re.sub(r"(?i)\bon\s+conflict\s*\([^)]*\)\s*do\s+update\s+set\b", "on duplicate key update", s)
    s = re.sub(r"(?i)\bexcluded\.(\w+)", r"values(\1)", s)
    s = s.replace("?", "%s")
    return s



class Row(dict):
    """A row that answers both by name and by position.

    The app was written against sqlite3.Row, which supports row["col"] and
    row[0]; PyMySQL's DictCursor only supports names. This bridges the two so
    neither style has to be rewritten.
    """

    def __init__(self, data):
        dict.__init__(self, data)
        self._values = list(data.values())

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return dict.__getitem__(self, key)

    def __getattr__(self, name):
        try:
            return dict.__getitem__(self, name)
        except KeyError:
            raise AttributeError(name)


def _wrap(row, mysql):
    if row is None or not mysql:
        return row
    return Row(row)


def _wrap_all(rows, mysql):
    if not mysql:
        return rows
    return [Row(r) for r in rows]


class _Cursor:
    """Uniform cursor: sqlite3 cursors and PyMySQL DictCursors behave differently."""

    def __init__(self, cur, mysql=False):
        self._cur = cur
        self._mysql = mysql

    def fetchone(self):
        return _wrap(self._cur.fetchone(), self._mysql)

    def fetchall(self):
        return _wrap_all(self._cur.fetchall(), self._mysql)

    def __iter__(self):
        return iter(_wrap_all(self._cur.fetchall(), self._mysql))

    @property
    def lastrowid(self):
        return self._cur.lastrowid

    @property
    def rowcount(self):
        return self._cur.rowcount


class SqliteConn:
    backend = "sqlite"

    def __init__(self, path):
        self._c = sqlite3.connect(path, timeout=10, isolation_level=None)
        self._c.row_factory = sqlite3.Row

    def execute(self, sql, params=()):
        return _Cursor(self._c.execute(sql, params))

    def executescript(self, script):
        self._c.executescript(script)

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        self._c.close()


class MysqlConn:
    backend = "mysql"

    def __init__(self, settings):
        try:
            import pymysql
        except ImportError:
            sys.path.insert(0, os.path.join(BASE, "vendor"))
            import pymysql  # noqa: F401
        self._c = pymysql.connect(
            host=settings["host"],
            port=settings["port"],
            user=settings["user"],
            password=settings["password"],
            database=settings["database"],
            charset="utf8mb4",
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
            connect_timeout=10,
            read_timeout=30,
            write_timeout=30,
        )

    def execute(self, sql, params=()):
        translated = to_mysql(sql)
        if translated is None:
            return _Cursor(_EmptyCursor(), mysql=True)
        cur = self._c.cursor()
        cur.execute(translated, params)
        return _Cursor(cur, mysql=True)

    def executescript(self, script):
        for stmt in [x.strip() for x in script.split(";")]:
            if stmt:
                self.execute(stmt)

    def commit(self):
        self._c.commit()

    def rollback(self):
        self._c.rollback()

    def close(self):
        try:
            self._c.close()
        except Exception:  # noqa: BLE001
            pass


class _EmptyCursor:
    """Stands in for statements that were dropped (PRAGMA on MySQL)."""

    lastrowid = None
    rowcount = 0

    def fetchone(self):
        return None

    def fetchall(self):
        return []


def connect(sqlite_path):
    settings = mysql_settings()
    if settings:
        return MysqlConn(settings)
    return SqliteConn(sqlite_path)


# ------------------------------------------------------------------- schema, columns
SQLITE_SCHEMA = """create table if not exists settings(k text primary key,v text);
        create table if not exists owners(id integer primary key,name text);
        create table if not exists users(id integer primary key,username text unique,role text,owner_id int,salt text,hash text,must_change int default 0,pw_ver int default 1,created text);
        create table if not exists customers(id integer primary key,phone text unique,name text,created text);
        create table if not exists audit(id integer primary key,ts text,ip text,event text,detail text,username text);
        create table if not exists activity(sid text primary key,last int);
        create table if not exists blocks(pitch_id int,day text,start_min int,primary key(pitch_id,day,start_min));
        create table if not exists refunds(id integer primary key,booking_id int,amount int,reason text,created text,status text default 'pending',done_at text);
        create table if not exists attempts(username text primary key,fails int default 0,locked_until text,last text);
        create table if not exists pitches(id integer primary key,owner_id int,name text,size text,price integer,evening_price integer default 0,active integer default 1,fee_override integer,open_h integer,close_h integer,slot_min integer);
        create table if not exists settlements(id integer primary key,owner_id int,period_start text,period_end text,owed int,paid int default 0,paid_at text,created text,gross int,deductions int default 0);
        create table if not exists bookings(id integer primary key,pitch_id int,day text,start_min int,end_min int,name text,phone text,
          amount int,status text,held_until text,pay_ref text,created text,owner_id int,gateway_fee int,platform_cut int,owner_cut int,settlement_id int,paid_total int,transfer_ref text,pay_note text,confirmed_by text,confirmed_at text,submitted_at text,reject_reason text,token text,cancelled_by text,cancelled_at text,adj_settlement_id int,customer_id int);
        create unique index if not exists uq_active_slot on bookings(pitch_id,day,start_min) where status in('held','awaiting','confirmed');
        create unique index if not exists uq_token on bookings(token) where token is not null;"""

MYSQL_SCHEMA = """
create table if not exists settings(k varchar(64) not null primary key, v text) engine=InnoDB default charset=utf8mb4;
create table if not exists owners(id int not null auto_increment primary key, name text) engine=InnoDB default charset=utf8mb4;
create table if not exists users(id int not null auto_increment primary key, username varchar(64) not null unique, role varchar(32), owner_id int, salt varchar(64), hash varchar(128), must_change int default 0, pw_ver int default 1, created varchar(32)) engine=InnoDB default charset=utf8mb4;
create table if not exists customers(id int not null auto_increment primary key, phone varchar(40) not null unique, name text, created varchar(32)) engine=InnoDB default charset=utf8mb4;
create table if not exists audit(id int not null auto_increment primary key, ts varchar(32), ip varchar(64), event varchar(64), detail text, username varchar(64), key idx_audit_id (id)) engine=InnoDB default charset=utf8mb4;
create table if not exists activity(sid varchar(160) not null primary key, last bigint) engine=InnoDB default charset=utf8mb4;
create table if not exists blocks(pitch_id int not null, `day` varchar(16) not null, start_min int not null, primary key(pitch_id, `day`, start_min)) engine=InnoDB default charset=utf8mb4;
create table if not exists refunds(id int not null auto_increment primary key, booking_id int, amount int, reason text, created varchar(32), status varchar(20) default 'pending', done_at varchar(32)) engine=InnoDB default charset=utf8mb4;
create table if not exists attempts(username varchar(64) not null primary key, fails int default 0, locked_until varchar(32), last varchar(32)) engine=InnoDB default charset=utf8mb4;
create table if not exists pitches(id int not null auto_increment primary key, owner_id int, name text, size text, price int, evening_price int default 0, active int default 1, fee_override int, open_h int, close_h int, slot_min int) engine=InnoDB default charset=utf8mb4;
create table if not exists settlements(id int not null auto_increment primary key, owner_id int, period_start varchar(32), period_end varchar(32), owed int, paid int default 0, paid_at varchar(32), created varchar(32), gross int, deductions int default 0) engine=InnoDB default charset=utf8mb4;
create table if not exists bookings(id int not null auto_increment primary key, pitch_id int, `day` varchar(16), start_min int, end_min int, name text, phone varchar(40),
  amount int, status varchar(20), held_until varchar(32), pay_ref varchar(128), created varchar(32), owner_id int, gateway_fee int, platform_cut int, owner_cut int, settlement_id int, paid_total int, transfer_ref varchar(128), pay_note text, confirmed_by varchar(64), confirmed_at varchar(32), submitted_at varchar(32), reject_reason text, token varchar(64), cancelled_by varchar(64), cancelled_at varchar(32), adj_settlement_id int, customer_id int,
  active_slot varchar(160) generated always as (case when status in ('held','awaiting','confirmed') then concat(pitch_id, '|', `day`, '|', start_min) end) stored,
  unique key uq_active_slot (active_slot),
  unique key uq_token (token)) engine=InnoDB default charset=utf8mb4;"""


def init_schema(c):
    """Create the schema for whichever backend is live, and return the backend name."""
    if c.backend == "mysql":
        c.executescript(MYSQL_SCHEMA)
        # The session id is the whole cookie (about 95 characters), and the first MySQL schema
        # made this column 64: every login then failed to record its session and bounced back
        # to /login. Widen it on databases created with the old width.
        try:
            row = c.execute("show columns from activity like 'sid'").fetchone()
            ctype = str(row["Type"] if row is not None else "")
            if ctype.lower().startswith("varchar(") and int(ctype[8:ctype.index(")")]) < 160:
                c.execute("alter table activity modify sid varchar(160) not null")
        except Exception as exc:  # noqa: BLE001
            sys.stderr.write("malaeb-db: could not widen activity.sid: %s\n" % exc)
    else:
        c.executescript(SQLITE_SCHEMA)
    return c.backend


def columns(c, table):
    """Column names of a table, portable across both backends."""
    if c.backend == "mysql":
        rows = c.execute(
            "select column_name as n from information_schema.columns where table_schema = database() and table_name = ?",
            (table,),
        ).fetchall()
        return {r["n"] for r in rows}
    return {r[1] for r in c.execute("pragma table_info(%s)" % table)}
