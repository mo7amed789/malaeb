# ملاعب (malaeb)

Football-pitch booking platform. Arabic, RTL. Python 3.8+ standard library and SQLite only, nothing to install.

## Run (Windows)
    python app.py 8091
Open http://localhost:8091 . A fresh install redirects the admin area to /setup, where you create the platform account.
The database (`malaeb.db`) and the signing key (`secret.key`) are created next to `app.py` on first run. Both are git-ignored. Never commit them.
Nothing is seeded: add your owner, then your pitch, then the InstaPay number from the dashboard.

## Options (environment variables)
- `MALAEB_HOST` bind address (default 127.0.0.1). Put a TLS reverse proxy (Caddy/nginx) in front before exposing it.
- `MALAEB_HTTPS=1` adds the Secure cookie flag and HSTS. Set it once the site is served over HTTPS.
- `MALAEB_TRUST_PROXY=1` read the client IP from the proxy's X-Forwarded-For (only behind a proxy you control).
- `MALAEB_SETUP_CODE=...` require this code on /setup (use it if the server is reachable before you finish setup).
- `python app.py --reset-platform-password` reset the platform password from the console.

## Deployment
`DEPLOY.md` covers hosting it free on PythonAnywhere (no card: WSGI file, virtualenv, static mapping,
three-month renewal) and, as a later option, an Oracle Cloud Always Free VM with gunicorn + nginx +
systemd. It lists the environment variables, exactly what the app writes at runtime, the backup
one-liner, and what breaks on a fresh server. Local use is unchanged.

## Layout
`app.py` routes and pages, `core.py` database, validation, security helpers and UI pieces, `static/` CSS, JS and the embedded Noto Sans Arabic font (SIL OFL, see static/FONT-LICENSE.txt).
See SECURITY.md for the security model and open items.
