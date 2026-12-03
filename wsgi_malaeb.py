"""Entry point for the SmarterASP Linux Python app.

Sets the runtime configuration for the malaeb app and then hands over to the
project's own WSGI adapter (wsgi:application). Everything it sets can still be
overridden from the panel or the environment; these are only defaults.

DATA_DIR must be a writable path outside the code tree so a redeploy never
touches the database or the signing key.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

DATA_DIR = os.path.expanduser("~/db/malaeb-data")
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    DATA_DIR = os.path.join(HERE, "data")
    os.makedirs(DATA_DIR, exist_ok=True)
os.environ.setdefault("MALAEB_DATA_DIR", DATA_DIR)
os.environ.setdefault("MALAEB_SETUP_CODE", "t5puxnk628")
os.environ.setdefault("MALAEB_HTTPS", "1")
os.environ.setdefault("MALAEB_TRUST_PROXY", "1")

from wsgi import application  # noqa: E402

# The panel asks for a callable name (default "app"); expose both.
app = application
