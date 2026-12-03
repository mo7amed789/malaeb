"""Entry point for the SmarterASP Linux Python app.

Sets the runtime configuration for the malaeb app and then hands over to the
project's own WSGI adapter (wsgi:application). Everything here can still be
overridden from the panel's environment variables; these are only defaults.

The data directory must live outside the code tree so a redeploy never touches
the database or the signing key. The site tree on this host is read-only, so
MALAEB_DATA_DIR should point at the account's writable db folder. This file
never falls back to a temporary directory: a site that cannot persist bookings
must fail loudly instead of looking healthy and losing data on restart.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _writable(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".malaeb-write-probe")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


_data_dir = os.environ.get("MALAEB_DATA_DIR", "").strip()
if not _data_dir:
    for _cand in (
        os.path.expanduser("~/db/malaeb-data"),
        os.path.join(os.path.dirname(HERE), "db", "malaeb-data"),
        os.path.join(HERE, "data"),
    ):
        if _writable(_cand):
            _data_dir = _cand
            break
    if not _data_dir:
        raise RuntimeError(
            "malaeb: no writable data directory found. Set MALAEB_DATA_DIR to a writable "
            "path outside the read-only site tree (for example the account's db folder)."
        )
    os.environ["MALAEB_DATA_DIR"] = _data_dir
elif not _writable(_data_dir):
    raise RuntimeError(
        "malaeb: MALAEB_DATA_DIR=%s is not writable. Point it at the account's db folder." % _data_dir
    )

os.environ.setdefault("MALAEB_HTTPS", "1")
os.environ.setdefault("MALAEB_TRUST_PROXY", "1")

from wsgi import application  # noqa: E402

# The panel asks for a callable name (default "app"); expose both.
app = application
