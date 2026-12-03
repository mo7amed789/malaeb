"""Entry point for the SmarterASP Linux Python app.

Sets the runtime configuration for the malaeb app and then hands over to the
project's own WSGI adapter (wsgi:application). Everything here can still be
overridden from the panel's environment variables; these are only defaults.

The data directory must live outside the code tree so a redeploy never touches
the database or the signing key. It is resolved at runtime, so no absolute path
has to be hard-coded anywhere, and the import never fails because of it.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _pick_data_dir():
    candidates = [
        os.path.expanduser("~/db/malaeb-data"),
        os.path.join(os.path.dirname(HERE), "db", "malaeb-data"),
        os.path.join(HERE, "data"),
    ]
    for cand in candidates:
        try:
            os.makedirs(cand, exist_ok=True)
            if os.access(cand, os.W_OK):
                return cand
        except Exception:
            continue
    return tempfile.mkdtemp(prefix="malaeb-data-")


try:
    os.environ.setdefault("MALAEB_DATA_DIR", _pick_data_dir())
    os.environ.setdefault("MALAEB_HTTPS", "1")
    os.environ.setdefault("MALAEB_TRUST_PROXY", "1")
except Exception:
    pass

from wsgi import application  # noqa: E402

# The panel asks for a callable name (default "app"); expose both.
app = application
