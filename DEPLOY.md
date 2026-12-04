# Deploying malaeb (free, no card)

Two paths, same repository, same SQLite file, same code:

- **Path A - PythonAnywhere free tier**: no card at any point, one web app on `username.pythonanywhere.com`,
  HTTPS included, persistent disk in your home directory. Good for a trial, a demo, one pitch.
- **Path B - your own Ubuntu 24.04 VM**: Azure for Students ($100 credit, no card at sign-up) or any
  other VPS, including Oracle Always Free if a card ever exists for identity verification. A real
  server, a real disk, no shared CPU allowance.

Local use is unchanged: `python app.py 8091` still creates `malaeb.db` and `secret.key` next to
`app.py` and behaves exactly as before.

## What the deployment adds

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

```
python3 -c "import sqlite3,datetime as d;s=sqlite3.connect('/home/USER/malaeb-data/malaeb.db');b=sqlite3.connect('/home/USER/malaeb-data/backup-%s.db'%d.date.today());s.backup(b);b.close()"
```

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
  PythonAnywhere (`ssh-keygen -t ed25519 -C pa-malaeb`), then clone over SSH. Read-only access, no
  account password on the server.

1. **Create the account** at pythonanywhere.com (free "Beginner", no card), then open **Consoles > Bash**.

2. **Put the code and a virtualenv in place** (this is the upload route; adjust the folder name):

```
cd ~
unzip malaeb-main.zip -d malaeb        # check where app.py ended up: ~/malaeb/app or ~/malaeb-main
cd ~/malaeb/app
mkvirtualenv malaeb --python=/usr/bin/python3.10
pip install -r requirements.txt
mkdir -p ~/malaeb-data && chmod 700 ~/malaeb-data
python3 -c "import secrets;print(secrets.token_hex(32))"     # the signing key, keep it
```

3. **Web tab > Add a new web app > Manual configuration > Python 3.10** (match the interpreter you used
   above; `python3 --version` in the console tells you which one PythonAnywhere has).

4. On the same Web tab set **Virtualenv** to `/home/USER/.virtualenvs/malaeb`.

5. Open the **WSGI configuration file** link (it is `/var/www/USER_pythonanywhere_com_wsgi.py`) and
   replace its whole contents with this, filling in your username, your code path, the key from step 2
   and a one-time setup code:

```python
import os, sys
os.environ.setdefault("MALAEB_DATA_DIR", "/home/USER/malaeb-data")
os.environ.setdefault("MALAEB_SECRET_KEY", "<the 64 hex characters from step 2>")
os.environ.setdefault("MALAEB_SETUP_CODE", "<a one-time code you choose>")
os.environ.setdefault("MALAEB_HTTPS", "1")        # PythonAnywhere terminates HTTPS
os.environ.setdefault("MALAEB_TRUST_PROXY", "1")  # so per-IP limits see real addresses
sys.path.insert(0, "/home/USER/malaeb/app")
from wsgi import application   # noqa: E402
```

6. **Static files** (Web tab, "Static files" section): add

```
URL:       /static/
Directory: /home/USER/malaeb/app/static
```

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

# Path B - Ubuntu 24.04 VM (Azure for Students, or any VPS)

Azure for Students gives $100 of credit and 750 free hours a month of a B1s VM for 12 months, no card at
sign-up. The VM itself is small (1 vCPU, 1 GB) and plenty for this app: SQLite, one worker, a booking
page. The credit pays for the disk, the public IP and the bandwidth around it, so keep the VM stopped
(deallocated) when nobody needs it and the credit lasts much longer. Oracle Always Free works the same
way with the same commands; it asks for a card at sign-up, which is why it is second.

Placeholders to edit are marked **EDIT**. Everything else is copy-paste in order.

1. **Create the VM** (portal): Image *Ubuntu Server 24.04 LTS - x64 Gen2*, Size **Standard_B1s**
   ("Free services eligible"), Region **West Europe** (or any region that still offers B1s), Authentication
   *SSH public key* (let it generate a new key pair and download it), Inbound ports **22, 80, 443**.
   After it deploys, note the **public IP** and the **DNS name label** on the Overview page.

2. **Open the web ports** if you did not tick them at creation: VM > Networking > Add inbound port rule,
   destination port ranges `80,443`, protocol TCP, source Any, action Allow. SSH (22) is already there.
   Ubuntu's own firewall is off on Azure images; if you ever enable it: `sudo ufw allow 'Nginx Full'`.

3. **DNS**: either a domain whose A record points at the public IP, or the VM's own DNS name
   `<label>.<region>.cloudapp.azure.com` (Azure sets it for you). Both can get a Let's Encrypt
   certificate; a domain is nicer for customers.

4. **SSH in** from your machine (replace the key path and the IP):

```
ssh -i <path-to-the-key-you-downloaded>.pem azureuser@<PUBLIC_IP>        # EDIT
```

5. **Packages**:

```
sudo apt update
sudo apt install -y python3-venv python3-pip git nginx sqlite3
```

6. **Service user and the two directories** (code and data are separate on purpose):

```
sudo adduser --system --group --home /srv/malaeb --shell /usr/sbin/nologin malaeb
sudo install -d -o malaeb -g malaeb -m 755 /srv/malaeb
sudo install -d -o malaeb -g malaeb -m 700 /var/lib/malaeb
sudo install -d -o malaeb -g malaeb -m 700 /var/backups/malaeb
```

7. **Clone the private repository.** GitHub needs a token here, not your account password. Create a
   fine-grained token: GitHub > Settings > Developer settings > Personal access tokens > Fine-grained
   tokens > Generate new token > Repository access: only `malaeb` > Permissions: **Contents = Read-only**
   (Read and write only if you want to push from the server, which you do not need). Copy it once - it is
   shown one time only. Do **not** send it in any chat: paste it at the prompt below, on the server.

```
sudo -u malaeb git -c credential.helper= clone https://github.com/mo7amed789/malaeb.git /srv/malaeb/app
```

   When it asks: `Username` = your GitHub username, `Password` = **the token** (not the account
   password). `credential.helper=` keeps git from writing the token to disk; a later `git pull` in that
   folder asks again, paste the same token.
   Alternative without a token: add a read-only deploy key (repo > Settings > Deploy keys) and clone with
   `git@github.com:mo7amed789/malaeb.git`.

8. **Virtualenv and dependencies** (gunicorn is the only third-party package; the app is stdlib):

```
sudo -u malaeb python3 -m venv /srv/malaeb/venv
sudo -u malaeb /srv/malaeb/venv/bin/pip install --upgrade pip
sudo -u malaeb /srv/malaeb/venv/bin/pip install -r /srv/malaeb/app/requirements.txt
```

9. **The signing key**, then **the env file** (mode 600, readable only by root and systemd). Run
   `openssl rand -hex 32` first and paste the 64 hex characters into `MALAEB_SECRET_KEY`; choose a
   one-time setup code and paste it into `MALAEB_SETUP_CODE`:

```
openssl rand -hex 32        # copy the output into the file below

sudo tee /etc/malaeb.env >/dev/null <<'EOF'
MALAEB_DATA_DIR=/var/lib/malaeb
MALAEB_SECRET_KEY=<the 64 hex characters from above>
MALAEB_HTTPS=1
MALAEB_TRUST_PROXY=1
MALAEB_SETUP_CODE=<a one-time code you choose, e.g. 8 random letters>
EOF
sudo chmod 600 /etc/malaeb.env
```

   `MALAEB_SETUP_CODE` is what stops a stranger from claiming the admin account before you do. Set it
   **before** the site is reachable, and remove the line once your admin exists (step 13).
   If you end up serving plain HTTP (no certificate), set `MALAEB_HTTPS=0` - with `1` the session cookie
   carries the Secure flag and login silently fails over http.

10. **systemd unit** (one worker on purpose: one-time passwords and the rate limiter live in process
    memory, so more workers break them):

```
sudo tee /etc/systemd/system/malaeb.service >/dev/null <<'EOF'
[Unit]
Description=malaeb booking
After=network.target

[Service]
User=malaeb
Group=malaeb
WorkingDirectory=/srv/malaeb/app
EnvironmentFile=/etc/malaeb.env
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/srv/malaeb/venv/bin/gunicorn --workers 1 --threads 8 --timeout 30 --bind 127.0.0.1:8099 wsgi:application
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable --now malaeb
systemctl status malaeb --no-pager
curl -I http://127.0.0.1:8099/        # expect 200 and the app's own headers
```

11. **nginx in front** (replace the `server_name` with your domain or the cloudapp DNS name):

```
sudo tee /etc/nginx/sites-available/malaeb >/dev/null <<'EOF'
server {
    listen 80;
    server_name example.com;

    client_max_body_size 1m;

    location / {
        proxy_pass http://127.0.0.1:8099;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 35s;
    }
}
EOF
sudo ln -sf /etc/nginx/sites-available/malaeb /etc/nginx/sites-enabled/malaeb
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl reload nginx
```

    The two `X-Forwarded-*` lines are what make `MALAEB_TRUST_PROXY=1` meaningful: without them every
    visitor looks like 127.0.0.1, so per-IP limits and the audit log are useless.

12. **HTTPS** (replace the name with your domain or the cloudapp DNS name):

```
sudo apt install -y certbot python3-certbot-nginx
sudo certbot --nginx -d example.com            # EDIT
sudo certbot renew --dry-run
```

    Certbot rewrites the nginx site to listen on 443 and renews itself from a systemd timer. If Let's
    Encrypt refuses the cloudapp name, use a real domain, or keep HTTP and set `MALAEB_HTTPS=0`.

13. **First visit**: open `https://<your-host>/setup`, enter the setup code, create the platform admin,
    then remove the setup code and restart:

```
sudo sed -i '/^MALAEB_SETUP_CODE=/d' /etc/malaeb.env
sudo systemctl restart malaeb
```

14. **Nightly backup** (root crontab, `sudo crontab -e`, add this line):

```
15 3 * * * python3 -c "import sqlite3,datetime as d;s=sqlite3.connect('/var/lib/malaeb/malaeb.db');b=sqlite3.connect('/var/backups/malaeb-%s.db'%d.date.today());s.backup(b);b.close()"
```

    Download a copy off the machine now and then:
    `scp azureuser@<IP>:/var/backups/malaeb-*.db .`
    `secret.key` is not in the database; here the key is in `/etc/malaeb.env`, so keep a copy of that
    file somewhere safe too.

15. **Updates**: `sudo -u malaeb git -C /srv/malaeb/app pull && sudo systemctl restart malaeb`. The data
    directory is outside the code tree, so the bookings file is never touched.

16. **Cost**: B1s is free for 750 hours a month for the first 12 months; the OS disk, the public IP and
    outbound traffic come out of the $100 credit. Stopping (deallocating) the VM in the portal stops the
    compute billing; the site is down while it is stopped, and the disk keeps its small charge.

---

# What breaks on a fresh server

- **The first visit must be `/setup`**, and until the platform admin exists every `/admin` URL redirects
  there. Anyone who reaches it first can create the admin - set `MALAEB_SETUP_CODE` before the URL is
  public (on PythonAnywhere the app is reachable the moment you press Reload; on a VM it is reachable as
  soon as port 80 is open and nginx is up).
- **`MALAEB_DATA_DIR` must exist and be writable by the process.** SQLite does not create a missing
  directory; the app exits with a database error instead.
- **`secret.key` must survive redeploys.** It lives in the data directory, not the repo; if it is lost,
  every session is invalidated and everyone signs in again.
- **`MALAEB_HTTPS=1` and `MALAEB_TRUST_PROXY=1` are both required on any HTTPS host.** Without the first,
  cookies go out without the Secure flag; without the second, every client looks like the proxy and
  per-IP throttling and the audit log become useless. Over plain HTTP the first must be `0`.
- **One web worker.** The one-time owner passwords and the rate limiter are in process memory: with two
  workers a password created by one would 404 on the other, and limits would split. PythonAnywhere free
  gives exactly one; the VM command above pins `--workers 1 --threads 8`.
- **The private repo needs a credential.** PythonAnywhere free has no git credentials, so upload a zip or
  add a deploy key; on the VM, paste a fine-grained read-only token at the clone prompt (step 7).
- **Port 8099 is the VM default** (PythonAnywhere needs no port at all). If you change it in the systemd
  unit, change `proxy_pass` in nginx to match.
- **Python 3.8+** is the floor; both paths ship something newer.
- **The free PythonAnywhere app expires every three months** until renewed from the Web tab; the VM has
  no such expiry but does need OS updates.

## MySQL backend (hosts with a read-only code tree)

Some shared hosts mount the account read-only for the application process, so
SQLite cannot keep its file. In that case the app can keep its data in MySQL
instead, with no change to the code that uses the database:

1. Create `malaeb-db.ini` (or set `MALAEB_DB_CONFIG` to its path). Start from
   `malaeb-db.ini.example`. It holds the MySQL credentials and the session
   signing key, so it must not be committed.

   Where it is read from, first match wins:

   | # | Folder | Names tried there |
   |---|--------|-------------------|
   | 1 | `$MALAEB_DB_CONFIG` | that one file |
   | 2 | `/srv/hosting/accounts/<account>/www/db/` | `malaeb-db.ini`, `.bak`, `.sql`, `.backup` |
   | 3 | `/srv/hosting/accounts/<account>/db/` | same four |
   | 4 | `/srv/hosting/accounts/<account>/` | same four |
   | 5 | `/srv/hosting/accounts/<account>/www/` | same four |
   | 6 | next to the app | `malaeb-db.ini` |
   | 7 | `~/` | `malaeb-db.ini` |

   The content is the same INI whatever the extension: the panel refuses `.ini`
   uploads into `/db` ("Only .sql, .bak, and backup files can be uploaded to
   /db"), so `malaeb-db.bak` is the name to use there. All of them get the same
   UTF-16 / UTF-8 / latin-1 decoding.

   On a host whose deploys replace the whole site folder, keep the file outside
   it (`www/db`): a copy next to the app is deleted by every deploy. Every
   candidate is read, and the first one with a usable `[mysql]` section wins, so
   a stray dump in a durable folder cannot shadow the real config. The boot log
   names the file in use, warns about the copies it ignored, and warns when the
   file it used is inside the deployed folder.
2. The driver is vendored under `vendor/pymysql` (pure Python, no C extension),
   because these hosts never run pip. `dbcompat.py` puts it on `sys.path`.
3. The schema is created on first boot in the MySQL dialect. The SQLite partial
   unique index that prevents double-booking becomes a generated column plus a
   unique key, so the guard still lives in the database.
4. Leave the file out on such a host and the app refuses to start instead of
   quietly serving an empty SQLite file; `MALAEB_ALLOW_VOLATILE=1` (or
   `allow_volatile = 1` under `[app]`) is the deliberate opt-in for throwaway
   storage on a laptop.
5. The same file carries the runtime switches under `[app]`, because some hosts
   do not pass panel environment variables to the Python process: `https = 1`,
   `trust_proxy = 1` and `setup_code = <code>`. The environment still wins when
   it is set, so nothing changes on hosts that do pass it through.

This path is exercised in production on SmarterASP (site1), where the site tree
is read-only: MySQL holds the bookings and the signing key comes from the ini.
The SQLite path is unchanged and is what local development and the VM use.
