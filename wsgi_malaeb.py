"""Entry point for the SmarterASP Linux Python app.

Sets the runtime configuration for the malaeb app and then hands over to the
project's own WSGI adapter (wsgi:application). Everything here can still be
overridden from the panel's environment variables; these are only defaults.

This build is deliberately noisy: the account tree turned out to be read-only
for the application process, so before choosing a data directory it prints the
identity and environment of the process, the permissions of the host's db
folder, and a probe of every plausible writable location. One deploy should
therefore say whether this host has any persistent writable path at all.

There is no silent temporary fallback: if the only writable place is volatile,
that is logged as VOLATILE in capitals so nobody mistakes it for persistence,
and if nothing is writable the boot fails with the full list of refusals.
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


# ---------------------------------------------------------------- diagnostics
_log("uid=%s gid=%s cwd=%s" % (os.getuid(), os.getgid(), os.getcwd()))
_log("HOME=%r TMPDIR=%r tempdir=%r" % (os.environ.get("HOME"), os.environ.get("TMPDIR"), tempfile.gettempdir()))
_log("env keys: %s" % ",".join(sorted(os.environ.keys())))
for _path in (ACCOUNT, ACCOUNT + "/www", ACCOUNT + "/www/db", ACCOUNT + "/www/site1", HERE):
    try:
        _st = os.stat(_path)
        _log("stat %s mode=%04o uid=%s gid=%s" % (_path, statmod.S_IMODE(_st.st_mode), _st.st_uid, _st.st_gid))
    except OSError as exc:
        _log("stat %s -> %s" % (_path, errno.errorcode.get(exc.errno, exc.errno)))

# Any environment value that looks like a directory, so we do not miss a
# writable path the host expects us to use.
_env_dirs = []
for _key in sorted(os.environ):
    _val = os.environ.get(_key) or ""
    if _val.startswith("/") and len(_val) < 200 and os.path.isdir(_val):
        _env_dirs.append((_key, _val))
        _log("env dir %s=%s" % (_key, _val))

# ------------------------------------------------------------------ choosing
candidates = [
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
for _key, _val in _env_dirs:
    candidates.append(os.path.join(_val, "malaeb-data"))

chosen = ""
tried = []
seen = set()
for cand in candidates:
    if not cand or cand in seen:
        continue
    seen.add(cand)
    ok, why = _probe(cand)
    tried.append((cand, ok, why))
    _log("candidate %s -> %s (%s)" % (cand, "writable" if ok else "no", why))
    if ok:
        chosen = cand
        break

if not chosen:
    raise RuntimeError(
        "malaeb: no writable data directory found. Tried: %s"
        % "; ".join("%s [%s]" % (p, w) for p, _o, w in tried)
    )

if chosen.startswith(VOLATILE_PREFIXES):
    _log("VOLATILE data dir %s - bookings will NOT survive a restart" % chosen)
else:
    _log("using data dir %s" % chosen)

os.environ["MALAEB_DATA_DIR"] = chosen
os.environ.setdefault("MALAEB_HTTPS", "1")
os.environ.setdefault("MALAEB_TRUST_PROXY", "1")

from wsgi import application  # noqa: E402

# The panel asks for a callable name (default "app"); expose both.
app = application
