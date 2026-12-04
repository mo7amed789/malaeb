"""Entry point for the SmarterASP Linux Python app.

Sets the runtime configuration for the malaeb app and then hands over to the
project's own WSGI adapter (wsgi:application). Everything here can still be
overridden from the panel's environment variables; these are only defaults.

Two storage backends, decided by the same config file the app uses:

* MySQL configured (malaeb-db.ini with a [mysql] section): nothing needs to be
  writable, because the database is on the database server and the signing key
  comes from that file. The site tree here is read-only, so this is the mode
  this host runs in.
* No MySQL: SQLite needs a writable data directory outside the code tree, so
  one is resolved from an ordered list of candidates, logging every refusal.

There is no silent temporary fallback: a site that cannot persist bookings must
fail loudly rather than look healthy and lose data.
"""
import errno
import os
import stat as statmod
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ACCOUNT = "/srv/hosting/accounts/malaeb2026-001"
VOLATILE_PREFIXES = ("/tmp", "/var/tmp", "/dev/shm", "/run")


def _log(msg):
    try:
        sys.stderr.write("malaeb-boot: %s\n" % msg)
        sys.stderr.flush()
    except Exception:
        pass


def _allow_volatile():
    """True when running on throwaway storage was asked for explicitly."""
    if os.environ.get("MALAEB_ALLOW_VOLATILE") == "1":
        return True
    try:
        import dbcompat
        cp = dbcompat.config()
        if cp.has_section("app"):
            return (cp["app"].get("allow_volatile") or "").strip().lower() in ("1", "true", "yes", "on")
    except Exception:
        pass
    return False


def _probe(path):
    """mkdir + write + delete. Returns (ok, reason)."""
    if not path:
        return False, "empty"
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        return False, "mkdir %s" % errno.errorcode.get(exc.errno, exc.errno)
    probe = os.path.join(path, ".malaeb-write-probe")
    try:
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True, "ok"
    except OSError as exc:
        return False, "write %s" % errno.errorcode.get(exc.errno, exc.errno)


try:
    import dbcompat
    _mysql = bool(dbcompat.mysql_settings())
except Exception as _exc:  # noqa: BLE001
    _log("dbcompat unavailable (%s); assuming sqlite" % _exc)
    _mysql = False

if _mysql:
    _log("mysql backend configured; no writable data dir needed")
    os.environ.setdefault("MALAEB_HTTPS", "1")
    os.environ.setdefault("MALAEB_TRUST_PROXY", "1")
    try:
        from wsgi import application  # noqa: E402
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "malaeb: the MySQL backend could not start (%s: %s). Check host, user, password and "
            "database name in malaeb-db.ini, and that the database exists." % (type(exc).__name__, exc)
        )
    app = application
else:
    # ------------------------------------------------------------ diagnostics
    _log("uid=%s gid=%s cwd=%s" % (os.getuid(), os.getgid(), os.getcwd()))
    _log("HOME=%r TMPDIR=%r tempdir=%r" % (os.environ.get("HOME"), os.environ.get("TMPDIR"), tempfile.gettempdir()))
    for _path in (ACCOUNT, ACCOUNT + "/www", ACCOUNT + "/www/db", ACCOUNT + "/www/site1", HERE):
        try:
            _st = os.stat(_path)
            _log("stat %s mode=%04o uid=%s gid=%s" % (_path, statmod.S_IMODE(_st.st_mode), _st.st_uid, _st.st_gid))
        except OSError as exc:
            _log("stat %s -> %s" % (_path, errno.errorcode.get(exc.errno, exc.errno)))

    # ------------------------------------------------------------------ choosing
    _candidates = [
        os.environ.get("MALAEB_DATA_DIR", "").strip(),
        ACCOUNT + "/db/malaeb-data",
        ACCOUNT + "/db",
        ACCOUNT + "/www/db/malaeb-data",
        os.path.expanduser("~/malaeb-data") if os.environ.get("HOME") else "",
        ACCOUNT + "/malaeb-data",
        "/var/tmp/malaeb-data",
        "/dev/shm/malaeb-data",
        "/tmp/malaeb-data",
    ]
    _chosen = ""
    _tried = []
    for _cand in _candidates:
        if not _cand or _cand in [t[0] for t in _tried]:
            continue
        _ok, _why = _probe(_cand)
        _tried.append((_cand, _ok, _why))
        _log("candidate %s -> %s (%s)" % (_cand, "writable" if _ok else "no", _why))
        if _ok:
            _chosen = _cand
            break

    if not _chosen:
        raise RuntimeError(
            "malaeb: no writable data directory found and no MySQL config present. Tried: %s. "
            "Either upload the config to %s/www/db/ (the db folder next to site1, as malaeb-db.bak "
            "there, since the panel only takes .sql/.bak/.backup in that folder), or set MALAEB_DATA_DIR."
            % ("; ".join("%s [%s]" % (p, w) for p, _o, w in _tried), ACCOUNT)
        )

    if not _allow_volatile():
        raise RuntimeError(
            "malaeb: no MySQL config found (malaeb-db.ini missing or without a [mysql] section) and "
            "SQLite is only for development. Restore the config to %s/www/db/ (the db folder next "
            "to site1, which a deploy does not replace; name it malaeb-db.bak there, since the panel "
            "only accepts .sql/.bak/.backup in that folder), or set MALAEB_ALLOW_VOLATILE=1 to run on "
            "a local SQLite file on purpose. Config search: see the malaeb-db line above." % ACCOUNT)
    if _chosen.startswith(VOLATILE_PREFIXES):
        _log("VOLATILE data dir %s - bookings will NOT survive a restart" % _chosen)
        # Serving an empty temporary database looks healthy and silently loses every
        # booking, which is exactly how a missing malaeb-db.ini went unnoticed once.
        # Refuse instead, unless someone asks for the volatile mode on purpose.
        if not _allow_volatile():
            raise RuntimeError(
                "malaeb: the only writable directory found is %s, which does not survive a "
                "restart, and no MySQL config is present. Upload the config with a [mysql] "
                "section to %s/www/db/ (the db folder next to site1, as malaeb-db.bak), or set "
                "MALAEB_ALLOW_VOLATILE=1 to run on throwaway storage anyway." % (_chosen, ACCOUNT))
    else:
        _log("using data dir %s" % _chosen)

    os.environ["MALAEB_DATA_DIR"] = _chosen
    os.environ.setdefault("MALAEB_HTTPS", "1")
    os.environ.setdefault("MALAEB_TRUST_PROXY", "1")

    from wsgi import application  # noqa: E402

    # The panel asks for a callable name (default "app"); expose both.
    app = application
