"""Core helpers for the malaeb app: database, security primitives, validation, UI pieces. Python stdlib only."""
import sqlite3, html, datetime as dt, hashlib, hmac, secrets, os, time, threading, re, sys, unicodedata

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "malaeb.db")
KEY_FILE = os.path.join(BASE, "secret.key")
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
def sign(uid, exp, ver): return hmac.new(secret(), ("s.%s.%s.%s" % (uid, exp, ver)).encode(), hashlib.sha256).hexdigest()
def csrf_for(mc): return hmac.new(secret(), ("csrf." + mc).encode(), hashlib.sha256).hexdigest()[:40]
def cookie_attrs(): return "; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if HTTPS else "")
def session_cookie(u):
    exp = int(time.time()) + SESSION_HOURS * 3600
    return "s=%s.%s.%s%s; Max-Age=%d" % (u['id'], exp, sign(u['id'], exp, u['pw_ver']), cookie_attrs(), SESSION_HOURS * 3600)
def pw_problem(p, username=""):
    if len(p) < 8: return "كلمة السر لازم تكون 8 حروف على الأقل."
    if len(p) > 128: return "كلمة السر طويلة جداً."
    if len(set(p)) < 4 or (username and p.lower() == username.lower()): return "كلمة السر ضعيفة. اختار كلمة أصعب."
    return None


# ---------------------------------------------------------------- database
DEFAULTS = {"open_h": "14", "close_h": "24", "slot_min": "60", "hold_min": "30", "evening_from": "18", "platform_fee": "10",
            "instapay_handle": "", "instapay_note": "", "confirm_by": "platform", "refund_hours": "3"}
TEXT_KEYS = ('instapay_handle', 'instapay_note', 'confirm_by')
def db():
    c = sqlite3.connect(DB, timeout=10, isolation_level=None); c.row_factory = sqlite3.Row; return c
def now(): return dt.datetime.now().replace(microsecond=0)
def init():
    old = os.umask(0o077)
    try:
        c = db(); c.execute("pragma journal_mode=wal")
        c.executescript("""create table if not exists settings(k text primary key,v text);
        create table if not exists owners(id integer primary key,name text);
        create table if not exists users(id integer primary key,username text unique,role text,owner_id int,salt text,hash text,must_change int default 0,pw_ver int default 1,created text);
        create table if not exists customers(id integer primary key,phone text unique,name text,created text);
        create table if not exists audit(id integer primary key,ts text,ip text,event text,detail text,username text);
        create table if not exists refunds(id integer primary key,booking_id int,amount int,reason text,created text,status text default 'pending',done_at text);
        create table if not exists attempts(username text primary key,fails int default 0,locked_until text,last text);
        create table if not exists pitches(id integer primary key,owner_id int,name text,size text,price integer,evening_price integer default 0,active integer default 1,fee_override integer);
        create table if not exists settlements(id integer primary key,owner_id int,period_start text,period_end text,owed int,paid int default 0,paid_at text,created text,gross int,deductions int default 0);
        create table if not exists bookings(id integer primary key,pitch_id int,day text,start_min int,end_min int,name text,phone text,
          amount int,status text,held_until text,pay_ref text,created text,owner_id int,gateway_fee int,platform_cut int,owner_cut int,settlement_id int,paid_total int,transfer_ref text,pay_note text,confirmed_by text,confirmed_at text,submitted_at text,reject_reason text,token text,cancelled_by text,cancelled_at text,adj_settlement_id int,customer_id int);
        create unique index if not exists uq_active_slot on bookings(pitch_id,day,start_min) where status in('held','awaiting','confirmed');
        create unique index if not exists uq_token on bookings(token) where token is not null;""")
        for k, v in DEFAULTS.items(): c.execute("insert or ignore into settings values(?,?)", (k, v))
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
def valid_ref(raw):
    r = clean((raw or "").translate(AR_DIGITS), 40, 4)
    return r if r and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _/\-]{2,38}[A-Za-z0-9]", r) else None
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
def when(day, m): return '<span class="ltr">%s %s</span>' % (day, hm(m))
def ref(r): return '<span class="ltr">%s</span>' % E(r)
def hm(m): return "%02d:%02d" % ((m // 60) % 24, m % 60)
DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
def dname(d): return DAYS[d.weekday()]
def week_start(d): return d - dt.timedelta(days=(d.weekday() - 5) % 7)  # Saturday
def price(p, s, start):
    return p['evening_price'] if p['evening_price'] and start >= s['evening_from'] * 60 else p['price']
def busy(c, pid, day, a, b):
    return c.execute("select 1 from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') and start_min<? and end_min>?", (pid, day, b, a)).fetchone() is not None
def slot_start(b): return dt.datetime.combine(dt.date.fromisoformat(b['day']), dt.time()) + dt.timedelta(minutes=b['start_min'])
def refund_state(b, s):
    st = slot_start(b); cutoff = st - dt.timedelta(hours=s['refund_hours']); return st, cutoff, (now() <= cutoff)
def slot_ok(s, a):  # is `a` a real slot start on the configured grid?
    o = s['open_h'] * 60
    return o <= a and a + s['slot_min'] <= s['close_h'] * 60 and (a - o) % s['slot_min'] == 0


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
 "plus": '<path d="M12 5v14M5 12h14"/>', "check": '<path d="M20 6L9 17l-5-5"/>', "alert": '<path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0zM12 9v4M12 17h.01"/>',
 "clock": '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>', "pitch": '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M12 5v14"/><circle cx="12" cy="12" r="3"/>',
}
def ic(n): return '<svg class="i" viewBox="0 0 24 24" aria-hidden="true">%s</svg>' % ICONS[n]
LOGO = '<svg viewBox="0 0 40 40" aria-hidden="true"><rect width="40" height="40" rx="10" fill="#3157d5"/><rect x="8" y="11" width="24" height="18" rx="2" fill="none" stroke="#fff" stroke-width="2"/><path d="M20 11v18" stroke="#fff" stroke-width="2"/><circle cx="20" cy="20" r="3.5" fill="none" stroke="#fff" stroke-width="2"/></svg>'
LAB = {'confirmed': ('مؤكد', 'ok'), 'held': ('قيد الدفع', 'warn'), 'awaiting': ('بانتظار التأكيد', 'info'), 'rejected': ('مرفوض', 'bad'),
       'cancelled': ('ملغي', 'neutral'), 'expired': ('انتهت المهلة', 'neutral'), 'failed': ('فشل', 'bad')}
def badge(st, text=None):
    l, t = LAB.get(st, (st, 'neutral')); return '<span class="badge b-%s">%s</span>' % (t, E(text or l))
def CS(): return '<input type="hidden" name="_csrf" value="%s">' % E(getattr(_tl, 'csrf', ''))
def alert(msg, kind="warn"): return '<div class="alert a-%s">%s</div>' % (kind, msg)
def empty(icon, title, text="", action=""):
    return '<div class="empty"><div class="ic">%s</div><h3>%s</h3><p>%s</p>%s</div>' % (ic(icon), title, text, action)
def tbl(heads, rows, empty_html=""):
    if not rows: return empty_html
    return '<div class="table-wrap"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>' % ("".join("<th>%s</th>" % h for h in heads), "".join(rows))
def stat(label, value, sub="", tone=""):
    return '<div class="stat %s"><div class="l">%s</div><div class="v">%s</div><div class="s">%s</div></div>' % (tone, label, value, sub)
def money(c): return '%s <small>ج</small>' % eg(c)
def fld(label, inp, hint=""): return '<div class="fld"><label>%s</label>%s%s</div>' % (label, inp, ('<div class="h">%s</div>' % hint) if hint else "")
def form(action, inner, confirm="", cls=""):
    return '<form method="post" action="%s"%s%s>%s%s</form>' % (action, (' data-confirm="%s"' % E(confirm)) if confirm else "", (' class="%s"' % cls) if cls else "", CS(), inner)

HEAD = '<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>%s</title><link rel="stylesheet" href="/static/app.css"><script src="/static/app.js" defer></script></head>'
NAV_PLATFORM = [("/admin", "dashboard", "لوحة التحكم"), ("/admin/bookings", "calendar", "حجوزات اليوم"), ("/admin/queue", "inbox", "طابور التأكيد"), ("/platform/refunds", "refund", "الاسترداد"),
                ("/platform", "wallet", "التسوية"), ("/admin/settings", "sliders", "الملاعب والإعدادات"), ("/platform/owners", "users", "المالكون"), ("/platform/audit", "shield", "سجل الأمان")]
NAV_OWNER = [("/admin", "dashboard", "لوحة التحكم"), ("/admin/bookings", "calendar", "حجوزات اليوم"), ("/admin/queue", "inbox", "بانتظار التأكيد"), ("/admin/settings", "sliders", "ملاعبي وأسعارها")]
def shell(title, body, active="", actions="", sub=""):
    who = getattr(_tl, 'who', ''); role = getattr(_tl, 'role', ''); cnt = getattr(_tl, 'counts', {})
    nav = ""
    for href, icon, lab in (NAV_PLATFORM if role == 'platform' else NAV_OWNER):
        n = cnt.get(href, 0)
        nav += '<a href="%s"%s>%s<span>%s</span>%s</a>' % (href, ' class="on"' if href == active else "", ic(icon), lab, ('<span class="cnt">%d</span>' % n) if n else "")
    foot = '<a class="userchip" href="/account/password" title="تغيير كلمة السر"><span class="avatar">%s</span><span class="t"><span class="uname">%s</span><span class="urole">%s</span></span></a>%s' % (
        E(who[:1]), E(who), "أدمن المنصة" if role == 'platform' else "مالك ملعب", form("/logout", '<button class="btn btn-ghost btn-sm">خروج</button>'))
    return (HEAD % (E(title) + " · ملاعب") + '<body class="app"><aside class="side"><div class="brand">%s<span>ملاعب<small>لوحة الإدارة</small></span></div><nav>%s</nav><div class="side-foot">%s</div></aside>'
            '<main class="content"><div class="topbar"><div><h1>%s</h1>%s</div><div class="row">%s</div></div>%s</main></body></html>' % (
        LOGO, nav, foot, E(title), ('<div class="sub">%s</div>' % sub) if sub else "", actions, body)).encode()
def public(body, title="احجز ملعبك", width=""):
    who = getattr(_tl, 'who', '')
    link = '<a class="btn btn-ghost btn-sm" href="/admin">لوحة الإدارة</a>' if who else '<a class="btn btn-ghost btn-sm" href="/login">دخول الإدارة</a>'
    return (HEAD % (E(title) + " · ملاعب") + '<body class="pub"><header class="pubbar"><div class="brand">%s<span>ملاعب<small>حجز الملاعب أونلاين</small></span></div>%s</header><main class="wrap %s">%s</main><div class="foot">ملاعب · نظام حجز الملاعب</div></body></html>' % (LOGO, link, width, body)).encode()
def daynav(day, base, lo=None, hi=None, extra=""):
    d = dt.date.fromisoformat(day); p = d - dt.timedelta(1); n = d + dt.timedelta(1); t = dt.date.today()
    prev = '<a class="btn btn-ghost btn-sm" href="%s?day=%s%s">→ السابق</a>' % (base, p, extra) if (lo is None or p >= lo) else '<span></span>'
    nxt = '<a class="btn btn-ghost btn-sm" href="%s?day=%s%s">التالي ←</a>' % (base, n, extra) if (hi is None or n <= hi) else '<span></span>'
    today = '' if d == t else '<a class="btn btn-ghost btn-sm" href="%s?day=%s%s">اليوم</a>' % (base, t, extra)
    return '<div class="daynav">%s<div class="d">%s<small>%s</small></div>%s%s</div>' % (prev, d, dname(d), nxt, today)
def slots_html(c, day, s, own=None, public_view=False):
    q = "select p.*,o.name oname from pitches p join owners o on o.id=p.owner_id where p.active=1 and p.price>0"
    pr = []
    if own: q += " and p.owner_id=?"; pr.append(own)
    ps = c.execute(q + " order by p.id", pr).fetchall()
    if not ps: return None
    out = '<div class="legend"><span class="badge b-ok">متاح</span><span class="badge b-bad">محجوز</span><span class="badge b-warn">قيد الدفع</span><span class="badge b-info">بانتظار التأكيد</span></div>'
    nowdt = now()
    for p in ps:
        t = '<div class="card pitch"><div class="ph"><h3>%s</h3><span class="muted small">%s%s</span></div><div class="slots">' % (E(p['name']), E(p['size']), (" · " + E(p['oname'])) if public_view else "")
        m = s['open_h'] * 60
        while m + s['slot_min'] <= s['close_h'] * 60:
            r = c.execute("select status from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') and start_min<? and end_min>?", (p['id'], day, m + s['slot_min'], m)).fetchone()
            lab = "%s" % hm(m)
            start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time()) + dt.timedelta(minutes=m)
            if r and r['status'] == 'confirmed': t += '<span class="slot booked">%s<small>محجوز</small></span>' % lab
            elif r and r['status'] == 'awaiting': t += '<span class="slot awaiting">%s<small>بانتظار التأكيد</small></span>' % lab
            elif r: t += '<span class="slot held">%s<small>قيد الدفع</small></span>' % lab
            elif start <= nowdt:
                if not public_view: t += '<span class="slot past">%s<small>انتهى</small></span>' % lab
            elif public_view: t += '<a class="slot free" href="/book?pitch=%d&amp;day=%s&amp;start=%d">%s<small>%s ج</small></a>' % (p['id'], day, m, lab, price(p, s, m))
            else: t += '<span class="slot free">%s<small>متاح · %s ج</small></span>' % (lab, price(p, s, m))
            m += s['slot_min']
        out += t + '</div></div>'
    return out


def cancel_card(c, b, s):
    head = '<dl class="kv"><dt>الملعب</dt><dd>%s</dd><dt>الموعد</dt><dd>%s · من %s إلى %s</dd><dt>مرجع الحجز</dt><dd>%s</dd></dl>' % (E(b['pn']), dl(b['day']), hm(b['start_min']), hm(b['end_min']), ref(b['pay_ref']))
    tk = E(b['token'])
    if b['status'] == 'cancelled':
        r = c.execute("select * from refunds where booking_id=?", (b['id'],)).fetchone()
        msg = (alert("الاسترداد: <b>%s جنيه</b> (%s)." % (eg(r['amount']), 'اتحوّل' if r['status'] == 'done' else 'هيتم التحويل لك على رقم الموبايل المسجّل'), "ok")) if r else alert("لا يوجد استرداد لأن الإلغاء كان داخل مهلة الاسترداد.", "warn")
        return '<div class="card"><h2>تم إلغاء الحجز</h2>%s%s</div>' % (head, msg)
    if b['status'] == 'held':
        return '<div class="card"><h2>إلغاء الحجز</h2>%s%s<p class="muted">لسه ماتدفعش. الإلغاء بيفضّي الموعد.</p>%s</div>' % (head, "", form("/cancel/confirm", '<input type="hidden" name="t" value="%s"><button class="btn btn-danger">تأكيد الإلغاء</button>' % tk))
    if b['status'] == 'awaiting':
        return '<div class="card"><h2>إلغاء الحجز</h2>%s%s</div>' % (head, alert("الحجز بانتظار تأكيد استلام التحويل. كلّم صاحب الخدمة لو عايز تلغي."))
    if b['status'] != 'confirmed': return '<div class="card"><h2>الحجز غير فعّال</h2>%s</div>' % head
    st, cut, ok = refund_state(b, s)
    if now() >= st: return '<div class="card"><h2>إلغاء الحجز</h2>%s%s</div>' % (head, alert("الموعد بدأ أو عدّى، مش ممكن الإلغاء."))
    if ok: msg = alert("إلغاء دلوقتي = <b>استرداد كامل %s جنيه</b>. آخر ميعاد للاسترداد الكامل: <b>%s</b> (قبل الموعد بـ %s ساعات)." % (eg(b['paid_total']), dl(cut.strftime('%Y-%m-%d %H:%M')), s['refund_hours']), "ok")
    else: msg = alert("المهلة خلصت (كانت لحد %s). لو لغيت دلوقتي <b>مش هتسترد أي مبلغ</b> (%s جنيه) والموعد هيرجع متاح لغيرك." % (dl(cut.strftime('%Y-%m-%d %H:%M')), eg(b['paid_total'])), "warn")
    lab = 'تأكيد الإلغاء واسترداد المبلغ' if ok else 'تأكيد الإلغاء بدون استرداد'
    return '<div class="card"><h2>إلغاء الحجز</h2>%s<p>المدفوع: <b>%s جنيه</b></p>%s%s</div>' % (head, eg(b['paid_total']), msg, form("/cancel/confirm", '<input type="hidden" name="t" value="%s"><button class="btn btn-danger">%s</button>' % (tk, lab)))
