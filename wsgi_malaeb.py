"""Entry point for the SmarterASP Linux Python app.

Sets the runtime configuration for the malaeb app and then hands over to the
project's own WSGI adapter (wsgi:application). Everything here can still be
overridden from the panel's environment variables; these are only defaults.

The site tree on this host is read-only, so the data directory has to live
somewhere writable outside it. The panel's environment variables are not
reaching the process reliably, so the path is resolved here from an ordered
list of candidates: the first one that can actually be created, written to and
cleaned up wins. Every candidate that fails is logged with its errno so the
runtime log says exactly what the filesystem refused.

There is deliberately no temporary-directory fallback: a site that cannot
persist bookings must fail loudly rather than look healthy and lose data.
"""
import errno
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

ACCOUNT = "/srv/hosting/accounts/malaeb2026-001"

CANDIDATES = [
    os.environ.get("MALAEB_DATA_DIR", "").strip(),
    ACCOUNT + "/db/malaeb-data",
    ACCOUNT + "/db",
    ACCOUNT + "/www/db/malaeb-data",
    os.path.expanduser("~/db/malaeb-data"),
    ACCOUNT + "/malaeb-data",
]


def _log(msg):
    try:
        sys.stderr.write("malaeb-boot: %s\n" % msg)
        sys.stderr.flush()
    except Exception:
        pass


def _writable(path):
    """Create the directory and prove it takes a file. Returns (ok, reason)."""
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as exc:
        return False, "mkdir %s" % (errno.errorcode.get(exc.errno, exc.errno),)
    probe = os.path.join(path, ".malaeb-write-probe")
    try:
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True, "ok"
    except OSError as exc:
        return False, "write %s" % (errno.errorcode.get(exc.errno, exc.errno),)


_chosen = ""
_tried = []
for _cand in CANDIDATES:
    if not _cand:
        continue
    if _cand in [t[0] for t in _tried]:
        continue
    _ok, _why = _writable(_cand)
    _tried.append((_cand, _ok, _why))
    _log("candidate %s -> %s (%s)" % (_cand, "writable" if _ok else "no", _why))
    if _ok:
        _chosen = _cand
        break

if not _chosen:
    raise RuntimeError(
        "malaeb: no writable data directory found. Tried: %s. Set MALAEB_DATA_DIR to a writable "
        "path outside the read-only site tree." % "; ".join("%s [%s]" % (p, w) for p, _o, w in _tried)
    )

os.environ["MALAEB_DATA_DIR"] = _chosen
_log("using data dir %s" % _chosen)

os.environ.setdefault("MALAEB_HTTPS", "1")
os.environ.setdefault("MALAEB_TRUST_PROXY", "1")

from wsgi import application  # noqa: E402

# The panel asks for a callable name (default "app"); expose both.
app = application
