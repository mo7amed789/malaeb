# Deploying malaeb (free, no card)

Primary path: **PythonAnywhere free tier** - no card, one web app on `username.pythonanywhere.com`,
HTTPS included, persistent disk in your home directory. Later path, if a card ever exists for identity
verification: **Oracle Cloud Always Free VM** (your own VM, your own disk, no charge inside the free
limits), same repository, same SQLite file.

Local use is unchanged: `python app.py 8091` still creates `malaeb.db` and `secret.key` next to
`app.py` and behaves exactly as before.

## What is in the branch

| File | Why |
| --- | --- |
| `wsgi.py` | WSGI entry point (`wsgi:application`). Drives the real `http.server` handler over a socket pair, so the host runs the same code path as local: routes, CSRF, sessions, static files, redirects, error pages. Calls `init()` on import. |
| `requirements.txt` | `gunicorn==23.0.0` for the VM path. PythonAnywhere does not need it (it runs its own uWSGI); installing it there is harmless. The app itself imports nothing outside the standard library. |
| `core.py` | One configurable data directory (`MALAEB_DATA_DIR`) holds the database and the signing key; every seeded setting can be overridden with `MALAEB_<KEY>`. |
| `DEPLOY.md` | This file. |

## Environment variables

| Variable | What it does | Default |
| --- | --- | --- |
| `MALAEB_DATA_DIR` | The one writable directory: SQLite file and signing key live here. **Point it at a path outside the code tree** so a redeploy never touches the bookings. | the code directory |
| `MALAEB_SECRET_KEY` | Session/CSRF signing key, 64 hex characters. Optional if `secret.key` already exists in the data dir. | reads/creates `secret.key` |
| `MALAEB_DB` | Explicit SQLite file path (overrides the data dir for the DB only). | `<data dir>/malaeb.db` |
| `MALAEB_KEY_FILE` | Explicit signing-key path. | `<data dir>/secret.key` |
| `MALAEB_HTTPS=1` | `Secure` cookie flag + HSTS. Set it on any HTTPS host. | off |
| `MALAEB_TRUST_PROXY=1` | Take the client IP from `X-Forwarded-For`. Set it behind PythonAnywhere or nginx so per-IP limits and audit rows are real. | off |
| `MALAEB_SETUP_CODE` | Requires a code on `/setup`. Set it before the site is reachable. | off |
| `MALAEB_HOST` | Bind address for `python app.py` only (not used under a WSGI server). | 127.0.0.1 |
| `MALAEB_PLATFORM_FEE`, `MALAEB_HOLD_MIN`, `MALAEB_REFUND_HOURS`, `MALAEB_OPEN_H`, `MALAEB_CLOSE_H`, `MALAEB_SLOT_MIN`, `MALAEB_EVENING_FROM`, `MALAEB_IDLE_OWNER_MIN`, `MALAEB_IDLE_ADMIN_MIN`, `MALAEB_INSTAPAY_HANDLE`, `MALAEB_INSTAPAY_NOTE` | Seed values for a fresh database's settings table. An existing database keeps what it has. | the previous hardcoded values |

## Outbound internet

The app makes **no outbound HTTP calls at runtime**: no payment SDK, no telemetry, no font or CDN
fetch, no logo download. Everything it serves is local:

- fonts: `static/NotoSansArabic-*.woff`, preloaded from `/static/`, no Google Fonts;
- styles, scripts, images: `/static/app.css`, `theme.js`, `app.js`, `hero.jpg`, `pitch-1.jpg`,
  `pitch-2.jpg`, `instapay.png`, `logo.svg`; the favicon is an inline SVG data URI;
- the Content-Security-Policy is `default-src 'none'` with `style-src 'self'`, `script-src 'self'`,
  `font-src 'self'`, `img-src 'self' data:` - a CDN link could not load even if one crept in.

So PythonAnywhere's outbound allowlist only affects the *setup* commands (`git clone` from GitHub,
`pip install` from PyPI - both allowed on free accounts), never the running site. Payment is the manual
InstaPay transfer the customer makes from their own phone; nothing server-side calls a payment provider.

## What the app writes at runtime

All of it under `MALAEB_DATA_DIR` unless noted:

| Path | When | Note |
| --- | --- | --- |
| `<data dir>/malaeb.db` + `-wal` + `-shm` | every booking, hold, audit row, session-activity write | the whole business data; back it up |
| `<data dir>/secret.key` | first boot, if `MALAEB_SECRET_KEY` is unset | 32 random bytes, mode 600; losing it signs everyone out |
| `__pycache__/` | Python bytecode | inside the code tree; harmless, and outside the data dir by nature |
| process log | request log | stderr: PythonAnywhere's error log, journald under systemd |

No uploads, no runtime-generated images, no logos written at runtime, no log files, no backup files
created by the app: the only pictures in the product (hero, pitch photos, InstaPay wordmark) are
committed files in `static/`.

## Backup (one line, safe while the app runs)

    python3 -c "import sqlite3,datetime as d;s=sqlite3.connect('/home/USER/malaeb-data/malaeb.db');b=sqlite3.connect('/home/USER/malaeb-data/backup-%s.db'%d.date.today());s.backup(b);b.close()"

SQLite's online backup API, consistent with WAL while bookings are coming in. Keep a copy off the
machine now and then. `secret.key` is not inside the database: copy it once, separately, or set
`MALAEB_SECRET_KEY` and store that value in the same safe place.

---

# Path A - PythonAnywhere free (no card)

Free tier: one web app on `username.pythonanywhere.com` with HTTPS, one web worker, ~512 MB of disk in
your home directory, a daily CPU allowance (plenty for a single pitch), no custom domain (that needs a
paid plan), and no card at any point.

The repository is private, so pick one way to get the code there:

- **Upload** (simplest): on GitHub open the repo > Code > Download ZIP, then on PythonAnywhere
  **Files** tab > Upload the zip into `/home/USER/`, and in a Bash console `unzip malaeb-main.zip -d malaeb`.
- **Deploy key**: GitHub repo > Settings > Deploy keys > add the public key of a keypair you generate on
  PythonAnywhere (`ssh-keygen -t ed25519 -C pa-malaeb`), then `git clone git@github.com:mo7amed789/malaeb.git`.
  Read-only access, no account password on the server.

1. **Create the account** at pythonanywhere.com (free "Beginner", no card), then open **Consoles > Bash**.

2. **Put the code and a virtualenv in place** (this is the upload route; adjust the folder name):

       cd ~
       unzip malaeb-main.zip -d malaeb        # gives ~/malaeb/app or ~/malaeb-main; the WSGI path below must match
       cd ~/malaeb/app
       mkvirtualenv malaeb --python=/usr/bin/python3.10
       pip install -r requirements.txt
       mkdir -p ~/malaeb-data && chmod 700 ~/malaeb-data
       python3 -c "import secrets;print(secrets.token_hex(32))"     # the signing key, keep it

3. **Web tab > Add a new web app > Manual configuration > Python 3.10** (match the interpreter you used
   above; `python3 --version` in the console tells you which one PythonAnywhere has).

4. On the same Web tab set **Virtualenv** to `/home/USER/.virtualenvs/malaeb`.

5. Open the **WSGI configuration file** link (it is `/var/www/USER_pythonanywhere_com_wsgi.py`) and
   replace its whole contents with:

       import os, sys
       os.environ.setdefault("MALAEB_DATA_DIR", "/home/USER/malaeb-data")
       os.environ.setdefault("MALAEB_SECRET_KEY", "<the 64 hex characters from step 2>")
       os.environ.setdefault("MALAEB_SETUP_CODE", "<a one-time code you choose>")
       os.environ.setdefault("MALAEB_HTTPS", "1")        # PythonAnywhere terminates HTTPS
       os.environ.setdefault("MALAEB_TRUST_PROXY", "1")  # so per-IP limits see real addresses
       sys.path.insert(0, "/home/USER/malaeb/app")
       from wsgi import application   # noqa: E402

   Replace every `USER` with your username and the code path with where you unzipped the project.

6. **Static files** (Web tab, "Static files" section): add

       URL:      /static/
       Directory: /home/USER/malaeb/app/static

   Without the mapping the app still serves the fonts and images through Python - just slower and
   against the CPU allowance.

7. Press **Reload** (big green button). Open `https://USER.pythonanywhere.com/setup`, enter the setup
   code, create the platform admin. Then delete the `MALAEB_SETUP_CODE` line from the WSGI file and
   Reload again (`/setup` refuses once an admin exists, but there is no reason to leave the code there).

8. **Renewal**: free web apps run for three months at a time. The Web tab shows
   *"Run until 3 months from today"* with a **Renew** button (and PythonAnywhere emails a reminder).
   Click it when it appears; if it lapses the app is disabled until you renew, the files and the
   database stay intact.

9. **Backups**: **Tasks** tab > create a daily task (free accounts get one) with the one-liner from the
   backup section, pointing at `/home/USER/malaeb-data/`. The files stay in your home directory;
   download a copy occasionally (Files tab).

10. **Updates**: upload the new zip (or `git pull` in a console), then **Reload** on the Web tab. The
    data directory is outside the code folder, so the bookings file is never touched.

11. **Limits worth knowing**: one web worker (fine - the app's one-time passwords and rate limiter live
    in process memory, so more workers would be worse, not better); ~100 CPU-seconds/day, which is a lot
    of page views for a booking page; the app sleeps between requests and wakes on the next one.

---

# Path B - Oracle Cloud Always Free VM (later, if a card exists for identity verification)

Always Free gives a real VM with a real disk at no charge inside the free limits. Signup asks for a card
to verify identity; the free resources are not billed. Ubuntu 22.04/24.04, domain `malaeb.example.com`.

1. **Create the VM**: Compute > Instances > Create. Image Ubuntu, any "Always Free eligible" shape.
   Download the SSH key, note the public IP.
2. **Open the ports**: subnet Security List, ingress TCP 80 and 443 from 0.0.0.0/0. Oracle's Ubuntu
   images also block them in iptables:

       sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
       sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
       sudo netfilter-persistent save

3. **Install**:

       sudo apt update && sudo apt install -y python3-venv git nginx
       sudo adduser --system --group --home /srv/malaeb malaeb
       sudo -u malaeb git clone <repo-url> /srv/malaeb/app
       sudo -u malaeb python3 -m venv /srv/malaeb/venv
       sudo -u malaeb /srv/malaeb/venv/bin/pip install -r /srv/malaeb/app/requirements.txt
       sudo install -d -o malaeb -g malaeb -m 700 /var/lib/malaeb /var/backups/malaeb

4. **`/etc/malaeb.env`** (mode 600, root):

       MALAEB_DATA_DIR=/var/lib/malaeb
       MALAEB_SECRET_KEY=<openssl rand -hex 32>
       MALAEB_HTTPS=1
       MALAEB_TRUST_PROXY=1
       MALAEB_SETUP_CODE=<a one-time code>

5. **`/etc/systemd/system/malaeb.service`**:

       [Unit]
       Description=malaeb booking
       After=network.target

       [Service]
       User=malaeb
       Group=malaeb
       WorkingDirectory=/srv/malaeb/app
       EnvironmentFile=/etc/malaeb.env
       Environment=PYTHONDONTWRITEBYTECODE=1
       ExecStart=/srv/malaeb/venv/bin/gunicorn --workers 1 --threads 8 --timeout 30 --bind 127.0.0.1:8091 wsgi:application
       Restart=always
       RestartSec=3
       NoNewPrivileges=true
       PrivateTmp=true

       [Install]
       WantedBy=multi-user.target

       sudo systemctl daemon-reload && sudo systemctl enable --now malaeb

6. **nginx** `/etc/nginx/sites-available/malaeb`:

       server {
           listen 80;
           server_name malaeb.example.com;
           client_max_body_size 1m;
           location / {
               proxy_pass http://127.0.0.1:8091;
               proxy_set_header Host $host;
               proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
               proxy_set_header X-Forwarded-Proto $scheme;
           }
       }

       sudo ln -s /etc/nginx/sites-available/malaeb /etc/nginx/sites-enabled/malaeb
       sudo rm -f /etc/nginx/sites-enabled/default
       sudo nginx -t && sudo systemctl reload nginx

7. **HTTPS**: point the domain's A record at the VM IP, then

       sudo apt install -y certbot python3-certbot-nginx
       sudo certbot --nginx -d malaeb.example.com

8. **First visit**: `https://malaeb.example.com/setup`, setup code, create the admin.
9. **Nightly backup** (root crontab):

       15 3 * * * python3 -c "import sqlite3,datetime as d;s=sqlite3.connect('/var/lib/malaeb/malaeb.db');b=sqlite3.connect('/var/backups/malaeb-%s.db'%d.date.today());s.backup(b);b.close()"

10. **Updates**: `sudo -u malaeb git -C /srv/malaeb/app pull && sudo systemctl restart malaeb`.

---

# What breaks on a fresh server

- **The first visit must be `/setup`**, and until the platform admin exists every `/admin` URL redirects
  there. Anyone who reaches it first can create the admin - set `MALAEB_SETUP_CODE` before the URL is
  public (on PythonAnywhere the app is reachable the moment you press Reload).
- **`MALAEB_DATA_DIR` must exist and be writable by the process.** SQLite does not create a missing
  directory; the app exits with a database error instead.
- **`secret.key` must survive redeploys.** It lives in the data directory, not the repo; if it is lost,
  every session is invalidated and everyone signs in again.
- **`MALAEB_HTTPS=1` and `MALAEB_TRUST_PROXY=1` are both required on any HTTPS host.** Without the first,
  cookies go out without the Secure flag; without the second, every client looks like the proxy and
  per-IP throttling and the audit log become useless.
- **One web worker.** The one-time owner passwords and the rate limiter are in process memory: with two
  workers a password created by one would 404 on the other, and limits would split. PythonAnywhere free
  gives exactly one; the VM command above pins `--workers 1 --threads 8`.
- **Private repo on PythonAnywhere needs an upload or a deploy key** - a plain `git clone` will ask for
  credentials that free accounts do not have.
- **Python 3.8+** is the floor; both paths ship something newer.
- **The free PythonAnywhere app expires every three months** until renewed from the Web tab; the VM has
  no such expiry but does need OS updates.
