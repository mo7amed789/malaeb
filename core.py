"""Core helpers for the malaeb app: database, security primitives, validation, UI pieces. Python stdlib only."""
import sqlite3, html, datetime as dt, hashlib, hmac, secrets, os, time, threading, re, sys, unicodedata

BASE = os.path.dirname(os.path.abspath(__file__))
# Everything the app writes at runtime lives in one directory, so a redeploy (git pull) can never
# touch it: point MALAEB_DATA_DIR at a path outside the code tree, e.g. /var/lib/malaeb.
DATA_DIR = os.environ.get("MALAEB_DATA_DIR") or BASE
DB = os.environ.get("MALAEB_DB") or os.path.join(DATA_DIR, "malaeb.db")
KEY_FILE = os.environ.get("MALAEB_KEY_FILE") or os.path.join(DATA_DIR, "secret.key")
SESSION_HOURS = 8; MAX_FAILS = 5; LOCK_MIN = 10; BOOK_AHEAD_DAYS = 60
HTTPS = os.environ.get("MALAEB_HTTPS") == "1"
TRUST_PROXY = os.environ.get("MALAEB_TRUST_PROXY") == "1"
SETUP_CODE = os.environ.get("MALAEB_SETUP_CODE", "")
E = html.escape
_tl = threading.local()


class Bad(Exception):
    """A rejected request. `event` is written to the audit log; `msg` is shown to the user (Arabic, generic)."""
    def __init__(self, msg, code=400, event=None, detail=""):
        Exception.__init__(self, msg); self.msg = msg; self.code = code; self.event = event; self.detail = detail


# ---------------------------------------------------------------- secrets, passwords, sessions
def secret():
    env = os.environ.get("MALAEB_SECRET_KEY", "").strip()
    if env:  # hosts with a read-only filesystem (Vercel) pass the key in the environment instead of a file
        try: k = bytes.fromhex(env)
        except ValueError: k = env.encode()
        if len(k) < 32: raise SystemExit("MALAEB_SECRET_KEY must be at least 32 bytes (64 hex characters).")
        return k
    if not os.path.exists(KEY_FILE):
        old = os.umask(0o077)
        try:
            fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600); os.write(fd, secrets.token_bytes(32)); os.close(fd)
        except FileExistsError:
            pass
        finally:
            os.umask(old)
    k = open(KEY_FILE, "rb").read()
    if len(k) < 32: raise SystemExit("secret.key is damaged. Delete it only if you accept logging everyone out.")
    return k
def kdf(pw, salt): return hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
DUMMY_SALT = b"\x00" * 16
def mk_hash(pw):
    salt = os.urandom(16); return salt.hex(), kdf(pw, salt).hex()
def check_pw(user, pw):  # same amount of work when the user does not exist
    salt = bytes.fromhex(user['salt']) if user else DUMMY_SALT
    h = kdf(pw, salt); return bool(user) and hmac.compare_digest(h.hex(), user['hash'])
def temp_pw(): return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12))
def sign(uid, exp, nonce, ver): return hmac.new(secret(), ("s.%s.%s.%s.%s" % (uid, exp, nonce, ver)).encode(), hashlib.sha256).hexdigest()
def csrf_for(mc): return hmac.new(secret(), ("csrf." + mc).encode(), hashlib.sha256).hexdigest()[:40]
def cookie_attrs(): return "; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if HTTPS else "")
def session_cookie(u):
    """A fresh session id on every sign-in: the random nonce makes each login its own session (rotated), and the idle table tracks that session alone."""
    exp = int(time.time()) + SESSION_HOURS * 3600; nonce = secrets.token_hex(8)
    return "s=%s.%s.%s.%s%s; Max-Age=%d" % (u['id'], exp, nonce, sign(u['id'], exp, nonce, u['pw_ver']), cookie_attrs(), SESSION_HOURS * 3600)
def pw_problem(p, username=""):
    if len(p) < 8: return "كلمة السر لازم تكون 8 حروف على الأقل."
    if len(p) > 128: return "كلمة السر طويلة جداً."
    if len(set(p)) < 4 or (username and p.lower() == username.lower()): return "كلمة السر ضعيفة. اختار كلمة أصعب."
    return None


# ---------------------------------------------------------------- database
def _env_default(key, value):
    """Every seeded setting can be overridden from the environment (MALAEB_<KEY>) on hosts where editing the database is awkward.
    An existing installation keeps whatever it already has in its settings table; this only seeds a fresh one."""
    return os.environ.get("MALAEB_" + key.upper(), value)
DEFAULTS = {k: _env_default(k, v) for k, v in {"open_h": "8", "close_h": "26", "slot_min": "60", "hold_min": "30", "evening_from": "18", "platform_fee": "10",
            "instapay_handle": "", "instapay_note": "", "confirm_by": "platform", "refund_hours": "3",
            "idle_owner_min": "15", "idle_admin_min": "5"}.items()}
TEXT_KEYS = ('instapay_handle', 'instapay_note', 'confirm_by')
def db():
    c = sqlite3.connect(DB, timeout=10, isolation_level=None); c.row_factory = sqlite3.Row; return c
def now(): return dt.datetime.now().replace(microsecond=0)
def seed_demo(c):
    """OPT-IN demo data (MALAEB_DEMO=1). Never runs by default. Random admin password, printed once, must be changed at first login."""
    if c.execute("select 1 from users where role='platform'").fetchone(): return
    pw = secrets.token_urlsafe(12)
    sl, h = mk_hash(pw)
    c.execute("insert into users(username,role,salt,hash,must_change,created) values(?,?,?,?,?,?)", ('admin', 'platform', sl, h, 1, now().isoformat()))
    oid = c.execute("insert into owners(name) values(?)", ('ملاعب النجوم',)).lastrowid
    for nm, sz, pr, ev in (('النجوم 1', 'خماسي', 300, 400), ('النجوم 2', 'خماسي', 300, 400), ('الفرسان 1', 'سباعي', 450, 600), ('الفرسان 2', 'خماسي', 350, 450)):
        c.execute("insert into pitches(owner_id,name,size,price,evening_price,active) values(?,?,?,?,?,?)", (oid, nm, sz, pr, ev, 1))
    print("DEMO MODE: platform admin 'admin' temporary password: %s (change required at first login)" % pw, flush=True)

def init():
    old = os.umask(0o077)
    try:
        c = db(); c.execute("pragma journal_mode=wal")
        c.executescript("""create table if not exists settings(k text primary key,v text);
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
        create unique index if not exists uq_token on bookings(token) where token is not null;""")
        cols = {r[1] for r in c.execute("pragma table_info(pitches)")}
        for col in ("open_h", "close_h", "slot_min"):
            if col not in cols: c.execute("alter table pitches add column %s integer" % col)
        oldset = {r['k']: r['v'] for r in c.execute("select * from settings")}
        if "schema_v" not in oldset:
            # one-time migration of an existing install: every existing pitch keeps the hours it has today (stored explicitly);
            # the platform hours then become the defaults offered for NEW pitches.
            if "open_h" in oldset and "close_h" in oldset:
                c.execute("update pitches set open_h=?,close_h=?,slot_min=? where open_h is null or close_h is null or slot_min is null", (int(oldset["open_h"]), int(oldset["close_h"]), int(oldset.get("slot_min", 60))))
                c.execute("update settings set v='8' where k='open_h'"); c.execute("update settings set v='26' where k='close_h'")
            c.execute("insert or ignore into settings values('schema_v','2')")
        for k, v in DEFAULTS.items(): c.execute("insert or ignore into settings values(?,?)", (k, v))
        if os.environ.get("MALAEB_DEMO") == "1": seed_demo(c)
        c.close()
    finally:
        os.umask(old)
    for f in (DB, DB + "-wal", DB + "-shm"):
        try: os.chmod(f, 0o600)
        except OSError: pass
    secret()
def S(c):
    return {r['k']: (r['v'] if r['k'] in TEXT_KEYS else int(r['v'])) for r in c.execute("select * from settings")}
def sweep(c):  # abandoned holds are released
    c.execute("update bookings set status='expired' where status='held' and held_until<?", (str(now()),))
    c.execute("delete from activity where last<?", (int(time.time()) - SESSION_HOURS * 3600,))
def audit(c, ip, event, detail="", user=""):
    try:
        detail = "".join(ch for ch in str(detail) if ch.isprintable())[:200]
        c.execute("insert into audit(ts,ip,event,detail,username) values(?,?,?,?,?)", (str(now()), ip, event, detail, user))
        c.execute("delete from audit where id<(select max(id)-5000 from audit)")
        sys.stderr.write("[audit] %s %s %s %s\n" % (now(), ip, event, detail)); sys.stderr.flush()
    except Exception: pass


# ---------------------------------------------------------------- rate limiting (in memory, per process)
_rl = {}; _rl_lock = threading.Lock()
def rate_ok(key, limit, window):
    t = time.time()
    with _rl_lock:
        q = [x for x in _rl.get(key, []) if t - x < window]
        if len(q) >= limit: _rl[key] = q; return False
        q.append(t); _rl[key] = q
        if len(_rl) > 20000: _rl.clear()
        return True


# ---------------------------------------------------------------- validation (server side, never trusts the browser)
AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
def clean(s, maxlen, minlen=0):
    s = unicodedata.normalize("NFKC", s or "")
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn") or ch in "\u200c")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > maxlen or len(s) < minlen: return None
    return s
def valid_name(raw):
    n = clean(raw, 50, 2)
    if n is None: return None
    cat = [unicodedata.category(ch)[0] for ch in n]
    if any(not (k in "LM" or ch in " .'-") for k, ch in zip(cat, n)) or cat.count("L") < 2: return None
    return n
def norm_phone(raw):
    s = (raw or "").translate(AR_DIGITS); s = re.sub(r"[\s\-().]", "", s)
    if s.startswith("+"): s = s[1:]
    if s.startswith("0020"): s = "0" + s[4:]
    elif s.startswith("20") and len(s) == 12: s = "0" + s[2:]
    if not re.fullmatch(r"01[0125]\d{8}", s): return None
    tail = s[3:]
    if len(set(tail)) < 3 or tail in "01234567890123456789" or tail in "98765432109876543210": return None  # obvious junk
    return s
def valid_ref(raw):  # digits only, 6-20; Arabic-Indic/Persian digits folded to ASCII, spaces stripped
    r = re.sub(r"\s+", "", (raw or "").translate(AR_DIGITS))
    return r if re.fullmatch(r"[0-9]{6,20}", r) else None
def norm_bad(t):  # fold lookalikes before the bad-word match: diacritics/tatweel stripped, alef/yeh/teh-marbuta unified, repeated letters collapsed
    t = re.sub(r"[\u064b-\u0652\u0670\u0656\u0657\u0640]", "", t or "")
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ٱ", "ا").replace("ى", "ي").replace("ئ", "ي").replace("ؤ", "و").replace("ة", "ه")
    t = re.sub(r"(.)\1+", r"\1", t)
    return t.lower()
_BAD_SRC = ("خرا", "خول", "شرموط", "شرموطه", "منيوك", "عرص", "معرص", "ابن كلب", "يابن الكلب", "كلب", "حيوان", "بهيم",
            "تيس", "غبي", "احمق", "متخلف", "عاهره", "زاني", "لعين",
            "fuck", "fucking", "shit", "bitch", "asshole", "bastard", "dick", "pussy", "whore", "slut", "motherfucker")
BAD_PAT = re.compile("|".join("(?<![0-9a-zء-ي])%s(?![0-9a-zء-ي])" % re.escape(norm_bad(w)) for w in _BAD_SRC))
def bad_note(t):  # whole-word match only; nothing inside innocent words
    return bool(t) and BAD_PAT.search(norm_bad(t)) is not None
def safe_text(raw, maxlen, minlen=0):
    t = clean(raw, maxlen, minlen)
    return t if t is not None and not re.search(r"[<>{}\\`]", t) else None
def to_int(v, lo, hi, what="القيمة"):
    v = (v or "").translate(AR_DIGITS).strip()
    if not re.fullmatch(r"\d{1,9}", v): raise Bad(what + " لازم تكون رقم صحيح.", 400, "invalid_input", what)
    n = int(v)
    if not lo <= n <= hi: raise Bad("%s لازم تكون بين %d و %d." % (what, lo, hi), 400, "invalid_input", what)
    return n
def to_day(v):
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v or ""): raise ValueError
        return dt.date.fromisoformat(v)
    except ValueError: raise Bad("التاريخ غير صحيح.", 400, "invalid_input", "day")


# ---------------------------------------------------------------- money / time
def eg(c):  # piasters -> text
    c = c or 0; return "{:,}".format(c // 100) if c % 100 == 0 else "{:,}.{:02d}".format(c // 100, c % 100)
def neg(c): return '<span class="ltr">-%s</span>' % eg(c)
def dl(day): return '<span class="ltr">%s</span>' % day
def real_day(day, m): return dt.date.fromisoformat(str(day)) + dt.timedelta(days=m // 1440)
def when(day, m):
    r = real_day(day, m); return '%s %s%s' % (dl(r), hm(m), (' <small>(ليلة %s)</small>' % dname(dt.date.fromisoformat(str(day)))) if m >= 1440 else '')
def hmx(m):
    if m == 1440: return hm(m) + " (منتصف الليل)"
    return hm(m) + (" (اليوم التالي)" if m > 1440 else "")
def day_text(day, m):
    r = real_day(day, m); t = '%s · %s' % (dl(r), dname(r))
    return t + (' <small>(ضمن حجوزات ليلة %s)</small>' % dname(dt.date.fromisoformat(str(day)))) if m >= 1440 else t
def end_text(a, b): return hm(b) if a >= 1440 else hmx(b)
def span_html(day, a, b): return '%s · من %s إلى %s' % (day_text(day, a), hm(a), end_text(a, b))
def pitch_hours(p, s):
    o = p['open_h'] if p['open_h'] is not None else s['open_h']; cl = p['close_h'] if p['close_h'] is not None else s['close_h']
    return int(o), int(cl)
def pitch_slot(p, s): return int(p['slot_min']) if p['slot_min'] else int(s['slot_min'])
def biz_lo(c, s):
    extra = 0
    for p in c.execute("select open_h,close_h,slot_min from pitches where active=1"): extra = max(extra, pitch_hours(p, s)[1] - 24)
    return (now() - dt.timedelta(hours=extra)).date()
def check_hours(o, cl, sm):
    if not (0 <= o <= 23 and 1 <= cl <= 27 and cl > o): raise Bad("ساعة الإغلاق لازم تكون بعد الفتح (لحد 3 الفجر اليوم التالي).", 400, "invalid_input", "hours")
    if cl * 60 - o * 60 < sm: raise Bad("مدة العمل لازم تكفي لموعد واحد على الأقل.", 400, "invalid_input", "hours")
    if cl > 24 and o < cl - 24: raise Bad("لو الإغلاق بعد منتصف الليل، الفتح لازم يكون بعد ساعة الإغلاق بتاعة الليلة اللي فاتت (مواعيد اليومين ماينفعش تتداخل).", 400, "invalid_input", "hours overlap")
def ref(r): return '<span class="ltr">%s</span>' % E(r)
def h12(h, m=0, s=None):
    suffix = "ص" if h < 12 else "م"
    hh = h % 12 or 12
    return ("%d:%02d:%02d %s" % (hh, m, s, suffix)) if s is not None else ("%d:%02d %s" % (hh, m, suffix))
def hm(total): return h12((total // 60) % 24, total % 60)
def dtime(value, secs=False):
    try:
        dv = value if isinstance(value, dt.datetime) else dt.datetime.fromisoformat(str(value)[:19])
    except (TypeError, ValueError):
        return E(str(value))
    return '%s %s' % (dl(dv.strftime('%Y-%m-%d')), h12(dv.hour, dv.minute, dv.second) if secs else h12(dv.hour, dv.minute))
def hour_label(h):
    if h == 0: return "12:00 ص (منتصف الليل)"
    if h == 12: return "12:00 م (الظهر)"
    if h == 24: return "12:00 ص (منتصف الليل · نهاية اليوم)"
    if h > 24: return "%s (اليوم التالي)" % h12(h - 24, 0)
    return h12(h, 0)
def hour_opts(value, lo=0, hi=23, none_label=None):
    v0 = int(value)
    o = ''.join('<option value="%d"%s>%s</option>' % (v, ' selected' if v == v0 else '', hour_label(v)) for v in range(lo, hi + 1))
    return o + (('<option value="24"%s>%s</option>' % (' selected' if v0 == 24 else '', none_label)) if none_label else "")
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
def dname(d): return DAYS[d.weekday()]
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
def dlabel(d): return "%s %d %s" % (dname(d), d.day, MONTHS[d.month - 1])
def week_start(d): return d - dt.timedelta(days=(d.weekday() - 5) % 7)  # Saturday
def price(p, s, start):
    v = p['evening_price'] if p['evening_price'] and s['evening_from'] < 24 and start >= s['evening_from'] * 60 else p['price']
    return str(v)
def fee_pounds(p, s):  # platform fee added on top of the pitch price, in pounds
    return int(p['fee_override']) if p['fee_override'] is not None else int(s['platform_fee'])
def total_pounds(p, s, start):  # what the customer actually pays for a slot: base + fee
    return int(price(p, s, start)) + fee_pounds(p, s)
def busy(c, pid, day, a, b):
    return c.execute("select 1 from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') and start_min<? and end_min>?", (pid, day, b, a)).fetchone() is not None
def slot_start(b): return dt.datetime.combine(dt.date.fromisoformat(b['day']), dt.time()) + dt.timedelta(minutes=b['start_min'])
def refund_state(b, s):
    st = slot_start(b); cutoff = st - dt.timedelta(hours=s['refund_hours']); return st, cutoff, (now() <= cutoff)
def slot_ok(p, s, a):  # is `a` (minutes after 00:00 of the grid day, may exceed 1440) a real slot start of this pitch?
    oh, ch = pitch_hours(p, s); o = oh * 60; sm = pitch_slot(p, s)
    return o <= a and a + sm <= ch * 60 and (a - o) % sm == 0


# ---------------------------------------------------------------- UI pieces
ICONS = {
 "dashboard": '<rect x="3" y="3" width="7" height="9" rx="1"/><rect x="14" y="3" width="7" height="5" rx="1"/><rect x="14" y="12" width="7" height="9" rx="1"/><rect x="3" y="16" width="7" height="5" rx="1"/>',
 "calendar": '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
 "inbox": '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11L2 12v6a2 2 0 002 2h16a2 2 0 002-2v-6l-3.45-6.89A2 2 0 0016.76 4H7.24a2 2 0 00-1.79 1.11z"/>',
 "refund": '<path d="M1 4v6h6"/><path d="M3.51 15a9 9 0 102.13-9.36L1 10"/>',
 "wallet": '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>',
 "sliders": '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
 "users": '<path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75"/>',
 "shield": '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
 "plus": '<path d="M12 5v14M5 12h14"/>',
 "bolt": '<path d="M13 2L3 14h7l-1 8 10-12h-7l1-8z"/>',
 # landing feature-strip icons: official Lucide v0.544.0 assets (ISC license, lucide.dev), weight 2, viewBox 24 - do not redraw
 "zap": '<path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/>',
 "badgecheck": '<path d="M3.85 8.62a4 4 0 0 1 4.78-4.77 4 4 0 0 1 6.74 0 4 4 0 0 1 4.78 4.78 4 4 0 0 1 0 6.74 4 4 0 0 1-4.77 4.78 4 4 0 0 1-6.75 0 4 4 0 0 1-4.78-4.77 4 4 0 0 1 0-6.76Z"/><path d="m9 12 2 2 4-4"/>',
 "refund2": '<path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 5.5 5.5a5.5 5.5 0 0 1-5.5 5.5H11"/>',
 "search": '<circle cx="11" cy="11" r="7"/><path d="M20.5 20.5L16.7 16.7"/>',
 "check": '<path d="M20 6L9 17l-5-5"/>',
 "alert": '<path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0zM12 9v4M12 17h.01"/>',
 "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
 "pitch": '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M12 5v14"/><circle cx="12" cy="12" r="3"/>',
 "menu": '<path d="M3 6h18M3 12h18M3 18h18"/>',
 "close": '<path d="M18 6L6 18M6 6l12 12"/>',
 "info": '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
 "trend": '<path d="M22 7l-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/>',
 "chev_right": '<path d="M9 18l6-6-6-6"/>',
 "chev_left": '<path d="M15 18l-6-6 6-6"/>',
 "logout": '<path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4"/><path d="M16 17l5-5-5-5M21 12H9"/>',
 "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>',
 "moon": '<path d="M21 12.79A9 9 0 1111.21 3 7 7 0 0021 12.79z"/>',
}
def ic(n): return '<svg class="i" viewBox="0 0 24 24" aria-hidden="true">%s</svg>' % ICONS[n]
LOGO = ('<svg viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="10" fill="#0a0a0b"/><circle cx="20" cy="20" r="10.4" fill="none" stroke="#a3e635" stroke-width="2.4"/><polygon points="20,15 24.755,18.455 22.939,24.045 17.061,24.045 15.245,18.455" fill="#a3e635"/><path d="M20 15V9.9M24.755 18.455l4.345-1.555M22.939 24.045l2.461 4.855M17.061 24.045l-2.461 4.855M15.245 18.455l-4.345-1.555" stroke="#a3e635" stroke-width="1.6" stroke-linecap="round"/></svg>')
LAB = {'confirmed': ('مؤكد', 'ok'), 'held': ('قيد الدفع', 'warn'), 'awaiting': ('بانتظار التأكيد', 'info'), 'rejected': ('مرفوض', 'bad'),
       'cancelled': ('ملغي', 'neutral'), 'expired': ('انتهت المهلة', 'neutral'), 'failed': ('فشل', 'bad')}
def badge(st, text=None):
    l, t = LAB.get(st, (st, 'neutral')); return '<span class="badge b-%s">%s</span>' % (t, E(text or l))
def CS(): return '<input type="hidden" name="_csrf" value="%s">' % E(getattr(_tl, 'csrf', ''))
ALERT_ICON = {"ok": "check", "bad": "alert", "warn": "alert", "info": "info"}
def alert(msg, kind="warn"):
    role = "alert" if kind in ("bad", "warn") else "status"
    return '<div class="alert a-%s" role="%s"><span class="al-ic">%s</span><div class="al-tx">%s</div></div>' % (
        kind, role, ic(ALERT_ICON.get(kind, "info")), msg)
def empty(icon, title, text="", action=""):
    return '<div class="empty"><div class="ic">%s</div><h3>%s</h3><p>%s</p>%s</div>' % (ic(icon), title, text, action)
def tbl(heads, rows, empty_html=""):
    if not rows: return empty_html
    return '<div class="table-wrap"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % ("".join("<th>%s</th>" % h for h in heads), "".join(rows))
def stat(label, value, sub="", tone="", icon=""):
    chip = '<span class="st-ic">%s</span>' % ic(icon) if icon else ""
    return '<div class="stat %s"><div class="st-top"><div class="l">%s</div>%s</div><div class="v">%s</div><div class="s">%s</div></div>' % (
        tone, label, chip, value, sub)
def money(c): return '%s <small>ج</small>' % eg(c)
def fld(label, inp, hint="", err=""):
    """One labelled field. `err` is the Arabic message for this field, shown under it (never as a banner at the top)."""
    fld.seq += 1
    fid = "f%d" % fld.seq
    m = re.search(r"<(input|select|textarea)\b([^>]*)>", inp)
    if m and "id=" not in m.group(2):
        attrs = m.group(2).rstrip().rstrip("/")
        desc = ([fid + "-h"] if hint else []) + ([fid + "-e"] if err else [])
        if err: attrs += ' aria-invalid="true"'
        if desc: attrs += ' aria-describedby="%s"' % " ".join(desc)
        inp = inp[:m.start()] + '<%s%s id="%s">' % (m.group(1), attrs, fid) + inp[m.end():]
        lab = '<label for="%s">%s</label>' % (fid, label)
    else:
        lab = '<label>%s</label>' % label
    e = '<div class="err" id="%s-e">%s<span>%s</span></div>' % (fid, ic("alert"), err) if err else ""
    h = '<div class="h" id="%s-h">%s</div>' % (fid, hint) if hint else ""
    return '<div class="fld%s">%s%s%s%s</div>' % (" bad" if err else "", lab, inp, e, h)
fld.seq = 0
def form(action, inner, confirm="", cls=""):
    return '<form method="post" action="%s"%s%s>%s%s</form>' % (action, (' data-confirm="%s"' % E(confirm)) if confirm else "", (' class="%s"' % cls) if cls else "", CS(), inner)

FAVICON = ("data:image/svg+xml,%3Csvg%20xmlns='http://www.w3.org/2000/svg'%20viewBox='0%200%2040%2040'%3E%3Crect%20width=%2240%22%20height=%2240%22%20rx=%2210%22%20fill=%22%230a0a0b%22/%3E%3Ccircle%20cx=%2220%22%20cy=%2220%22%20r=%2210.4%22%20fill=%22none%22%20stroke=%22%23a3e635%22%20stroke-width=%222.4%22/%3E%3Cpolygon%20points=%2220,15%2024.755,18.455%2022.939,24.045%2017.061,24.045%2015.245,18.455%22%20fill=%22%23a3e635%22/%3E%3Cpath%20d=%22M20%2015V9.9M24.755%2018.455l4.345-1.555M22.939%2024.045l2.461%204.855M17.061%2024.045l-2.461%204.855M15.245%2018.455l-4.345-1.555%22%20stroke=%22%23a3e635%22%20stroke-width=%221.6%22%20stroke-linecap=%22round%22/%3E%3C/svg%3E")
HEAD = ('<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<meta name="robots" content="noindex"><meta name="color-scheme" content="light dark">'
        '<meta name="theme-color" content="#0a0a0b"><title>%s</title>'
        '<link rel="icon" type="image/svg+xml" href="' + FAVICON.replace("%", "%%") + '">'
        '<link rel="preload" as="font" type="font/woff" href="/static/NotoSansArabic-Regular.woff" crossorigin>'
        '<link rel="preload" as="font" type="font/woff" href="/static/NotoSansArabic-Bold.woff" crossorigin>'
        '<script src="/static/theme.js"></script><link rel="stylesheet" href="/static/app.css"><script src="/static/app.js" defer></script></head>')

NAV_PLATFORM = [("العمليات", [("/admin", "dashboard", "لوحة التحكم"), ("/admin/bookings", "calendar", "حجوزات اليوم"),
                              ("/admin/queue", "inbox", "طابور التأكيد"), ("/platform/refunds", "refund", "الاسترداد")]),
                ("الإدارة", [("/platform", "wallet", "التسوية"), ("/admin/settings", "sliders", "الملاعب والإعدادات"),
                            ("/platform/owners", "users", "المالكون"), ("/platform/audit", "shield", "سجل الأمان")])]
NAV_OWNER = [("ملعبي", [("/admin", "dashboard", "لوحة التحكم"), ("/admin/bookings", "calendar", "حجوزات اليوم"),
                        ("/admin/queue", "inbox", "بانتظار التأكيد"), ("/admin/settings", "sliders", "ملاعبي وأسعارها")])]

def _nav(role, active, cnt):
    groups = NAV_PLATFORM if role == 'platform' else NAV_OWNER
    out = ""
    for group, items in groups:
        out += '<div class="nav-sec">%s</div>' % group
        for href, icon, lab in items:
            n = cnt.get(href, 0)
            out += '<a href="%s"%s>%s<span>%s</span>%s</a>' % (
                href, ' class="on" aria-current="page"' if href == active else "", ic(icon), lab, ('<span class="cnt">%d</span>' % n) if n else "")
    return out

THEME_TOGGLE = ('<button type="button" class="icon-btn theme-toggle" data-theme-toggle aria-label="تبديل الوضع الليلي" title="الوضع الليلي / النهاري">'
                '<span class="ti ti-sun">%s</span><span class="ti ti-moon">%s</span></button>') % (ic("sun"), ic("moon"))

def logout_form():
    """Sign-out form in the admin shell footer. data-idle-* feeds the client idle timer in app.js; the server enforces the same limit on requests."""
    idle = int(getattr(_tl, 'idle_sec', 0) or 0)
    f = form("/logout", '<button class="btn btn-quiet btn-sm" title="تسجيل الخروج" aria-label="تسجيل الخروج">%s<span>خروج</span></button>' % ic("logout"))
    if idle:
        warn = max(5, min(60, idle - 10))
        f = f.replace('<form method="post" action="/logout"', '<form method="post" action="/logout" data-idle-limit="%d" data-idle-warn="%d"' % (idle, warn), 1)
    return f

def shell(title, body, active="", actions="", sub=""):
    who = getattr(_tl, 'who', ''); role = getattr(_tl, 'role', ''); cnt = getattr(_tl, 'counts', {})
    eyebrow = "لوحة المنصة" if role == 'platform' else "بوابة المالك"
    rolelab = "أدمن المنصة" if role == 'platform' else "مالك ملعب"
    foot = ('<a class="userchip" href="/account/password" title="الحساب وكلمة السر"><span class="avatar" aria-hidden="true">%s</span>'
            '<span class="t"><span class="uname">%s</span><span class="urole">%s</span></span></a>%s') % (
        E(who[:1]), E(who), rolelab,
        logout_form())
    page = HEAD % (E(title) + " · يلا حجز")
    page += ('<body class="app"><a class="skip" href="#main">تخطّى إلى المحتوى</a>'
             '<div class="scrim" data-nav-close></div>'
             '<aside class="side" id="sidebar" aria-label="التنقل الرئيسي">'
             '<div class="side-head"><div class="brand">%s<span>يلا حجز<small>لوحة الإدارة</small></span></div>'
             '<button type="button" class="icon-btn side-x" data-nav-close aria-label="إغلاق القائمة">%s</button></div>'
             '<nav class="nav">%s</nav><div class="side-foot">%s</div></aside>'
             '<main class="content" id="main"><header class="topbar">'
             '<button type="button" class="icon-btn menu-btn" data-nav-open aria-controls="sidebar" aria-expanded="false" aria-label="فتح القائمة">%s</button>'
             '<div class="tb-t"><div class="eyebrow">%s</div><h1>%s</h1>%s</div>'
             '<div class="tb-a">%s%s</div></header><div class="page">%s</div></main></body></html>') % (
        LOGO, ic("close"), _nav(role, active, cnt), foot, ic("menu"), eyebrow, E(title),
        ('<p class="sub">%s</p>' % sub) if sub else "", THEME_TOGGLE, actions, body)
    return page.encode()

def public(body, title="احجز ملعبك", width="", cls="", nav=""):
    # no admin door on the public chrome: the header carries no login link at all;
    # owners use the discreet footer link (or the /login address they were given)
    page = HEAD % (E(title) + " · يلا حجز")
    page += ('<body class="pub%s"><a class="skip" href="#main">تخطّى إلى المحتوى</a><header class="pubbar"><div class="pub-in">'
             '<a class="brand" href="/">%s<span>يلا حجز<small>احجز .. العب .. استمتع</small></span></a>'
             '<div class="pub-nav">%s%s</div></div></header>'
             '<main class="wrap %s" id="main">%s</main>'
             '<footer class="foot"><div class="foot-in"><span>يلا حجز · نظام حجز الملاعب</span>'
             '<span class="dsep">الدفع عبر InstaPay</span><a class="f-own" href="/login">دخول أصحاب الملاعب</a>'
             '<span class="ltr">%d</span></div></footer></body></html>') % (
        (" " + cls) if cls else "", LOGO, nav, THEME_TOGGLE, width, body, dt.date.today().year)
    return page.encode()

DAYS_SHORT = ["اثنين", "ثلاثاء", "أربعاء", "خميس", "جمعة", "سبت", "أحد"]
def daynav(day, base, lo=None, hi=None, extra=""):
    d = dt.date.fromisoformat(day); t = dt.date.today()
    def ok(x): return (lo is None or x >= lo) and (hi is None or x <= hi)
    def lnk(x, label, rel=""):
        return '<a class="btn btn-ghost btn-sm" href="%s?day=%s%s"%s>%s</a>' % (base, x, extra, (' rel="%s"' % rel) if rel else "", label)
    p = d - dt.timedelta(1); n = d + dt.timedelta(1)
    prev = lnk(p, ic("chev_right") + " السابق", "prev") if ok(p) else '<span class="dn-ghost"></span>'
    nxt = lnk(n, "التالي " + ic("chev_left"), "next") if ok(n) else ''
    today = '' if d == t else '<a class="btn btn-quiet btn-sm" href="%s?day=%s%s">اليوم</a>' % (base, t, extra)
    start = week_start(d); wk = ""
    for i in range(7):
        x = start + dt.timedelta(i)
        body = '<span class="wd-n">%s</span><span class="wd-d">%d</span>' % (DAYS_SHORT[x.weekday()], x.day)
        if not ok(x):
            wk += '<span class="wd off" aria-hidden="true">%s</span>' % body
        else:
            cls = "wd on" if x == d else "wd"
            if x == t: cls += " today"
            wk += '<a class="%s" href="%s?day=%s%s"%s aria-label="%s %s">%s</a>' % (
                cls, base, x, extra, ' aria-current="date"' if x == d else "", dname(x), x, body)
    return ('<div class="daynav"><div class="dn-head">%s<div class="d"><b>%s</b><small class="ltr">%s</small></div>'
            '<div class="dn-right">%s%s</div></div><div class="week">%s</div></div>') % (
        prev, dname(d), d, nxt, today, wk)


def slots_html(c, day, s, own=None, public_view=False, pick=None, show_head=True):
    q = "select p.*,o.name oname from pitches p join owners o on o.id=p.owner_id where p.active=1 and p.price>0"
    pr = []
    if own: q += " and p.owner_id=?"; pr.append(own)
    ps = c.execute(q + " order by p.id", pr).fetchall()
    if not ps: return None
    out = ('<div class="legend"><span class="badge b-ok">متاح</span><span class="badge b-bad">محجوز</span>'
           '<span class="badge b-warn">قيد الدفع</span><span class="badge b-info">بانتظار التأكيد</span><span class="badge b-neutral">مقفول</span></div>')
    nowdt = now()
    for p in ps:
        inner = ""; free = 0; sep_done = False
        o_h, c_h = pitch_hours(p, s); m = o_h * 60; sm = pitch_slot(p, s)
        while m + sm <= c_h * 60:
            before = len(inner)
            r = c.execute("select status from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') and start_min<? and end_min>?", (p['id'], day, m + sm, m)).fetchone()
            lab = hm(m)
            start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time()) + dt.timedelta(minutes=m)
            if r and r['status'] == 'confirmed':
                inner += '<span class="slot booked"><span class="slot-t">%s</span><span class="slot-px">محجوز</span></span>' % lab
            elif r and r['status'] == 'awaiting':
                inner += '<span class="slot awaiting"><span class="slot-t">%s</span><span class="slot-px">بانتظار التأكيد</span></span>' % lab
            elif r:
                inner += '<span class="slot held"><span class="slot-t">%s</span><span class="slot-px">قيد الدفع</span></span>' % lab
            elif start <= nowdt:
                if not public_view:
                    inner += '<span class="slot past"><span class="slot-t">%s</span><span class="slot-px">انتهى</span></span>' % lab
            elif c.execute("select 1 from blocks where pitch_id=? and day=? and start_min=?", (p['id'], day, m)).fetchone():
                if public_view:
                    inner += '<span class="slot closed"><span class="slot-t">%s</span><span class="slot-px">مقفول</span></span>' % lab
                elif start > nowdt:
                    inner += ('<span class="slot closed"><span class="slot-t">%s</span><span class="slot-px">مقفول</span>'
                              + form("/admin/block", '<input type="hidden" name="pitch" value="%d"><input type="hidden" name="day" value="%s"><input type="hidden" name="start" value="%d"><input type="hidden" name="op" value="open"><button class="blk-btn" title="فتح الميعاد">فتح الميعاد</button>' % (p['id'], day, m))
                              + '</span>') % lab
                else:
                    inner += '<span class="slot closed"><span class="slot-t">%s</span><span class="slot-px">مقفول</span></span>' % lab
            elif public_view:
                free += 1
                cls = "slot free" + (" pick" if pick is not None and m == pick else "")
                inner += ('<a class="%s" href="/book?pitch=%d&amp;day=%s&amp;start=%d" title="احجز من %s إلى %s" '
                          'aria-label="احجز %s بسعر %s جنيه"><span class="slot-t">%s</span><span class="slot-px">%s ج</span></a>') % (
                    cls, p['id'], day, m, lab, end_text(m, m + sm), lab, total_pounds(p, s, m), lab, total_pounds(p, s, m))
            elif start > nowdt:
                free += 1
                inner += ('<span class="slot free"><span class="slot-t">%s</span><span class="slot-px">%s ج</span>'
                          + form("/admin/block", '<input type="hidden" name="pitch" value="%d"><input type="hidden" name="day" value="%s"><input type="hidden" name="start" value="%d"><input type="hidden" name="op" value="close"><button class="blk-btn" title="قفل الميعاد">قفل الميعاد</button>' % (p['id'], day, m))
                          + '</span>') % (lab, total_pounds(p, s, m))
            else:
                free += 1
                inner += '<span class="slot free"><span class="slot-t">%s</span><span class="slot-px">%s ج</span></span>' % (lab, total_pounds(p, s, m))
            if m >= 1440 and not sep_done and len(inner) > before:
                rd_ = real_day(day, m)
                inner = inner[:before] + '<span class="slot-sep">بعد منتصف الليل · %s %s</span>' % (dname(rd_), dl(rd_)) + inner[before:]; sep_done = True
            m += sm
        prices = [total_pounds(p, s, o_h * 60)]
        if s['evening_from'] < 24 and s['evening_from'] < c_h: prices.append(total_pounds(p, s, s['evening_from'] * 60))
        sub = E(p['size']) + ((" · " + E(p['oname'])) if public_view else "") + (" · يبدأ من %d ج" % min(prices))
        tag = ('<span class="p-tag">%d موعد متاح</span>' % free) if free else '<span class="p-tag off">لا مواعيد متاحة</span>'
        head = ('<div class="ph"><span class="p-ic">%s</span><div class="p-meta"><h3>%s</h3>'
                '<span class="p-sub">%s</span></div>%s</div>') % (ic("pitch"), E(p['name']), sub, tag)
        if not show_head and len(ps) == 1: head = ""
        if public_view and not inner:
            inner = '<p class="muted small">كل مواعيد اليوم ده بدأت — اختار يوم تاني من الشريط فوق.</p>'
        out += '<div class="card pitch">%s<div class="slots">%s</div></div>' % (head, inner)
    return out


def cancel_card(c, b, s):
    head = '<dl class="kv"><dt>الملعب</dt><dd>%s</dd><dt>الموعد</dt><dd>%s</dd><dt>مرجع الحجز</dt><dd>%s</dd></dl>' % (E(b['pn']), span_html(b['day'], b['start_min'], b['end_min']), ref(b['pay_ref']))
    tk = E(b['token'])
    if b['status'] == 'cancelled':
        r = c.execute("select * from refunds where booking_id=?", (b['id'],)).fetchone()
        msg = (alert("الاسترداد: <b>%s جنيه</b> (%s)." % (eg(r['amount']), 'اتحوّل' if r['status'] == 'done' else 'هيتم التحويل لك على رقم الموبايل المسجّل'), "ok")) if r else alert("لا يوجد استرداد لأن الإلغاء كان داخل مهلة الاسترداد.", "warn")
        return '<div class="card"><div class="card-h"><h2>تم إلغاء الحجز</h2><span class="badge b-neutral">ملغي</span></div>%s%s</div>' % (head, msg)
    if b['status'] == 'held':
        return '<div class="card"><div class="card-h"><h2>إلغاء الحجز</h2><span class="badge b-warn">قيد الدفع</span></div>%s<p class="muted">لسه ماتدفعش. الإلغاء بيفضّي الموعد.</p>%s</div>' % (
            head, form("/cancel/confirm", '<input type="hidden" name="t" value="%s"><button class="btn btn-danger">تأكيد الإلغاء</button>' % tk))
    if b['status'] == 'awaiting':
        return '<div class="card"><div class="card-h"><h2>إلغاء الحجز</h2><span class="badge b-info">بانتظار التأكيد</span></div>%s%s</div>' % (
            head, alert("الحجز بانتظار تأكيد استلام التحويل. كلّم صاحب الخدمة لو عايز تلغي."))
    if b['status'] != 'confirmed': return '<div class="card"><div class="card-h"><h2>الحجز غير فعّال</h2><span class="badge b-neutral">غير فعّال</span></div>%s</div>' % head
    st, cut, ok = refund_state(b, s)
    if now() >= st: return '<div class="card"><div class="card-h"><h2>إلغاء الحجز</h2><span class="badge b-bad">انتهى الموعد</span></div>%s%s</div>' % (
        head, alert("الموعد بدأ أو عدّى، مش ممكن الإلغاء."))
    if ok: msg = alert("إلغاء دلوقتي = <b>استرداد كامل %s جنيه</b>. آخر ميعاد للاسترداد الكامل: <b>%s</b> (قبل الموعد بـ %s ساعات)." % (eg(b['paid_total']), dtime(cut), s['refund_hours']), "ok")
    else: msg = alert("المهلة خلصت (كانت لحد %s). لو لغيت دلوقتي <b>مش هتسترد أي مبلغ</b> (%s جنيه) والموعد هيرجع متاح لغيرك." % (dtime(cut), eg(b['paid_total'])), "warn")
    lab = 'تأكيد الإلغاء واسترداد المبلغ' if ok else 'تأكيد الإلغاء بدون استرداد'
    return '<div class="card"><div class="card-h"><h2>إلغاء الحجز</h2>%s</div>%s<p>المدفوع: <b>%s جنيه</b></p>%s%s</div>' % (
        badge(b['status']), head, eg(b['paid_total']), msg,
        form("/cancel/confirm", '<input type="hidden" name="t" value="%s"><button class="btn btn-danger">%s</button>' % (tk, lab)))
