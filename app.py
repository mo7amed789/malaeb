"""malaeb: football-pitch booking platform. Python stdlib + SQLite. Run: python app.py [port]"""
import sys, os, re, time, secrets, hmac, traceback, urllib.parse, datetime as dt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import core
from core import *
from core import _tl

import qr
import json
STATIC = {"app.css": "text/css; charset=utf-8", "app.js": "application/javascript; charset=utf-8", "theme.js": "application/javascript; charset=utf-8", "logo.svg": "image/svg+xml", "FONT-LICENSE.txt": "text/plain; charset=utf-8",
          "NotoSansArabic-Regular.woff": "font/woff", "NotoSansArabic-SemiBold.woff": "font/woff", "NotoSansArabic-Bold.woff": "font/woff",
          "NotoSansArabic-Medium.woff": "font/woff", "NotoSansArabic-ExtraBold.woff": "font/woff",
          "instapay.png": "image/png", "pwa.js": "application/javascript; charset=utf-8", "icon-192.png": "image/png", "icon-512.png": "image/png",
          "icon-maskable-512.png": "image/png", "apple-touch-icon.png": "image/png",
          "hero.jpg": "image/jpeg", "pitch-1.jpg": "image/jpeg", "pitch-2.jpg": "image/jpeg"}
def loopback_host(v):
    """True لو الـHost أو الـnetloc ده loopback (127.0.0.1 / ::1 / localhost) — بيتجاهل البورت وطريقة الكتابة."""
    v = (v or "").strip().lower()
    if v.startswith("["):
        return v[1:v.find("]")] == "::1" if "]" in v else False
    return v.split(":", 1)[0] in ("127.0.0.1", "localhost", "::1")

def same_site_post(org, hst, ref):
    """هل الـPOST ده جاي من نفس الموقع؟

    Origin موجود: لازم يطابق Host بالظبط (وبنسمح بالـloopback).
    Origin مش موجود أو قيمته "null": ده مش دليل هجوم — موبايلات وwebviews وإضافات
    خصوصية بيشيلوه، والعميل الحقيقي بيتقفل برسالة "غير مسموح". في الحالة دي بنعتمد
    على Referer لو موجود، وعلى CSRF token اللي لسه إجباري في كل الأحوال.
    """
    def netloc(u):
        try:
            return (urllib.parse.urlsplit(u or "").netloc or "").strip().lower()
        except ValueError:
            return ""
    h = (hst or "").strip().lower()
    if not h:
        return False
    try:
        want = (setting("site_host") or "").strip().lower()
    except Exception:
        want = ""
    if want and h != want:
        return False
    o = (org or "").strip().lower()
    if o and o != "null":
        onet = netloc(o)
        return bool(onet) and (onet == h or (loopback_host(onet) and loopback_host(h)))
    rnet = netloc(ref)
    return not rnet or rnet == h or (loopback_host(rnet) and loopback_host(h))


FIELDS = {"/login": {"username", "password"}, "/setup": {"username", "password", "confirm", "code"}, "/logout": set(),
          "/account/password": {"current", "new", "confirm"}, "/hold": {"pitch", "day", "start", "name", "phone"},
          "/pay/submit": {"t", "transfer_ref", "note"}, "/cancel/confirm": {"t"}, "/admin/confirm": {"id"}, "/admin/reject": {"id", "reason"},
          "/admin/cancel": {"id", "day"}, "/admin/block": {"pitch", "day", "start", "op"}, "/admin/hours": {"open_h", "close_h", "slot_min", "evening_from", "hold_min", "platform_fee", "instapay_handle", "instapay_note", "refund_hours", "idle_owner_min", "idle_admin_min"},
          "/admin/pitch": {"id", "owner_id", "name", "size", "price", "evening_price", "fee_override", "active", "open_h", "close_h", "slot_min"},
          "/platform/owner": {"name", "username"}, "/platform/ownerlogin": {"owner_id", "username"}, "/platform/resetpw": {"owner_id"},
          "/platform/refund/done": {"id"}, "/platform/settle": {"owner_id", "day"}}
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{12,40}")
USER_RE = re.compile(r"[a-z0-9._-]{3,30}")
MSG_GENERIC = "حصل خطأ. حاول تاني."
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; manifest-src 'self'; worker-src 'self'"


def err_html(code, msg=None):
    t = {400: "طلب غير صحيح", 403: "غير مسموح", 404: "غير موجود", 405: "غير مسموح", 409: "تعارض", 413: "الطلب كبير", 429: "طلبات كتير", 500: "خطأ في النظام"}.get(code, "خطأ")
    return public('<div class="card"><h2>%s</h2><p>%s</p><a class="btn btn-ghost" href="/">الصفحة الرئيسية</a></div>' % (E(t), E(msg or MSG_GENERIC)), t, "narrow")


# One-time temp passwords live in RAM only: token -> (username, pw, role_label, expiry).
# The POST redirects to a GET that reads it, so a refresh shows the same password instead of
# silently minting a new one (which would break the password the admin already wrote down).
TEMP_PW = {}
TEMP_TTL = 600


def temp_put(username, pw, role_label):
    t = time.time()
    for k in [k for k, v in list(TEMP_PW.items()) if v[3] < t]: TEMP_PW.pop(k, None)
    if len(TEMP_PW) > 200:
        for k in sorted(TEMP_PW, key=lambda k: TEMP_PW[k][3])[:100]: TEMP_PW.pop(k, None)
    tok = secrets.token_urlsafe(18)
    TEMP_PW[tok] = (username, pw, role_label, t + TEMP_TTL)
    return tok


def bk_by_token(c, t):
    if not TOKEN_RE.fullmatch(t or ""): return None
    return c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.token=?", (t,)).fetchone()


BALL = ('<svg class="ball" viewBox="0 0 24 24" aria-hidden="true">'
        '<circle cx="12" cy="12" r="10.4" stroke="currentColor" stroke-width=".9" fill="none"/>'
        '<path d="M12 6.6l3.9 2.9-1.5 4.6H9.6L8.1 9.5z" fill="currentColor" fill-opacity=".9"/>'
        '<path d="M12 1.6v5M4.4 5.9l3.7 3.6M1.9 13.6l4.7-1.1M6.9 20.9l1.9-4.6M17.1 20.9l-1.9-4.6M22.1 13.6l-4.7-1.1M19.6 5.9l-3.7 3.6" '
        'stroke="currentColor" stroke-width=".9" stroke-linecap="round" opacity=".55" fill="none"/></svg>')


def home_page(c, s, d, pick, g, today, lo_day=None, only=None):
    lo_day = lo_day or today
    ps = c.execute("select p.*,o.name oname from pitches p join owners o on o.id=p.owner_id "
                   "where p.active=1 and p.price>0" + (" and p.id=?" if only else "") + " order by p.id", (only,) if only else ()).fetchall()
    starts = set()
    for p_ in ps:
        o_, c_ = pitch_hours(p_, s); m_ = o_ * 60
        sm_ = pitch_slot(p_, s)
        while m_ + sm_ <= c_ * 60: starts.add(m_); m_ += sm_
    opts = "".join('<option value="%d"%s>%s</option>' % (m, ' selected' if pick == m else '', hm(m) + (" · بعد منتصف الليل" if m >= 1440 else "")) for m in sorted(starts))
    # never show a time dropdown with no times in it: with nothing bookable the whole search form goes away
    sform = ""
    if starts:
        sform = ('<form class="lx-search" method="get" action="/#slots" role="search" aria-label="ابحث عن موعد متاح">'
                 '<div class="lx-f"><span class="lx-l">اختار التاريخ</span><input type="date" name="day" value="%s" min="%s" max="%s" lang="en-GB" required></div>'
                 '<div class="lx-f"><span class="lx-l">اختار الوقت</span><select name="time"><option value="">كل المواعيد</option>%s</select></div>'
                 '<button class="lx-go">%s<span>ابحث</span></button></form>') % (
            d, lo_day, today + dt.timedelta(BOOK_AHEAD_DAYS), opts, ic("search"))
    feats = ""
    for icon, lab, sub in (("zap", "حجز فوري", "من غير مكالمات"), ("instapay", "دفع عبر InstaPay", "تحويل مباشر وآمن"),
                           ("badgecheck", "تأكيد بعد التحويل", "بنراجع ونأكد بسرعة"),
                           ("refund2", "استرداد كامل", "قبل الموعد بـ %d ساعة" % s['refund_hours'])):
        if icon == "instapay":  # the official wordmark from instapay.eg, on a white tile so it reads on the dark hero
            visual, cls = '<img class="lx-fip" src="/static/instapay.png" alt="InstaPay" width="89" height="16">', " lx-fic-logo"
        else:
            visual, cls = ic(icon), ""
        feats += '<li><span class="lx-fic%s">%s</span><span class="lx-ft"><b>%s</b><small>%s</small></span></li>' % (cls, visual, lab, sub)
    hero = ('<section class="lx-hero"><img class="lx-bg" src="/static/hero.jpg" alt="" width="1280" height="549" fetchpriority="high">'
            '<span class="lx-veil"></span><div class="lx-hero-in">'
            '<span class="lx-kick">حجز الملاعب أونلاين</span>'
            '<h1>احجز ملعبك بسهولة<br><em>وعيش متعة كرة القدم</em></h1>'
            '<p class="lx-lead">ملاعب مميزة · حجز سريع · أسعار مناسبة</p>%s'
            '<ul class="lx-feats">%s</ul></div></section>') % (
        sform, feats)

    cards = ""; free_all = 0
    nowdt = now()
    for i, p in enumerate(ps):
        o_h, c_h = pitch_hours(p, s); m0 = o_h * 60; sm = pitch_slot(p, s)
        lo = int(price(p, s, m0))
        if s['evening_from'] < 24 and s['evening_from'] < c_h: lo = min(lo, int(price(p, s, s['evening_from'] * 60)))
        m = m0; free_n = 0
        while m + sm <= c_h * 60:
            busy = c.execute("select 1 from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') "
                             "and start_min<? and end_min>?", (p['id'], str(d), m + sm, m)).fetchone()
            if not busy and dt.datetime.combine(d, dt.time()) + dt.timedelta(minutes=m) > nowdt: free_n += 1
            m += sm
        free_all += free_n
        daylab = "النهارده" if d == today else dname(d)
        av = ("<b>%d</b> موعد متاح %s" % (free_n, daylab)) if free_n else "مفيش مواعيد فاضلة %s" % daylab
        cards += ('<article class="lx-card"><a class="lx-card-img" href="#slots" aria-hidden="true" tabindex="-1">'
                  '<img src="/static/pitch-%d.jpg" alt="" loading="lazy" width="1248" height="832"></a>'
                  '<div class="lx-card-b"><div class="lx-card-t"><h3>%s</h3><span class="lx-card-size">%s</span></div>'
                  '<p class="lx-card-o">%s</p><p class="lx-card-h">المواعيد: من %s إلى %s</p>'
                  '<p class="lx-card-free">%s</p><div class="lx-card-f">'
                  '<span class="lx-price">من <b>%d</b> ج<small> / ساعة</small></span>'
                  '<a class="lx-btn" href="#slots">احجز الآن</a></div></div></article>') % (
            (i % 2) + 1, E(p['name']), E(p['size']), E(p['oname']), hm(m0), hmx(c_h * 60), av, lo)
    pitches = ('' if not cards else ('<section class="lx-sec" id="pitches"><div class="lx-sh">'
               '<span class="lx-eyebrow">ملاعبنا</span><h2>اختار ملعبك</h2>'
               '<p class="lx-sec-p">ملاعب معتمدة بأسعار واضحة — كل الأسعار لساعة كاملة.</p></div>'
               '<div class="lx-grid%s">%s</div></section>') % (' one' if len(ps) == 1 else '', cards))

    if pick is not None:
        note = (                '<div class="lx-sres">نتايج البحث: <b>%s</b> %s · الساعة <b>%s</b>'
                '<a href="/?day=%s">مسح الفلتر</a></div>') % (dname(d), dl(d), hmx(pick), d)
    else:
        note = '<p class="lx-sec-p">اختار الموعد اللي يناسبك — الموعد بيتحجز لك طول ما إنت بتدفع.</p>'
    if not ps:
        slots = ('<section class="lx-sec" id="slots"><div class="lx-sh"><span class="lx-eyebrow">المواعيد</span>'
                 '<h2>الحجز هيفتح قريب</h2></div><div class="card">%s</div></section>') % empty(
            "pitch", "المنصة لسه بتجهّز", "الملاعب والمواعيد هتظهر هنا أول ما تتضاف. ارجع لنا قريب إن شاء الله.")
    else:
        slots = ('<section class="lx-sec" id="slots"><div class="lx-sh"><span class="lx-eyebrow">المواعيد</span>'
                 '<h2>اختار يومك وموعدك</h2>%s</div>') % note
        if only and ps:
            slots += ('<div class="lx-sres">بتحجز في: <b>%s</b><a href="/?day=%s">شوف كل الملاعب</a></div>' % (E(ps[0]['name']), d))
        slots += daynav(str(d), "/", lo_day, today + dt.timedelta(BOOK_AHEAD_DAYS), ("&pitch=%d" % only) if only else "")
        if not free_all:
            tmr = d + dt.timedelta(1); hi = today + dt.timedelta(BOOK_AHEAD_DAYS)
            act = ('<a class="btn btn-sm" href="/?day=%s">شوف %s</a>' % (tmr, dname(tmr))) if tmr <= hi else ""
            slots += '<div class="card">%s</div>' % empty(
                "calendar", "مفيش مواعيد فاضلة %s" % ("النهارده" if d == today else dname(d)),
                "المواعيد اللي بدأت أو اتحجزت مش بتظهر للحجز. المواعيد بتتفتح كل يوم من أول الصبح، اختار يوم تاني من الشريط فوق.", act)
        else:
            slots += g + '<p class="muted small">الموعد «قيد الدفع» ممكن يفضى لو العميل مادفعش خلال %d دقيقة.</p>' % s['hold_min']
        slots += '</section>'

    ip = s['instapay_handle']
    pay_a = ("حوّل على <b>%s</b> عبر InstaPay وبعدها ابعت رقم العملية من صفحة الدفع." % E(ip)) if ip else "الدفع عبر InstaPay — كلّم صاحب الملعب وهو هيبعتلك بيانات التحويل."
    faq = ""
    for qq, aa in (("إزاي أحجز؟", "اختار اليوم والموعد من الجدول، اكتب اسمك ورقم موبايلك، وحوّل المبلغ. الموعد بيتحجز لك %d دقيقة لحد ما تبعت مرجع التحويل." % s['hold_min']),
                   ("إزاي أدفع؟", pay_a),
                   ("إمتى أقدر ألغي وأسترد فلوسي؟", "الإلغاء قبل الموعد بـ %d ساعة على الأقل بيرجّع المبلغ كامل. بعد كده تقدر تلغي بس من غير استرداد." % s['refund_hours']),
                   ("الحجز بيتأكد إمتى؟", "أول ما نراجع التحويل، الحجز بيتحوّل من «بانتظار التأكيد» لـ«مؤكد»، وتقدر تتابعه من رابط الحجز اللي بيظهرلك بعد الدفع.")):
        faq += '<details><summary>%s</summary><p>%s</p></details>' % (qq, aa)
    faq = ('<section class="lx-sec" id="faq"><div class="lx-sh"><span class="lx-eyebrow">الأسئلة الشائعة</span>'
           '<h2>كل اللي محتاج تعرفه</h2></div><div class="lx-faq">%s</div></section>') % faq
    promo = ('<section class="lx-promo"><div class="lx-promo-in"><div class="lx-promo-txt">'
             '<span class="lx-eyebrow on-dark">جاهز للماتش؟</span><h2>احجز الآن واستمتع</h2>'
             '<p>موعدك في ثواني — كل التفاصيل على الموبايل.</p>'
             '<a class="lx-btn lx-btn-w" href="#slots">احجز موعدك</a></div>'
             '<div class="lx-promo-art">%s</div></div></section>') % BALL
    return hero + pitches + slots + faq + (promo if ps else "")


def book_form(c, s, p, d, a, errs=None, name="", phone=""):
    errs = errs or {}
    price_text = E(str(total_pounds(p, s, a)))
    fee_note = ('<p class="muted small">شامل %d ج رسوم خدمة</p>' % fee_pounds(p, s)) if fee_pounds(p, s) else ""
    return ('<div class="card book-card"><ol class="mini-steps"><li class="on">الموعد</li><li>التحويل</li><li>إرسال المرجع</li><li>التأكيد</li></ol>'
            '<div class="book-head"><span class="p-ic">%s</span><div class="p-meta"><h2>حجز %s</h2><span class="p-sub">%s</span></div></div>'
            '<dl class="kv"><dt>اليوم</dt><dd>%s</dd><dt>المواعيد</dt><dd>من %s إلى %s</dd></dl>'
            '<div class="price-panel"><span>سعر الحجز</span><strong>%s <small>ج</small></strong></div>%s%s'
            '<p class="muted small">الموعد هيتحجز لك مؤقتاً %d دقيقة لحد ما تدفع.</p></div>') % (
        ic("pitch"), E(p['name']), E(p['size']), day_text(d, a), hm(a), end_text(a, a + pitch_slot(p, s)), price_text, fee_note,
        form("/hold", '<input type="hidden" name="pitch" value="%d"><input type="hidden" name="day" value="%s"><input type="hidden" name="start" value="%d">' % (p['id'], d, a)
             + fld("الاسم", '<input name="name" value="%s" maxlength="50" required autocomplete="name">' % E(name), "", errs.get("name", ""))
             + fld("رقم الموبايل", '<input name="phone" value="%s" maxlength="20" inputmode="tel" dir="ltr" placeholder="01XXXXXXXXX" required autocomplete="tel">' % E(phone), "رقم مصري: 010 / 011 / 012 / 015", errs.get("phone", ""))
             + '<button class="btn btn-block">متابعة للدفع</button>'),
        s['hold_min'],
    )


def pay_page(c, s, b, err="", base="", err_field="transfer_ref"):
    pn = E(b['pn'])
    brk = ""
    if b['amount'] and b['platform_cut'] and b['platform_cut'] > 0 and b['amount'] + b['platform_cut'] == b['paid_total']:
        brk = '<dt>التفصيل</dt><dd class="small muted">سعر الملعب %s ج + رسوم خدمة %s ج</dd>' % (eg(b['amount']), eg(b['platform_cut']))
    head = '<dl class="kv"><dt>الملعب</dt><dd>%s</dd><dt>الموعد</dt><dd>%s</dd><dt>المبلغ</dt><dd>%s جنيه</dd>%s<dt>مرجع الحجز</dt><dd>%s</dd></dl>' % (pn, span_html(b['day'], b['start_min'], b['end_min']), eg(b['paid_total']), brk, ref(b['pay_ref']))
    if base:
        link = base + "/pay?t=" + b['token']
        head += ('<div class="save-link"><span>احفظ رابط الحجز للرجوع إليه أو للإلغاء</span><div class="row">'
                 '<a class="save-url ltr" href="%s">%s</a><button type="button" class="btn btn-ghost btn-sm" data-copy="%s">نسخ الرابط</button></div></div>') % (
            E(link), E(link), E(link))
    st = b['status']
    if st == 'confirmed':
        return '<div class="card"><ol class="mini-steps"><li class="done">الموعد</li><li class="done">التحويل</li><li class="done">إرسال المرجع</li><li class="done">التأكيد</li></ol><div class="card-h"><h2>تم تأكيد الحجز</h2><span class="badge b-ok">مؤكد</span></div>%s%s<hr><div class="row"><a class="btn btn-ghost" href="/?day=%s">رجوع لصفحة الحجز</a><a class="btn btn-danger" href="/cancel?t=%s">إلغاء الحجز</a></div></div>' % (alert("حجزك مؤكد. احتفظ بالرابط ده لو احتجت تلغي.", "ok"), head, b['day'], E(b['token']))
    if st == 'awaiting':
        return '<div class="card"><ol class="mini-steps"><li class="done">الموعد</li><li class="done">التحويل</li><li class="done">إرسال المرجع</li><li class="on">التأكيد</li></ol><div class="card-h"><h2>بانتظار تأكيد التحويل</h2><span class="badge b-info">معلّق</span></div>%s<p class="muted">استلمنا مرجع التحويل <b class="ltr">%s</b>. الموعد محجوز لك لحد ما يتم التأكيد.</p></div>' % (head, E(b['transfer_ref']))
    if st != 'held':
        msg = {'expired': 'انتهت مهلة الدفع والموعد رجع متاح.', 'rejected': 'لم يتم تأكيد استلام التحويل (السبب: %s). الموعد رجع متاح. لو دفعت فعلاً كلّم صاحب الخدمة.' % E(b['reject_reason'] or '-')}.get(st, 'الحجز غير فعّال.')
        return '<div class="card"><div class="card-h"><h2>لم يتم الحجز</h2><span class="badge b-bad">غير فعّال</span></div>%s%s<a class="btn" href="/?day=%s">احجز موعد تاني</a></div>' % (alert(msg, "bad"), head, b['day'])
    left = max(int((dt.datetime.fromisoformat(b['held_until']) - now()).total_seconds()), 0); h = s['instapay_handle']
    open_btn = '<div data-instapay-area><button type="button" class="btn btn-block" data-instapay-open>افتح إنستاباي</button></div>'
    amt_txt = eg(b['paid_total'])
    amt_row = '<div class="copy"><span class="muted">المبلغ المطلوب:</span><span class="big">%s ج</span><button type="button" class="btn btn-sm" data-copy="%s" data-copied-label="اتنسخ">نسخ</button></div>' % (amt_txt, amt_txt)
    hb = ('<div class="copy"><span class="muted">حوّل على InstaPay:</span><span class="big">%s</span><button type="button" class="btn btn-sm" data-copy="%s" data-copied-label="اتنسخ">نسخ</button></div>' % (E(h), E(h))) if h else alert("لم يتم إدخال عنوان InstaPay بعد. كلّم صاحب الخدمة.", "warn")
    guide = '<p class="muted small">الصق المبلغ والرقم في إنستاباي، وبعدين ارجع هنا واكتب مرجع التحويل تحت.</p>'
    note = ('<p class="muted">%s</p>' % E(s['instapay_note'])) if s['instapay_note'] else ""
    return ('<div class="card"><ol class="mini-steps"><li class="done">الموعد</li><li class="on">التحويل</li><li>إرسال المرجع</li><li>التأكيد</li></ol><div class="card-h"><h2>الدفع بالتحويل عبر InstaPay</h2><span class="badge b-warn">قيد الدفع</span></div>%s%s%s%s%s%s%s<hr>%s<p class="muted small">الموعد محجوز لك %d دقيقة. لو المهلة خلصت قبل ما ترسل المرجع، الموعد بيرجع متاح.</p></div>') % (
        head, open_btn, amt_row, hb, guide, note, "",
        form("/pay/submit", '<input type="hidden" name="t" value="%s">' % E(b['token']) + fld("رقم/مرجع عملية التحويل (إجباري)", '<input name="transfer_ref" maxlength="20" dir="ltr" inputmode="numeric" required>', "هتلاقيه في إيصال InstaPay (أرقام بس)", err if err_field == "transfer_ref" else "") + fld("ملاحظة (اختياري)", '<input name="note" maxlength="120">', "", err if err_field == "note" else "") + '<button class="btn btn-block">تم التحويل، أرسل المرجع</button>'), left // 60)


class H(BaseHTTPRequestHandler):
    timeout = 15; server_version = "malaeb"; sys_version = ""
    cookies_out = ()
    def log_message(self, *a): pass
    def send_error(self, code, message=None, explain=None):
        try: self.out(err_html(code), code)
        except Exception: pass
    def ip(self):
        if TRUST_PROXY:
            x = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
            if x: return x[:45]
        return self.client_address[0]
    def link_base(self):
        host = (self.headers.get("Host") or "").strip()[:120]
        if not host or any(ch in host for ch in " \t/\\\"'<>"):
            host = "localhost:%d" % self.server.server_address[1]
        return ("https" if HTTPS else "http") + "://" + host
    def out(self, body, code=200, loc=None, ctype="text/html; charset=utf-8", cache="no-store"):
        self.send_response(code)
        for ck in self.cookies_out: self.send_header("Set-Cookie", ck)
        if loc: self.send_header("Location", loc)
        for k, v in (("Cache-Control", cache), ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Content-Security-Policy", CSP), ("Permissions-Policy", "geolocation=(), camera=(), microphone=(), payment=()"),
                     ("Cross-Origin-Opener-Policy", "same-origin"), ("Cross-Origin-Resource-Policy", "same-origin"), ("Content-Type", ctype), ("Content-Length", str(len(body)))):
            self.send_header(k, v)
        for k, v in getattr(self, "xh", ()): self.send_header(k, v)
        if HTTPS: self.send_header("Strict-Transport-Security", "max-age=31536000")
        self.end_headers()
        if self.command != "HEAD": self.wfile.write(body)
    def cookies(self):
        d = {}
        for part in self.headers.get("Cookie", "")[:4000].split(";"):
            if "=" in part:
                k, v = part.strip().split("=", 1); d.setdefault(k, v)
        return d
    def me(self, c, ck):
        self.user = None; _tl.who = ''; _tl.role = ''
        try:
            uid, exp, nonce, sig = ck.get("s", "").split(".")
            u = c.execute("select * from users where id=?", (int(uid),)).fetchone()
            if u and int(exp) > time.time() and hmac.compare_digest(sig, sign(u['id'], int(exp), nonce, u['pw_ver'])):
                # server-side idle limit: the session dies after N quiet minutes even if the browser stays open
                lim = S(c)['idle_admin_min' if u['role'] == 'platform' else 'idle_owner_min'] * 60
                now_ts = int(time.time()); sid = ck["s"]
                row = c.execute("select last from activity where sid=?", (sid,)).fetchone()
                if row and now_ts - int(row['last']) > lim:
                    if rate_ok("aud:" + self.ip(), 30, 600): audit(c, self.ip(), "idle_timeout", "%d min limit" % (lim // 60), u['username'])
                    return None
                c.execute("insert or replace into activity(sid,last) values(?,?)", (sid, now_ts))
                _tl.idle_sec = lim
                self.user = u; _tl.who = u['username']; _tl.role = u['role']
                return "platform" if u['role'] == 'platform' else u['owner_id']
        except Exception: pass
        return None
    def guard(self, c, path, who):
        if not path.startswith(("/admin", "/platform", "/account")): return None
        if c.execute("select 1 from users where role='platform'").fetchone() is None: return "/setup"
        if who is None: return "/login?expired=1" if getattr(self, "had_session", False) else "/login"
        if self.user['must_change'] and path != "/account/password": return "/account/password"
        return None
    def do_GET(self): self.run("GET")
    def do_HEAD(self): self.run("GET")
    def do_POST(self): self.run("POST")
    def do_PUT(self): self.send_error(405)
    do_DELETE = do_PATCH = do_OPTIONS = do_PUT

    def run(self, method):
        self.cookies_out = []; c = None; ip = self.ip(); _tl.who = ''; _tl.role = ''; _tl.counts = {}; _tl.csrf = ''
        try:
            try:
                if not rate_ok("req:" + ip, 300, 60): raise Bad("طلبات كتير. استنى شوية وحاول تاني.", 429)
                c = db(); sweep(c)
                ck = self.cookies(); mc = ck.get("mc", ""); self.had_session = bool(ck.get("s"))
                if not re.fullmatch(r"[0-9a-f]{32}", mc):
                    mc = secrets.token_hex(16); self.cookies_out.append("mc=%s%s; Max-Age=31536000" % (mc, cookie_attrs()))
                _tl.csrf = csrf_for(mc); self.mc = mc
                who = self.me(c, ck); u = urllib.parse.urlsplit(self.path)
                if len(self.path) > 2000: raise Bad("الرابط طويل جداً.", 414)
                try: pairs = urllib.parse.parse_qsl(u.query, keep_blank_values=True, max_num_fields=40, strict_parsing=False)
                except ValueError: raise Bad("طلب غير صحيح.", 400, "bad_query")
                q = {}
                for k, v in pairs:
                    if k in q: raise Bad("طلب غير صحيح.", 400, "param_pollution", k)
                    q[k] = v
                g = self.guard(c, u.path, who)
                if method == "GET":
                    if g: return self.out(b"", 303, g)
                    self.get(c, u.path, q, who)
                else:
                    f = self.read_form(u.path)
                    org, hst, ref = self.headers.get("Origin", ""), self.headers.get("Host", ""), self.headers.get("Referer", "")
                    # Origin موجود لازم يطابق Host. Origin مش موجود أو "null" بنكمّل على Referer،
                    # وCSRF token تحت إجباري في الحالتين. التفاصيل في same_site_post().
                    if not same_site_post(org, hst, ref):
                        raise Bad("طلب مرفوض. جرّب نافذة InPrivate — ممكن إضافة في المتصفح أو بروكسي/VPN بيغيّر الطلب.", 403,
                                  "cross_origin", "origin=%r host=%r referer=%r" % (org[:80], hst[:80], ref[:80]))
                    if not hmac.compare_digest(f.get("_csrf", ""), _tl.csrf):
                        if rate_ok("aud:" + ip, 30, 600): audit(c, ip, "csrf_fail", "%s %s" % (self.command, u.path.split("?")[0][:60]), _tl.who)
                        return self.out(self.session_page(), 403)
                    f.pop("_csrf", None)
                    if g and u.path != "/logout": return self.out(b"", 303, g)
                    self.post(c, u.path, f, who)
            except Bad as e:
                if e.event and c is not None and rate_ok("aud:" + ip, 30, 600): audit(c, ip, e.event, "%s %s %s" % (self.command, self.path.split("?")[0][:60], e.detail), _tl.who)
                self.out(err_html(e.code, e.msg), e.code)
        except (BrokenPipeError, ConnectionError, TimeoutError): pass
        except Exception:
            sys.stderr.write("[error] %s %s\n%s\n" % (self.command, self.path.split("?")[0], traceback.format_exc()))
            try: self.out(err_html(500, "حصل خطأ غير متوقع. حاول تاني، ولو استمر كلّم المسؤول."), 500)
            except Exception: pass
        finally:
            if c is not None: c.close()

    def read_form(self, path):
        if path not in FIELDS: raise Bad("غير موجود.", 404)
        try: n = int(self.headers.get("Content-Length", "0"))
        except ValueError: raise Bad("طلب غير صحيح.", 400, "bad_length")
        if n < 0 or n > 65536: raise Bad("الطلب كبير جداً.", 413, "too_large", str(n))
        if not self.headers.get("Content-Type", "").lower().startswith("application/x-www-form-urlencoded"): raise Bad("طلب غير صحيح.", 400, "bad_content_type")
        try: pairs = urllib.parse.parse_qsl(self.rfile.read(n).decode("utf-8"), keep_blank_values=True, max_num_fields=40)
        except (UnicodeDecodeError, ValueError): raise Bad("طلب غير صحيح.", 400, "bad_encoding")
        f = {}
        for k, v in pairs:
            if k in f: raise Bad("طلب غير صحيح.", 400, "param_pollution", k)
            if k != "_csrf" and k not in FIELDS[path]: raise Bad("طلب غير صحيح.", 400, "unexpected_field", "%s: %s" % (path, k[:40]))
            f[k] = v
        return f

    def need_platform(self, who):
        if who != "platform": raise Bad("غير موجود.", 404, "idor_attempt", "platform-only")

    def only_platform_admin(self, c):
        """True when the signed-in platform admin is the only one: losing this password locks everyone out."""
        if getattr(self, "user", None) is None or self.user['role'] != 'platform': return False
        return c.execute("select count(*) from users where role='platform'").fetchone()[0] == 1

    def dest(self, c, u):
        """Where a signed-in user belongs: /admin renders each role's own dashboard."""
        if u['must_change']: return "/account/password"
        if u['role'] != 'platform' and not c.execute("select 1 from pitches where owner_id=? limit 1", (u['owner_id'],)).fetchone():
            return "/admin/settings?first=1"
        return "/admin"

    def session_page(self):
        return public('<div class="card auth-card"><div class="auth-head"><h2>انتهت الجلسة</h2>'
                      '<p class="muted">الصفحة دي كانت مفتوحة فترة طويلة، أو الجلسة اتقفلت من جهاز تاني. اللي عملته محصلش حفظ. '
                      'سجّل دخولك تاني وارجع للصفحة اللي كنت فيها.</p></div>'
                      '<div class="row"><a class="btn" href="/login">تسجيل الدخول</a><a class="btn btn-ghost" href="/">الصفحة الرئيسية</a></div></div>',
                      "انتهت الجلسة", "auth")

    # ============================================================ GET
    def get(self, c, path, q, who):
        s = S(c); own = who if isinstance(who, int) else None; today = dt.date.today()
        if path == "/manifest.webmanifest":
            man = {"id": "/", "name": "يلا حجز", "short_name": "يلا حجز", "description": "احجز ملعب كرة القدم أونلاين",
                   "start_url": "/", "scope": "/", "display": "standalone", "orientation": "portrait", "dir": "rtl", "lang": "ar",
                   "background_color": "#0a0a0b", "theme_color": "#0a0a0b",
                   "icons": [{"src": "/static/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
                             {"src": "/static/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                             {"src": "/static/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}]}
            return self.out(json.dumps(man, ensure_ascii=False).encode(), 200, None, "application/manifest+json; charset=utf-8", "no-cache")
        if path == "/sw.js":
            try:
                with open(os.path.join(BASE, "static", "sw.js"), "rb") as fh: data = fh.read()
            except OSError: raise Bad("غير موجود.", 404)
            return self.out(data, 200, None, "application/javascript; charset=utf-8", "no-cache")
        if path == "/offline":
            return self.out(public('<div class="card" role="alert"><h2>مفيش اتصال بالإنترنت</h2>'
                                   '<p>المواعيد والحجز محتاجين إنترنت. اتأكد من الاتصال وحاول تاني.</p>'
                                   '<p class="muted small">مفيش أي حجز اتعمل وإنت أوفلاين. المواعيد بتظهر بس وإنت متصل، عشان ما تشوفش ميعاد قديم.</p>'
                                   '<button type="button" class="btn" data-reload>حاول تاني</button></div>', "مفيش اتصال", "narrow"))
        if path.startswith("/static/"):
            n = path[8:]
            if n not in STATIC: raise Bad("غير موجود.", 404)
            try:
                with open(os.path.join(BASE, "static", n), "rb") as fh: data = fh.read()
            except OSError: raise Bad("غير موجود.", 404)
            return self.out(data, 200, None, STATIC[n], "public, max-age=300")
        if path == "/api/notify/token" or path == "/api/notify":
            return self.api_notify(c, path, who)
        if path == "/":
            d = to_day(q["day"]) if q.get("day") else today
            lo_day = biz_lo(c, s); d = min(max(d, lo_day), today + dt.timedelta(BOOK_AHEAD_DAYS))
            tv = (q.get("time") or "").strip()
            pick = int(tv) if tv.isdigit() and 0 <= int(tv) < 2000 else None
            only = int(q["pitch"]) if q.get("pitch", "").isdigit() and len(q["pitch"]) < 10 else None
            if only and not c.execute("select 1 from pitches where id=? and active=1 and price>0", (only,)).fetchone(): only = None
            g = slots_html(c, str(d), s, None, True, pick, False, only)
            body = home_page(c, s, d, pick, g, today, lo_day, only)
            nav = '<a href="#slots">المواعيد</a><a href="#pitches">ملاعبنا</a><a href="#faq">الأسئلة الشائعة</a>'
            return self.out(public(body, "احجز ملعبك", "full", "pub-home", nav))
        if path == "/book":
            p, d, a = slot_check(c, s, q.get("pitch"), q.get("day"), q.get("start"))
            return self.out(public(book_form(c, s, p, d, a), "حجز", "narrow"))
        if path in ("/cancel", "/pay"):
            b = bk_by_token(c, q.get("t", ""))
            if b is None: self.miss(c); raise Bad("الرابط غير صحيح.", 404)
            return self.out(public(cancel_card(c, b, s) if path == "/cancel" else pay_page(c, s, b, base=self.link_base()), "حجزك", "narrow"))
        if path == "/login":
            if who is not None: return self.out(b"", 303, self.dest(c, self.user))
            if c.execute("select 1 from users where role='platform'").fetchone() is None: return self.out(b"", 303, "/setup")
            note = ("تم تسجيل الخروج. تقدر تدخل تاني في أي وقت." if q.get("out") else
                    "انتهت جلستك أو اتقفلت من جهاز تاني. سجّل دخولك تاني وكمّل من حيث ما كنت." if q.get("expired") else "")
            return self.out(public(self.loginform(note=note), "دخول", "auth"))
        if path == "/setup":
            if c.execute("select 1 from users where role='platform'").fetchone(): return self.out(b"", 303, "/login")
            return self.out(public(self.setupform(), "الإعداد الأول", "auth"))
        if path == "/account/password":
            forced = bool(self.user['must_change']); solo = self.only_platform_admin(c)
            if forced: return self.out(public(self.pwform(True, solo=solo), "كلمة السر", "auth"))
            return self.out(shell("حسابي", self.pwform(False, ok=bool(q.get("changed")), solo=solo), ""))
        # ---- staff pages (guard already ensured login)
        _tl.counts = self.counts(c, own)
        if path.startswith("/platform") and who != "platform": raise Bad("غير موجود.", 404, "idor_attempt", "platform GET " + path)
        if path == "/platform/temppw": return self.g_temppw(c, q)
        route = {"/admin": self.g_dash, "/admin/bookings": self.g_bookings, "/admin/queue": self.g_queue, "/admin/booking": self.g_booking, "/admin/settings": self.g_settings, "/admin/qr": self.g_qr, "/admin/qr.png": self.g_qrfile, "/admin/qr.svg": self.g_qrfile,
                 "/platform": self.g_settle, "/platform/refunds": self.g_refunds, "/platform/owners": self.g_owners, "/platform/audit": self.g_audit}.get(path)
        if not route: raise Bad("غير موجود.", 404)
        return route(c, s, q, own, today)

    def miss(self, c):
        ip = self.ip()
        if not rate_ok("miss:" + ip, 15, 600): raise Bad("طلبات كتير. استنى شوية.", 429)
        if rate_ok("missl:" + ip, 3, 600): audit(c, ip, "token_miss", "unknown booking token")

    # ---- read-only feed for the Android apps' notifications (additive; nothing else calls it)
    NOTIFY_DAYS = 60
    def _ntok(self, uid, exp, ver): return hmac.new(secret(), ("n.%s.%s.%s" % (uid, exp, ver)).encode(), hashlib.sha256).hexdigest()
    def api_notify(self, c, path, who):
        import json
        def js(obj, code=200): return self.out(json.dumps(obj, ensure_ascii=False).encode("utf-8"), code, None, "application/json; charset=utf-8")
        if not rate_ok("notify:" + self.ip(), 240, 600): return js({"ok": 0, "error": "rate"}, 429)
        if path == "/api/notify/token":
            # needs a live signed-in session; returns a long-lived read-only token for this one user (dies when the password changes)
            if who is None or self.user['must_change']: return js({"ok": 0, "error": "auth"}, 401)
            exp = int(time.time()) + self.NOTIFY_DAYS * 86400
            return js({"ok": 1, "token": "%s.%s.%s" % (self.user['id'], exp, self._ntok(self.user['id'], exp, self.user['pw_ver'])),
                       "role": "platform" if self.user['role'] == 'platform' else "owner"})
        try:
            uid, exp, sig = (self.headers.get("X-Notify-Token", "") or "").split(".")
            u = c.execute("select * from users where id=?", (int(uid),)).fetchone()
            ok = bool(u) and int(exp) > time.time() and not u['must_change'] and hmac.compare_digest(sig, self._ntok(u['id'], int(exp), u['pw_ver']))
        except Exception: u = None; ok = False
        if not ok: return js({"ok": 0, "error": "auth"}, 401)
        plat = u['role'] == 'platform'; own = None if plat else u['owner_id']
        w = "" if plat else " and p.owner_id=?"; pr = () if plat else (own,)
        cut = str(now() - dt.timedelta(days=3))
        base = "select b.id,b.day,b.start_min,b.amount,p.name pn from bookings b join pitches p on p.id=b.pitch_id where "
        def rows(sql, args):
            return [{"id": r['id'], "pitch": r['pn'], "day": r['day'], "start": hm(r['start_min']), "amount": r['amount']} for r in c.execute(sql, args).fetchall()]
        out = {"ok": 1, "role": "platform" if plat else "owner",
               "new": rows(base + "b.status in ('held','awaiting','confirmed') and b.created>?" + w + " order by b.id desc limit 30", (cut,) + pr),
               "awaiting": rows(base + "b.status='awaiting'" + w + " order by b.id desc limit 30", pr)}
        if plat:
            out["cancelled"] = rows(base + "b.status='cancelled' and b.cancelled_at>? order by b.id desc limit 30", (cut,))
            out["refunds"] = [{"id": r['id'], "booking": r['booking_id'], "amount": r['amount']} for r in c.execute("select id,booking_id,amount from refunds where status='pending' order by id desc limit 30").fetchall()]
        return js(out)
    def counts(self, c, own):
        w = " and p.owner_id=?" if own else ""; pr = (own,) if own else ()
        n = c.execute("select count(*) from bookings b join pitches p on p.id=b.pitch_id where b.status='awaiting'" + w, pr).fetchone()[0]
        d = {"/admin/queue": n}
        if own is None: d["/platform/refunds"] = c.execute("select count(*) from refunds where status='pending'").fetchone()[0]
        return d

    def loginform(self, msg="", note="", field="password"):
        return ('<div class="card auth-card"><div class="auth-head"><h2>تسجيل الدخول</h2>'
                '<p class="muted">دخول أدمن المنصة وأصحاب الملاعب من نفس الصفحة. هنوديك للوحتك على حسب حسابك.</p></div>'
                '%s%s%s'
                '<p class="auth-foot"><a href="/">رجوع للصفحة الرئيسية</a></p></div>') % (
            alert(E(note), "info") if note else "", alert(E(msg), "bad") if msg and not field else "",
            form("/login", fld("اسم المستخدم", '<input name="username" required autofocus autocomplete="username" dir="ltr" maxlength="64" placeholder="username">', "اللي أدمن المنصة عمله لك، بالإنجليزي.") +
                 fld("كلمة السر", '<input type="password" name="password" required autocomplete="current-password" maxlength="200">',
                     "لو نسيتها، كلّم أدمن المنصة عشان يعملك كلمة مؤقتة جديدة.", E(msg) if msg and field == "password" else "") +
                 '<button class="btn btn-block">تسجيل الدخول</button>'))
    def setupform(self, msg="", field=""):
        code = fld("كود الإعداد", '<input name="code" required dir="ltr" autocomplete="off">', "مطلوب لأن السيرفر مضبوط بكود إعداد.", E(msg) if field == "code" else "") if SETUP_CODE else ""
        return '<div class="card auth-card"><div class="auth-head"><h2>الإعداد الأول</h2><p class="muted">اعمل حساب أدمن المنصة. الصفحة دي بتشتغل مرة واحدة بس، وكلمة السر بتتخزن مشفّرة.</p></div>%s%s</div>' % (alert(E(msg), "bad") if msg and not field else "", form("/setup", code + fld("اسم المستخدم", '<input name="username" required dir="ltr" maxlength="30" autocomplete="username">', "3 إلى 30 حرف إنجليزي أو أرقام", E(msg) if field == "username" else "") + fld("كلمة السر", '<input type="password" name="password" required minlength="8" maxlength="128" autocomplete="new-password">', "8 حروف على الأقل، و4 حروف مختلفة على الأقل، ومش زي اسم المستخدم.", E(msg) if field == "password" else "") + fld("تأكيد كلمة السر", '<input type="password" name="confirm" required minlength="8" maxlength="128" autocomplete="new-password">', "", E(msg) if field == "confirm" else "") + '<button class="btn btn-block">إنشاء الحساب</button>'))
    def pwform(self, forced=False, msg="", ok=False, solo=False, field="current"):
        head = '<h2>تغيير كلمة السر</h2>' + ''.join((
            alert("لازم تغيّر كلمة السر المؤقتة قبل ما تكمل.", "warn") if forced else "",
            alert("الكلمة اللي معاك مؤقتة واتسلّمت لك في رسالة، عشان كده لازم تستبدلها بكلمة سر خاصة بيك.", "info") if forced else "",
            alert("تم تغيير كلمة السر، وإنت لسه داخل على حسابك.", "ok") if ok else "",
            alert("إنت الحساب الوحيد للمنصة. لو نسيت الكلمة دي مفيش استرجاع تلقائي ومحدش هيعرف يعمل كلمة جديدة غيرك، فاحفظها في مكان آمن.", "warn") if solo else "",
            alert(E(msg), "bad") if msg and not field else ""))
        return '<div class="card">' + head + form("/account/password",
            fld("كلمة السر المؤقتة الحالية" if forced else "كلمة السر الحالية", '<input type="password" name="current" required autocomplete="current-password" maxlength="200">',
                "اللي جاتلك من أدمن المنصة." if forced else "", E(msg) if msg and field == "current" else "") +
            fld("كلمة السر الجديدة", '<input type="password" name="new" required minlength="8" maxlength="128" autocomplete="new-password">',
                "8 حروف على الأقل، و4 حروف مختلفة على الأقل، ومش زي اسم المستخدم.", E(msg) if msg and field == "new" else "") +
            fld("تأكيد كلمة السر الجديدة", '<input type="password" name="confirm" required minlength="8" maxlength="128" autocomplete="new-password">',
                "اكتبها تاني بنفس الشكل.", E(msg) if msg and field == "confirm" else "") +
            '<button class="btn">%s</button>' % ("حفظ الكلمة والبدء" if forced else "حفظ كلمة السر الجديدة")) + '</div>'

    # ---------------------------------------------------------------- dashboard
    def agg(self, c, own, d1, d2):
        sq = "select count(*) n,coalesce(sum(paid_total),0) rev,coalesce(sum(platform_cut),0) pc,coalesce(sum(owner_cut),0) oc from bookings where status='confirmed' and day between ? and ?"
        pr = [str(d1), str(d2)]
        if own: sq += " and owner_id=?"; pr.append(own)
        return c.execute(sq, pr).fetchone()
    def g_dash(self, c, s, q, own, today):
        pl = own is None; w = " and p.owner_id=?" if own else ""; pr = (own,) if own else ()
        td = self.agg(c, own, today, today); ws = week_start(today); wk = self.agg(c, own, ws, ws + dt.timedelta(6))
        npit = c.execute("select count(*) from pitches p where active=1" + w, pr).fetchone()[0]
        nslots = sum(max((pitch_hours(p_, s)[1] - pitch_hours(p_, s)[0]) * 60 // max(pitch_slot(p_, s), 1), 0) for p_ in c.execute("select open_h,close_h,slot_min from pitches p where active=1" + w, pr))
        occ = c.execute("select count(*) from bookings b join pitches p on p.id=b.pitch_id where b.day=? and b.status in('confirmed','awaiting','held')" + w, (str(today),) + pr).fetchone()[0]
        aw = c.execute("select count(*) n,min(coalesce(b.submitted_at,b.created)) o from bookings b join pitches p on p.id=b.pitch_id where b.status='awaiting'" + w, pr).fetchone()
        stats = '<div class="stats">'
        stats += stat("حجوزات اليوم المؤكدة", td['n'], "%d بانتظار التأكيد" % aw['n'] if aw['n'] else "لا شيء معلّق", "", "calendar")
        stats += stat("إيراد اليوم" if pl else "حصتك اليوم", money(td['rev'] if pl else td['oc']), ("نصيب المنصة %s ج" % eg(td['pc'])) if pl else "من إجمالي %s ج" % eg(td['rev']), "", "wallet")
        stats += stat("الإشغال اليوم", "%d%%" % (100 * occ // nslots if nslots else 0), "%d من %d موعد" % (occ, nslots), "", "clock")
        stats += stat("هذا الأسبوع", money(wk['rev'] if pl else wk['oc']), "%d حجز%s" % (wk['n'], (" · نصيب المنصة %s ج" % eg(wk['pc'])) if pl else ""), "", "trend")
        stats += '</div>'
        # attention
        at = []
        def item(kind, icon, text, href="", label=""):
            at.append('<li><span class="ic ic-%s">%s</span><span class="tx">%s</span>%s</li>' % (kind, ic(icon), text, ('<a class="btn btn-ghost btn-sm" href="%s">%s</a>' % (href, label)) if href else ""))
        if aw['n']:
            m = int((now() - dt.datetime.fromisoformat(aw['o'])).total_seconds() // 60)
            item("warn", "inbox", "<b>%d</b> تحويل بانتظار التأكيد (الأقدم: %s)" % (aw['n'], "أقل من دقيقة" if m < 1 else ("%d دقيقة" % m) if m < 60 else ("%d ساعة" % (m // 60))), "/admin/queue", "افتح الطابور" if pl else "عرض")
        if pl:
            rf = c.execute("select count(*) n,coalesce(sum(amount),0) a from refunds where status='pending'").fetchone()
            if rf['n']: item("bad", "refund", "<b>%d</b> استرداد مستني التحويل بإجمالي <b>%s ج</b>" % (rf['n'], eg(rf['a'])), "/platform/refunds", "الاسترداد")
            un = c.execute("select count(distinct owner_id) n,coalesce(sum(owner_cut),0) a from bookings where status='confirmed' and settlement_id is null and day<=?", (str(today),)).fetchone()
            if un['a']: item("info", "wallet", "مستحقات لسه متسوّتش لـ <b>%d</b> مالك بإجمالي <b>%s ج</b>" % (un['n'], eg(un['a'])), "/platform", "التسوية")
            if not s['instapay_handle']: item("bad", "alert", "لم يتم إدخال عنوان InstaPay. العملاء مش هيعرفوا يحوّلوا لمين.", "/admin/settings", "الإعدادات")
        else:
            un = c.execute("select coalesce(sum(owner_cut),0) a from bookings where status='confirmed' and settlement_id is null and owner_id=?", (own,)).fetchone()
            if un['a']: item("info", "wallet", "مستحقاتك اللي لسه متسوّتش: <b>%s ج</b>" % eg(un['a']))
            dd = c.execute("select coalesce(sum(owner_cut),0) a from bookings where owner_id=? and status='cancelled' and settlement_id is not null and adj_settlement_id is null", (own,)).fetchone()
            if dd['a']: item("warn", "refund", "خصم معلّق <b>%s ج</b> هيتخصم من التسوية الجاية (حجز اتلغى بعد التسوية)" % eg(dd['a']))
            if not npit: item("info", "pitch", "لسه مفيش ملعب مفعّل على حسابك. أضفه من الإعدادات.", "/admin/settings", "الإعدادات")
        attn = '<div class="card"><h3>محتاج انتباهك</h3>%s</div>' % (('<ul class="attn">%s</ul>' % "".join(at)) if at else empty("check", "كل شيء تمام", "مفيش حاجة محتاجة تدخّل دلوقتي."))
        # onboarding
        onboard = ""
        if pl:
            no = c.execute("select count(*) from owners").fetchone()[0]; npa = c.execute("select count(*) from pitches").fetchone()[0]
            steps = [(no > 0, "أضف المالك", "اعمل حساب لمالك الملعب وسلّمه كلمة السر المؤقتة.", "/platform/owners", "إضافة مالك"),
                     (npa > 0, "أضف الملعب", "اكتب اسم الملعب وحجمه وأسعاره (ملعب الضياء مثلاً).", "/admin/settings", "إضافة ملعب"),
                     (bool(s['instapay_handle']), "اكتب رقم أو عنوان InstaPay", "ده اللي العملاء هيحوّلوا عليه.", "/admin/settings", "الإعدادات")]
            if not all(x[0] for x in steps):
                onboard = '<div class="card"><div class="card-h"><h3>ابدأ من هنا</h3><span class="muted small">%d من %d خطوات</span></div><ul class="steps">%s</ul></div>' % (
                    sum(1 for x in steps if x[0]), len(steps), "".join('<li class="%s"><span class="dot">%s</span><span class="tx"><b>%s</b><span class="muted small">%s</span></span>%s</li>' % ("done" if x[0] else "", ic("check") if x[0] else i + 1, x[1], x[2], "" if x[0] else '<a class="btn btn-sm" href="%s">%s</a>' % (x[3], x[4])) for i, x in enumerate(steps)))
        # chart
        days = [ws + dt.timedelta(i) for i in range(7)]; vals = []
        for d in days: a = self.agg(c, own, d, d); vals.append((a['rev'] if pl else a['oc']) // 100)
        mx = max(vals + [1]); bars = ""
        for i, d in enumerate(days):
            x = (6 - i) * 56 + 11; h = int(100 * vals[i] / mx) if vals[i] else 2
            bars += '<rect class="bar%s" x="%d" y="%d" width="34" height="%d" rx="4"/><text class="val" x="%d" y="%d">%s</text><text x="%d" y="148">%s</text>' % (" today" if d == today else "", x, 118 - h, h, x + 17, 112 - h, vals[i] if vals[i] else "", x + 17, dname(d))
        chart = '<div class="card"><h3>إيراد الأسبوع (جنيه)</h3><svg class="chart" viewBox="0 0 392 156" width="100%%" role="img" aria-label="إيراد الأسبوع">%s</svg></div>' % bars
        # today's schedule
        rows = c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.day=? and b.status in('confirmed','awaiting')" + w + " order by b.start_min,p.name", (str(today),) + pr).fetchall()
        sched = tbl(["الوقت", "الملعب", "العميل", "الحالة"], ['<tr><td class="num">%s</td><td>%s</td><td>%s<div class="muted small"><a class="ltr" href="tel:%s">%s</a></div></td><td>%s</td></tr>' % (hmx(r['start_min']), E(r['pn']), E(r['name']), E(r['phone']), E(r['phone']), badge(r['status'])) for r in rows],
                    empty("calendar", "مفيش حجوزات النهارده", "الحجوزات المؤكدة هتظهر هنا."))
        sched = '<div class="card"><div class="card-h"><h3>جدول اليوم</h3><a class="btn btn-ghost btn-sm" href="/admin/bookings">كل الحجوزات</a></div>%s</div>' % sched
        # period totals: same basis as the daily card above (confirmed bookings by booking day; owner_cut for owners, paid_total for the platform)
        we = ws + dt.timedelta(6)
        mo1 = today.replace(day=1); mo2 = (mo1 + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
        mo = self.agg(c, own, mo1, mo2)
        totals = ('<div class="card"><div class="card-h"><h3>الإجماليات</h3><span class="muted small">حجوزات مؤكدة حسب يوم الحجز</span></div>'
                  '<div class="stats in-card">%s%s</div></div>') % (
            stat("الأسبوع الحالي", money(wk['rev'] if pl else wk['oc']),
                 "من %s إلى %s · %d حجز مؤكد" % (dlabel(ws), dlabel(we), wk['n']), "", "trend"),
            stat("الشهر الحالي", money(mo['rev'] if pl else mo['oc']),
                 "%s %d · %d حجز مؤكد" % (MONTHS[mo1.month - 1], mo1.year, mo['n']), "", "calendar"))
        body = onboard + stats + totals + '<div class="cols"><div>%s%s</div><div>%s</div></div>' % (sched, chart, attn) + (db_diag_card() if pl else "")
        sub = "%s · %s" % (dname(today), today)
        return self.out(shell("لوحة التحكم", body, "/admin", "", sub))

    # ---------------------------------------------------------------- bookings of a day
    def g_bookings(self, c, s, q, own, today):
        d = to_day(q["day"]) if "day" in q else today; day = str(d); w = " and p.owner_id=?" if own else ""; pr = (day,) + ((own,) if own else ())
        rows = c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.day=?" + w + " order by b.start_min,p.name", pr).fetchall()
        conf = [r for r in rows if r['status'] == 'confirmed']; pl = own is None
        stats = '<div class="stats">%s%s%s</div>' % (stat("مؤكد", len(conf), "", "", "calendar"), stat("إجمالي المدفوع", money(sum(r['paid_total'] for r in conf)), "", "", "wallet"), stat("نصيب المنصة" if pl else "حصتك", money(sum((r['platform_cut'] if pl else r['owner_cut']) for r in conf)), "", "", "trend"))
        trs = []
        for r in rows:
            sh = (r['platform_cut'] if pl else r['owner_cut']) if r['status'] == 'confirmed' else None
            act = form("/admin/cancel", '<input type="hidden" name="id" value="%d"><input type="hidden" name="day" value="%s"><button class="btn btn-danger btn-sm">إلغاء + استرداد</button>' % (r['id'], day), "إلغاء الحجز واسترداد المبلغ كامل للعميل؟") if r['status'] == 'confirmed' else ""
            trs.append('<tr><td class="num"><a href="/admin/booking?id=%d">%s</a></td><td>%s</td><td>%s<div class="muted small"><a class="ltr" href="tel:%s">%s</a></div></td><td class="n">%s</td><td class="n">%s</td><td>%s</td><td>%s</td></tr>' % (
                r['id'], hmx(r['start_min']), E(r['pn']), E(r['name']), E(r['phone']), E(r['phone']), eg(r['paid_total']), eg(sh) if sh is not None else "", badge(r['status']), act))
        t = tbl(["الوقت", "الملعب", "العميل", "المبلغ", "نصيب المنصة" if pl else "حصتك", "الحالة", ""], trs, empty("calendar", "لا حجوزات في اليوم ده", "أول ما حد يحجز هتلاقيه هنا."))
        g = slots_html(c, day, s, own, False)
        body = daynav(day, "/admin/bookings") + stats + '<div class="card"><h3>الحجوزات</h3>%s</div>' % t + ('<div class="card"><div class="card-h"><h3>خريطة المواعيد</h3><span class="muted small">«قفل الميعاد» يقفل موعد فاضي، و«فتح الميعاد» يرجّعه.</span></div>%s</div>' % g if g else "")
        return self.out(shell("حجوزات اليوم", body, "/admin/bookings"))

    def g_queue(self, c, s, q, own, today):
        can = own is None; w = " and p.owner_id=?" if own else ""
        rows = c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.status='awaiting'" + w + " order by b.submitted_at", (own,) if own else ()).fetchall()
        out = "" if can else alert("تأكيد استلام التحويلات من المنصة فقط. دي الحجوزات المعلّقة بتاعتك للعلم.", "info")
        def wait(r):
            m = int((now() - dt.datetime.fromisoformat(r['submitted_at'] or r['created'])).total_seconds() // 60)
            return "%d دقيقة" % m if m < 60 else "%d ساعة %d دقيقة" % (m // 60, m % 60)
        for r in rows:
            quick = "".join(form("/admin/reject", '<input type="hidden" name="id" value="%d"><input type="hidden" name="reason" value="%s"><button class="btn btn-ghost btn-sm">%s</button>' % (r['id'], q_, q_)) for q_ in ("المبلغ ماوصلش", "المرجع غلط", "المبلغ ناقص"))
            btn = (form("/admin/confirm", '<input type="hidden" name="id" value="%d"><button class="btn btn-ok">تأكيد الاستلام</button>' % r['id']) +
                   form("/admin/reject", '<input type="hidden" name="id" value="%d"><div class="row"><input name="reason" placeholder="سبب آخر" required maxlength="100">' % r['id'] + '<button class="btn btn-danger btn-sm">رفض</button></div>') +
                   '<div class="quick-reject"><span class="muted small">رفض سريع</span>%s</div>' % quick) if can else ""
            btn += '<a class="btn btn-quiet btn-sm" href="/admin/booking?id=%d">التفاصيل</a>' % r['id']
            out += ('<div class="card qcard"><div class="card-h"><h3>%s ج <span class="muted small">· مستني من %s</span></h3>%s</div><dl class="qgrid"><div><dt>العميل</dt><dd>%s</dd></div><div><dt>الموبايل</dt><dd><a class="ltr" href="tel:%s">%s</a></dd></div>'
                    '<div><dt>مرجع التحويل المكتوب</dt><dd class="ltr">%s</dd></div><div><dt>ملاحظة</dt><dd>%s</dd></div><div><dt>الملعب والموعد</dt><dd>%s<br><span class="muted small">%s · %s</span></dd></div></dl>%s</div>') % (
                eg(r['paid_total']), wait(r), badge('awaiting'), E(r['name']), E(r['phone']), E(r['phone']), E(r['transfer_ref'] or ""), E(r['pay_note'] or "-"), E(r['pn']), when(r['day'], r['start_min']), ref(r['pay_ref']), ('<div class="row">%s</div>' % btn) if btn else "")
        if not rows: out += '<div class="card">%s</div>' % empty("check", "لا توجد تحويلات بانتظار التأكيد", "أي حجز العميل يرسل له مرجع تحويل هيظهر هنا.")
        else: out += '<datalist id="rs"><option value="المبلغ ماوصلش"><option value="المرجع غلط"><option value="المبلغ ناقص"></datalist><p class="muted small">اتأكد من وصول المبلغ في InstaPay قبل «تأكيد الاستلام». الرفض بيرجّع الموعد متاح ويظهر السبب للعميل. الأقدم فوق.</p>'
        return self.out(shell("طابور التأكيد", out, "/admin/queue", "", "%d حجز" % len(rows)))

    def g_booking(self, c, s, q, own, today):
        bid = to_int(q.get("id"), 1, 10 ** 9, "الحجز")
        b = c.execute("select b.*,p.name pn,p.owner_id po,o.name oname from bookings b join pitches p on p.id=b.pitch_id join owners o on o.id=p.owner_id where b.id=?", (bid,)).fetchone()
        if not b or (own and b['po'] != own):
            if b: audit(c, self.ip(), "idor_attempt", "booking %d" % bid, _tl.who)
            raise Bad("غير موجود.", 404)
        rf = c.execute("select * from refunds where booking_id=?", (bid,)).fetchone()
        kv = [("الملعب", E(b['pn'])), ("المالك", E(b['oname'])), ("الموعد", span_html(b['day'], b['start_min'], b['end_min'])), ("العميل", E(b['name'])), ("الموبايل", '<a class="ltr" href="tel:%s">%s</a>' % (E(b['phone']), E(b['phone']))), ("المرجع", '<span class="ltr">%s</span>' % E(b['pay_ref'])), ("الحالة", badge(b['status']))]
        if b['transfer_ref']: kv.append(("مرجع التحويل", '<span class="ltr">%s</span>' % E(b['transfer_ref'])))
        if b['reject_reason']: kv.append(("سبب الرفض", E(b['reject_reason'])))
        if rf: kv.append(("الاسترداد", "%s ج (%s)" % (eg(rf['amount']), "اتحوّل" if rf['status'] == 'done' else "مستني التحويل")))
        split = '<table><thead><tr><th>سعر الحجز</th><th>عمولة البوابة</th><th>نصيب المنصة</th><th>نصيب الملعب</th></tr></thead><tbody><tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr></tbody></table>' % tuple(eg(b[k]) + " ج" for k in ("paid_total", "gateway_fee", "platform_cut", "owner_cut"))
        act = ""
        if b['status'] == 'awaiting' and own is None:
            act = '<div class="card"><h3>إجراءات الحجز</h3><div class="row">%s%s</div></div>' % (
                form("/admin/confirm", '<input type="hidden" name="id" value="%d"><button class="btn btn-ok">تأكيد الاستلام</button>' % bid),
                form("/admin/reject", '<input type="hidden" name="id" value="%d"><div class="row"><input name="reason" placeholder="سبب الرفض" required maxlength="100">' % bid + '<button class="btn btn-danger">رفض</button></div>'))
        elif b['status'] == 'confirmed':
            act = '<div class="card"><h3>إجراءات الحجز</h3>%s</div>' % form("/admin/cancel", '<input type="hidden" name="id" value="%d"><input type="hidden" name="day" value="%s"><button class="btn btn-danger">إلغاء الحجز واسترداد المبلغ</button>' % (bid, b['day']), "إلغاء الحجز واسترداد المبلغ كامل للعميل؟")
        body = '<div class="card"><dl class="kv">%s</dl></div>%s<div class="card"><h3>التقسيم المالي</h3><div class="table-wrap">%s</div></div><a class="btn btn-ghost" href="/admin/bookings?day=%s">رجوع</a>' % ("".join("<dt>%s</dt><dd>%s</dd>" % x for x in kv), act, split, b['day'])
        return self.out(shell("حجز #%d" % bid, body, "/admin/bookings"))

    # ---------------------------------------------------------------- settings / owners
    def qr_items(self, c, own):
        base = self.link_base()
        items = [("platform", "احجز ملعبك أونلاين", "", base + "/")]
        ps = c.execute("select * from pitches where active=1 and price>0" + ("" if own is None else " and owner_id=?") + " order by id", () if own is None else (own,)).fetchall()
        for p in ps: items.append(("p%d" % p['id'], p['name'], p['size'], base + "/?pitch=%d#slots" % p['id']))
        return items

    def g_qr(self, c, s, q, own, today):
        own_ = own if isinstance(own, int) else None
        items = self.qr_items(c, own_); cards = ""
        for key, name, size, url in items:
            d, n = qr.svg_path(qr.encode(url))
            cards += ('<article class="qrcard"><svg class="qr-svg" viewBox="0 0 %d %d" role="img" aria-label="رمز QR لـ %s" shape-rendering="crispEdges">'
                      '<rect width="%d" height="%d" fill="#fff"/><path d="%s" fill="#000"/></svg>'
                      '<h3>%s</h3>%s<p class="qr-cta">امسح الكود واحجز ملعبك</p><p class="qr-brand">يلا حجز · احجز .. العب .. استمتع</p>'
                      '<span class="qr-url ltr">%s</span><div class="qr-actions"><a class="btn btn-sm" href="/admin/qr.png?k=%s">تحميل PNG</a>'
                      '<a class="btn btn-ghost btn-sm" href="/admin/qr.svg?k=%s">تحميل SVG</a>'
                      '<button type="button" class="btn btn-ghost btn-sm" data-print>طباعة</button></div></article>') % (
                n, n, E(name), n, n, d, E(name), ('<span class="muted small">%s</span>' % E(size)) if size else "", E(url), key, key)
        intro = ('<div class="card qr-intro"><p>اطبع الكارت وعلّقه عند الملعب. العميل يفتح كاميرا الموبايل ويمسح الكود فيوصل مباشرة لصفحة الحجز. '
                 'كارت المنصة بيفتح الصفحة الرئيسية، وكارت كل ملعب بيفتح مواعيد الملعب ده بس.</p></div>')
        if len(items) == 1: intro += '<div class="card qr-hint"><p class="muted">كروت الملاعب هتظهر هنا أول ما تضيف ملعب وتفعّله.</p></div>'
        return self.out(shell("رموز QR", intro + '<div class="qrgrid">%s</div>' % cards, "/admin/qr"))

    def g_qrfile(self, c, s, q, own, today):
        own_ = own if isinstance(own, int) else None
        k = q.get("k", ""); hit = [i for i in self.qr_items(c, own_) if i[0] == k]
        if not hit:
            if k.startswith("p") and k[1:].isdigit(): raise Bad("غير موجود.", 404, "idor_attempt", "qr " + k)
            raise Bad("غير موجود.", 404)
        m = qr.encode(hit[0][3])
        if self.path.split("?")[0].endswith(".svg"): data, ct, ext = qr.svg_file(m), "image/svg+xml", "svg"
        else: data, ct, ext = qr.png(m, 12, 4), "image/png", "png"
        self.xh = [("Content-Disposition", 'attachment; filename="malaeb-%s-qr.%s"' % ("platform" if k == "platform" else "pitch-" + k[1:], ext))]
        return self.out(data, 200, None, ct, "private, no-store")

    def g_settings(self, c, s, q, own, today):
        pl = own is None; ps = c.execute("select p.*,o.name oname from pitches p join owners o on o.id=p.owner_id" + ("" if pl else " where p.owner_id=?") + " order by p.id", () if pl else (own,)).fetchall()
        ow = c.execute("select * from owners order by id").fetchall(); out = ""; first = (not pl) and not ps
        if q.get("saved"):
            out += alert("تم حفظ الملعب. ظاهر دلوقتي على الصفحة الرئيسية.", "ok") if q.get("new", "").isdigit() else alert("تم الحفظ.", "ok")
            if q.get("new", "").isdigit():
                out += ('<div class="card flat"><div class="row"><b>شوفه بنفسك</b><a class="btn btn-sm" href="/#pitches">الصفحة الرئيسية</a></div>'
                        '<p class="muted small">الملعب ظاهر للعملاء في قسم «ملاعبنا» على الصفحة الرئيسية، والحجز بقى مفتوح على مواعيده.</p></div>')
        if first:
            out += ('<div class="card"><h2>أضف ملعبك</h2><p class="muted">دي أول خطوة. اكتب اسم الملعب وحجمه وسعره ومواعيده، وبعد ما تحفظ هيظهر على الصفحة الرئيسية والعملاء يقدروا يحجزوا. تقدر تعدّل أي حاجة بعدين من نفس الصفحة.</p>'
                    '<ol class="mini-steps"><li class="on">أضف ملعبك</li><li>الأسعار والمواعيد</li><li>استقبل الحجوزات</li></ol></div>')
        if pl:
            def num(n, lo, hi, v, extra=""): return '<input type="number" name="%s" value="%s" min="%d" max="%d" required %s>' % (n, v, lo, hi, extra)
            out += '<div class="card"><h3>إعدادات المنصة</h3>' + form("/admin/hours",
                '<div class="grid2">' + fld("ساعة الفتح (الافتراضية للملاعب الجديدة)", '<select name="open_h">%s</select>' % hour_opts(s['open_h'], 0, 23), "كل ملعب ليه مواعيده الخاصة، دي بس القيمة المقترحة عند إضافة ملعب.") + fld("ساعة الإغلاق (الافتراضية للملاعب الجديدة)", '<select name="close_h">%s</select>' % hour_opts(s['close_h'], 1, 27), "ممكن تقفل لحد 3 الفجر اليوم التالي.")
                + fld("مدة الحجز الافتراضية للملاعب الجديدة (دقيقة)", '<select name="slot_min">%s</select>' % "".join('<option %s>%d</option>' % ('selected' if s['slot_min'] == v else '', v) for v in (30, 60, 90, 120)))
                + fld("السعر المسائي من الساعة", '<select name="evening_from">%s</select>' % hour_opts(s['evening_from'], 0, 23, "بدون سعر مسائي"), "أي موعد يبدأ من الساعة دي (وبعد منتصف الليل كمان) بيتحسب بسعر المساء.")
                + fld("مهلة الدفع (دقيقة)", num("hold_min", 1, 240, s['hold_min']), "المدة اللي الموعد بيفضل محجوز فيها للعميل عشان يحوّل ويكتب المرجع. بعد إرسال المرجع الموعد بيفضل محجوز لحد ما يتأكد أو يترفض.")
                + fld("مهلة الاسترداد (ساعات قبل الموعد)", num("refund_hours", 0, 72, s['refund_hours']), "لو العميل لغى قبل بداية الحجز بالمدة دي أو أكتر، بياخد فلوسه كاملة. بعدها الموعد بيرجع متاح من غير استرداد. لو المالك أو المنصة هي اللي لغت، الاسترداد دايماً كامل.")
                + fld("عمولة المنصة لكل حجز (ج)", num("platform_fee", 0, 10000, s['platform_fee']), "مبلغ ثابت. ممكن تغيّره لملعب معيّن من جدول الملاعب تحت.")
                + fld("خروج المالك التلقائي (دقيقة بدون نشاط)", num("idle_owner_min", 1, 240, s['idle_owner_min']), "لو جلسة المالك ساكتة بالمدة دي (مفيش أي طلب)، بتنتهي وبيتحوّل لصفحة الدخول. التحذير بيظهر قبلها بدقيقة.")
                + fld("خروج أدمن المنصة التلقائي (دقيقة بدون نشاط)", num("idle_admin_min", 1, 120, s['idle_admin_min']), "نفس القاعدة لجلسة أدمن المنصة، وأقصر لأن صلاحياته أعلى.")
                + fld("رقم أو عنوان InstaPay", '<input name="instapay_handle" value="%s" maxlength="40" dir="ltr">' % E(s['instapay_handle']), "اللي بيظهر للعملاء للتحويل.")
                + fld("تعليمات الدفع (اختياري)", '<input name="instapay_note" value="%s" maxlength="200">' % E(s['instapay_note'])) + '</div><p class="muted small">تأكيد استلام التحويلات من المنصة فقط.</p><button class="btn">حفظ الإعدادات</button>') + '</div>'
        else:
            out += '<div class="card"><h3>إعدادات المنصة (للعلم)</h3><p class="muted">مدة الحجز %d دقيقة، السعر المسائي من %s. عمولة المنصة الافتراضية %d جنيه لكل حجز. مواعيد العمل وأسعار كل ملعب بتحددها أنت من النماذج تحت.</p></div>' % (s['slot_min'], hour_label(s['evening_from']) if s['evening_from'] < 24 else "غير مفعّل", s['platform_fee'])
        forms = ""
        for p in ps:
            fo = fld("عمولة المنصة (ج)", '<input type="number" name="fee_override" value="%s" min="0" max="10000" placeholder="الافتراضي %d">' % ("" if p['fee_override'] is None else p['fee_override'], s['platform_fee']), "فاضي = الافتراضي") if pl else ""
            forms += '<div class="card flat">%s</div>' % form("/admin/pitch", '<input type="hidden" name="id" value="%d"><div class="card-h"><h3>%s</h3><span class="muted small">%s</span></div><div class="pform">%s%s%s%s%s</div><div class="row">%s<button class="btn btn-ghost btn-sm">حفظ</button></div>' % (
                p['id'], E(p['name']), E(p['oname']) if pl else "", fld("الاسم", '<input name="name" value="%s" maxlength="40" required>' % E(p['name'])), fld("الحجم", '<input name="size" value="%s" maxlength="20">' % E(p['size'])),
                fld("السعر العادي (ج)", '<input type="number" name="price" value="%d" min="0" max="100000" required>' % p['price']), fld("سعر المساء (ج)", '<input type="number" name="evening_price" value="%d" min="0" max="100000">' % p['evening_price']) + fo, fld("بيفتح من", '<select name="open_h">%s</select>' % hour_opts(pitch_hours(p, s)[0], 0, 23)) + fld("بيقفل عند", '<select name="close_h">%s</select>' % hour_opts(pitch_hours(p, s)[1], 1, 27)) + fld("مدة الحجز (دقيقة)", '<select name="slot_min">%s</select>' % "".join('<option %s>%d</option>' % ('selected' if v == pitch_slot(p, s) else '', v) for v in (30, 60, 90, 120))),
                '<label class="row"><input type="checkbox" name="active" %s> يعمل (ظاهر للحجز)</label>' % ('checked' if p['active'] else "")))
        if not ps: forms = empty("pitch", "لسه مفيش ملاعب", "أضف الملعب من النموذج تحت وحدد السعر والحجم.")
        if pl and not ow: add = '<div class="card">%s</div>' % empty("users", "أضف المالك الأول", "كل ملعب لازم يتبع مالك.", '<a class="btn" href="/platform/owners">إضافة مالك</a>')
        else:
            sel = fld("المالك", '<select name="owner_id">%s</select>' % "".join('<option value="%d">%s</option>' % (o['id'], E(o['name'])) for o in ow)) if pl else ""
            hrs_new = fld("بيفتح من", '<select name="open_h">%s</select>' % hour_opts(s['open_h'], 0, 23)) + fld("بيقفل عند", '<select name="close_h">%s</select>' % hour_opts(s['close_h'], 1, 27)) + fld("مدة الحجز (دقيقة)", '<select name="slot_min">%s</select>' % "".join('<option %s>%d</option>' % ('selected' if v == s['slot_min'] else '', v) for v in (30, 60, 90, 120)))
            add = '<div class="card"><h3>%s</h3>%s</div>' % ("أضف ملعبك" if first else "إضافة ملعب", form("/admin/pitch", '<div class="pform">%s%s%s%s%s%s</div><input type="hidden" name="active" value="on"><button class="btn%s">%s</button>' % (sel, fld("الاسم", '<input name="name" maxlength="40" required>'), fld("الحجم", '<input name="size" maxlength="20" placeholder="خماسي / سباعي">'), fld("السعر العادي (ج)", '<input type="number" name="price" min="1" max="100000" required>'), fld("سعر المساء (ج)", '<input type="number" name="evening_price" min="0" max="100000">'), hrs_new, " btn-ghost" if pl else "", "أضف الملعب" if first else "إضافة الملعب")))
        out += add if first else '<div class="card"><h3>الملاعب</h3>%s</div>%s' % (forms, add)
        return self.out(shell("الإعدادات" if pl else "ملاعبي وأسعارها", out, "/admin/settings"))

    def g_owners(self, c, s, q, own, today):
        ow = c.execute("select * from owners order by id").fetchall(); trs = []
        for o in ow:
            u = c.execute("select * from users where owner_id=?", (o['id'],)).fetchone(); np_ = c.execute("select count(*) from pitches where owner_id=?", (o['id'],)).fetchone()[0]
            if u: acc = '<span class="ltr">%s</span> %s' % (E(u['username']), '<span class="badge b-warn">لم يغيّر الكلمة المؤقتة</span>' if u['must_change'] else '<span class="badge b-ok">مفعّل</span>'); act = form("/platform/resetpw", '<input type="hidden" name="owner_id" value="%d"><button class="btn btn-ghost btn-sm">كلمة مؤقتة جديدة</button>' % o['id'], "إنشاء كلمة مؤقتة جديدة؟ الكلمة الحالية هتتبطل والمالك هيخرج من كل الأجهزة.")
            else: acc = '<span class="muted">بدون حساب</span>'; act = form("/platform/ownerlogin", '<input type="hidden" name="owner_id" value="%d"><div class="row"><input name="username" placeholder="اسم مستخدم" required pattern="[A-Za-z0-9._-]{3,30}" dir="ltr"><button class="btn btn-sm">إنشاء حساب</button></div>' % o['id'])
            trs.append("<tr><td><b>%s</b></td><td>%d</td><td>%s</td><td>%s</td></tr>" % (E(o['name']), np_, acc, act))
        t = tbl(["المالك", "الملاعب", "حساب الدخول", ""], trs, empty("users", "لسه مفيش مالكين", "أضف مالك الملعب من النموذج تحت. هيتعمل له حساب بكلمة مؤقتة تظهر مرة واحدة."))
        add = form("/platform/owner", '<div class="pform">%s%s</div><button class="btn">إضافة وإنشاء كلمة مؤقتة</button>' % (fld("اسم المالك", '<input name="name" required maxlength="50">'), fld("اسم المستخدم (إنجليزي)", '<input name="username" required pattern="[A-Za-z0-9._-]{3,30}" maxlength="30" dir="ltr">', "3 إلى 30 حرف إنجليزي أو أرقام")))
        me = ('<div class="card"><h3>حسابك على المنصة</h3><p>اسم المستخدم: <b class="ltr">%s</b></p>%s'
              '<p class="muted small">كلمة سرك بتتغير من صفحة حسابك. حساب المنصة منفصل عن حسابات الملاك، ومفيش أي صفحة بتمسح حساب أو بتقفله.</p>'
              '<a class="btn btn-ghost btn-sm" href="/account/password">تغيير كلمة السر</a></div>') % (
            E(self.user['username']),
            alert("إنت الحساب الوحيد للمنصة. لو نسيت الكلمة دي مفيش طريق تلقائي لاسترجاعها، فاحفظها في مكان آمن.", "warn") if c.execute("select count(*) from users where role='platform'").fetchone()[0] == 1 else "")
        return self.out(shell("المالكون", me + '<div class="card">%s</div><div class="card"><h3>مالك جديد</h3>%s</div>' % (t, add), "/platform/owners"))

    # ---------------------------------------------------------------- refunds / settlement / audit
    def g_refunds(self, c, s, q, own, today):
        rs = c.execute("select r.*,b.pay_ref,b.name,b.phone,b.day,b.start_min,p.name pn from refunds r join bookings b on b.id=r.booking_id join pitches p on p.id=b.pitch_id order by (r.status='done'),r.id desc").fetchall()
        pend = [r for r in rs if r['status'] != 'done']; trs = []
        for r in rs:
            st = '<span class="badge b-ok">اتحوّل %s</span>' % E((r['done_at'] or "")[:16]) if r['status'] == 'done' else '<span class="badge b-warn">مستني التحويل</span>'
            trs.append('<tr><td class="n num">%s</td><td>%s</td><td class="ltr">%s</td><td>%s<div class="muted small">%s · %s</div></td><td>%s</td><td class="nowrap">%s</td><td>%s</td><td>%s</td></tr>' % (
                eg(r['amount']), E(r['name']), E(r['phone']), ref(r['pay_ref']), E(r['pn']), when(r['day'], r['start_min']), E(r['reason']), dtime(r['created']), st,
                "" if r['status'] == 'done' else form("/platform/refund/done", '<input type="hidden" name="id" value="%d"><button class="btn btn-ok btn-sm">تم التحويل</button>' % r['id'])))
        stats = '<div class="stats">%s%s</div>' % (stat("مستني التحويل", money(sum(r['amount'] for r in pend)), "%d عملية" % len(pend), "t-warn" if pend else "", "refund"), stat("اتحوّل", money(sum(r['amount'] for r in rs if r['status'] == 'done')), "%d عملية" % (len(rs) - len(pend)), "", "check"))
        t = tbl(["المبلغ", "العميل", "الموبايل", "الحجز", "السبب", "التاريخ", "الحالة", ""], trs, empty("refund", "لا توجد عمليات استرداد", "أي إلغاء بيستحق استرداد هيظهر هنا."))
        return self.out(shell("الاسترداد", stats + '<div class="card">%s<p class="muted small">التحويل بيتم يدوي من InstaPay على رقم العميل. البرنامج مبيحرّكش فلوس، والزرار بيسجّل إنك حوّلت.</p></div>' % t, "/platform/refunds"))

    def g_settle(self, c, s, q, own, today):
        d = to_day(q["day"]) if "day" in q else today; day = str(d); ow = c.execute("select * from owners order by id").fetchall(); trs = []
        for o in ow:
            r = c.execute("select count(*) n,coalesce(sum(paid_total),0) a,coalesce(sum(platform_cut),0) pc,coalesce(sum(owner_cut),0) oc,coalesce(sum(case when settlement_id is null then owner_cut end),0) un,coalesce(sum(settlement_id is null),0) nu from bookings where owner_id=? and status='confirmed' and day=?", (o['id'], day)).fetchone()
            dd = c.execute("select coalesce(sum(owner_cut),0) d,count(*) n from bookings where owner_id=? and status='cancelled' and settlement_id is not null and adj_settlement_id is null", (o['id'],)).fetchone()
            tr = c.execute("select coalesce(sum(owed),0) from settlements where owner_id=? and period_start=?", (o['id'], day)).fetchone()[0]
            act = form("/platform/settle", '<input type="hidden" name="owner_id" value="%d"><input type="hidden" name="day" value="%s"><button class="btn btn-sm">تم تحويل مستحقات اليوم</button>' % (o['id'], day), "تسجيل تحويل مستحقات اليوم للمالك؟") if (r['nu'] or dd['n']) else ""
            trs.append('<tr><td><b>%s</b></td><td>%d</td><td class="n">%s</td><td class="n">%s</td><td class="n">%s</td><td class="n">%s</td><td class="n">%s</td><td class="n"><b>%s</b></td><td>%s</td></tr>' % (
                E(o['name']), r['n'], eg(r['a']), eg(r['pc']), eg(r['oc']), neg(dd['d']) if dd['d'] else "0", eg(tr), (eg(r['un'] - dd['d']) if r['un'] - dd['d'] >= 0 else neg(dd['d'] - r['un'])), act))
        t = tbl(["المالك", "حجوزات مؤكدة", "المدفوع", "نصيب المنصة", "مستحق للمالك", "خصم معلّق", "اتحوّل فعلاً لليوم ده", "الصافي المستحق", ""], trs, empty("users", "لسه مفيش مالكين", "أضف المالك الأول وهتظهر التسوية هنا.", '<a class="btn" href="/platform/owners">إضافة مالك</a>'))
        dlist = c.execute("select b.*,p.name pn,o.name oname from bookings b join pitches p on p.id=b.pitch_id join owners o on o.id=b.owner_id where b.status='cancelled' and b.settlement_id is not null and b.adj_settlement_id is null").fetchall()
        dts = "" if not dlist else '<div class="card"><h3>خصومات معلّقة على المالكين</h3><p class="muted small">حجوزات اتسوّت وبعدين اتلغت. بتتخصم تلقائي من التسوية الجاية للمالك.</p>%s</div>' % tbl(["المالك", "الحجز", "العميل", "الخصم (نصيب المالك)"], ['<tr><td>%s</td><td>%s · %s</td><td>%s</td><td class="n">%s</td></tr>' % (E(x['oname']), ref(x['pay_ref']), when(x['day'], x['start_min']), E(x['name']), neg(x['owner_cut'])) for x in dlist])
        ss = c.execute("select s.*,o.name oname from settlements s join owners o on o.id=s.owner_id order by s.id desc limit 30").fetchall()
        st = tbl(["المالك", "اليوم", "مستحق اليوم", "خصومات", "الصافي", "تم التحويل"], ['<tr><td>%s</td><td>%s</td><td class="n">%s</td><td class="n">%s</td><td class="n"><b>%s</b></td><td>%s</td></tr>' % (E(x['oname']), dl(x['period_start']), eg(x['gross'] if x['gross'] is not None else x['owed']), neg(x['deductions']) if x['deductions'] else "0", eg(x['owed']) if x['owed'] >= 0 else neg(-x['owed']), dl(E((x['paid_at'] or "")[:16]))) for x in ss], '<p class="muted">لا توجد تحويلات مسجّلة بعد.</p>')
        body = daynav(day, "/platform") + '<div class="card">%s<p class="muted small">المستحق = الحجوزات المؤكدة (بعد تأكيد استلام التحويل) في اليوم ده. الحجز الملغي أو المسترد مبيتحسبش. لو اتلغى بعد ما اتسوّى، نصيب المالك منه بيتخصم من التسوية الجاية. الزرار بيسجّل إنك حوّلت للمالك، مفيش تحويل فعلي من البرنامج.</p></div>%s<div class="card"><h3>التحويلات المسجّلة</h3>%s</div>' % (t, dts, st)
        return self.out(shell("التسوية مع الملاعب", body, "/platform"))

    def g_audit(self, c, s, q, own, today):
        rows = c.execute("select * from audit order by id desc limit 200").fetchall()
        t = tbl(["الوقت", "الحدث", "التفاصيل", "المستخدم", "IP"], ['<tr><td class="nowrap">%s</td><td><span class="badge b-warn">%s</span></td><td class="small">%s</td><td>%s</td><td class="ltr small">%s</td></tr>' % (dtime(r['ts'], secs=True), E(r['event']), E(r['detail']), E(r['username'] or ""), E(r['ip'])) for r in rows], empty("shield", "لا توجد أحداث", "أي طلب مرفوض أو محاولة غير مصرّح بها هتتسجّل هنا."))
        return self.out(shell("سجل الأمان", '<div class="card">%s<p class="muted small">آخر 200 حدث: طلبات اترفضت (بيانات متلاعب بيها، CSRF، محاولات وصول لحجز مش بتاعها، إلخ). القيم الحساسة مش بتتسجّل.</p></div>' % t, "/platform/audit"))

    # ============================================================ POST
    def post(self, c, path, f, who):
        s = S(c); own = who if isinstance(who, int) else None; ip = self.ip()
        if path == "/login": return self.p_login(c, f, ip)
        if path == "/admin/block": return self.p_block(c, f, who)
        if path == "/setup": return self.p_setup(c, f, ip)
        if path == "/logout":
            if self.user: c.execute("update users set pw_ver=pw_ver+1 where id=?", (self.user['id'],))  # kills this session server-side
            self.cookies_out.append("s=; Max-Age=0" + cookie_attrs())
            return self.out(b"", 303, "/login?out=1")
        if path == "/hold": return self.p_hold(c, s, f, ip)
        if path == "/pay/submit": return self.p_submit(c, s, f, ip)
        if path == "/cancel/confirm": return self.p_cancel(c, s, f)
        if who is None: return self.out(b"", 303, "/login")
        if path == "/account/password": return self.p_pw(c, f)
        if path.startswith("/platform") and who != "platform": raise Bad("غير موجود.", 404, "idor_attempt", "platform POST " + path)
        if path in ("/admin/confirm", "/admin/reject"):
            self.need_platform(who); bid = to_int(f.get("id"), 1, 10 ** 9, "الحجز")
            c.execute("begin immediate")
            b = c.execute("select * from bookings where id=?", (bid,)).fetchone()
            if not b or b['status'] != 'awaiting': c.execute("rollback"); raise Bad("الحجز مش بانتظار التأكيد.", 409, "state_conflict", "%s booking %d" % (path, bid))
            if path == "/admin/confirm":
                c.execute("update bookings set status='confirmed',confirmed_by='platform',confirmed_at=? where id=?", (str(now()), bid))
                audit(c, ip, "booking_confirmed", "booking %d · %s ج" % (bid, eg(b['paid_total'])), _tl.who)
            else:
                r = safe_text(f.get("reason", ""), 100, 2)
                if r is None: c.execute("rollback"); raise Bad("سبب الرفض مطلوب (2 إلى 100 حرف).", 400, "invalid_input", "reason")
                c.execute("update bookings set status='rejected',reject_reason=? where id=?", (r, bid))
                audit(c, ip, "booking_rejected", "booking %d" % bid, _tl.who)
            c.execute("commit"); return self.out(b"", 303, "/admin/queue")
        if path == "/admin/cancel":  # owner / platform cancels a confirmed booking: always a full refund
            bid = to_int(f.get("id"), 1, 10 ** 9, "الحجز"); day = str(to_day(f.get("day", "")))
            c.execute("begin immediate")
            b = c.execute("select b.*,p.owner_id po from bookings b join pitches p on p.id=b.pitch_id where b.id=?", (bid,)).fetchone()
            if not b or (own and b['po'] != own):
                c.execute("rollback"); raise Bad("غير موجود.", 404, "idor_attempt", "cancel booking %d" % bid)
            if b['status'] == 'confirmed':
                c.execute("update bookings set status='cancelled',cancelled_by=?,cancelled_at=? where id=?", ("platform" if own is None else "owner:%d" % own, str(now()), bid))
                c.execute("insert into refunds(booking_id,amount,reason,created) values(?,?,?,?)", (bid, b['paid_total'], "إلغاء من " + ("المنصة" if own is None else "المالك") + " (استرداد كامل)", str(now())))
                audit(c, ip, "booking_cancelled_refund", "booking %d · %s ج" % (bid, eg(b['paid_total'])), _tl.who)
            c.execute("commit"); return self.out(b"", 303, "/admin/bookings?day=" + day)
        if path == "/admin/hours": return self.p_hours(c, f, who)
        if path == "/admin/pitch": return self.p_pitch(c, s, f, own)
        if path == "/platform/owner": return self.p_owner(c, f, ip)
        if path == "/platform/ownerlogin":
            oid = to_int(f.get("owner_id"), 1, 10 ** 9, "المالك")
            if not c.execute("select 1 from owners where id=?", (oid,)).fetchone(): raise Bad("غير موجود.", 404, "invalid_input", "owner")
            if c.execute("select 1 from users where owner_id=?", (oid,)).fetchone(): raise Bad("المالك ده عنده حساب بالفعل.", 409)
            return self.out(b"", 303, "/platform/temppw?t=" + self.new_login(c, oid, f.get("username", ""), ip))
        if path == "/platform/resetpw":
            u = c.execute("select * from users where owner_id=?", (to_int(f.get("owner_id"), 1, 10 ** 9, "المالك"),)).fetchone()
            if not u: raise Bad("مفيش حساب للمالك ده.", 404)
            pw = temp_pw(); sl, h = mk_hash(pw)
            c.execute("update users set salt=?,hash=?,must_change=1,pw_ver=pw_ver+1 where id=?", (sl, h, u['id'])); c.execute("delete from attempts where username=?", (u['username'],))
            audit(c, ip, "owner_password_reset", u['username'], _tl.who)
            return self.out(b"", 303, "/platform/temppw?t=" + temp_put(u['username'], pw, "أدمن المنصة" if u['role'] == 'platform' else "مالك ملعب"))
        if path == "/platform/refund/done":
            rid = to_int(f.get("id"), 1, 10 ** 9, "الاسترداد")
            cur = c.execute("update refunds set status='done',done_at=? where id=? and status='pending'", (str(now()), rid))
            if cur.rowcount: audit(c, ip, "refund_paid", "refund %d" % rid, _tl.who)
            return self.out(b"", 303, "/platform/refunds")
        if path == "/platform/settle": return self.p_settle(c, f)
        raise Bad("غير موجود.", 404)

    def tempcard(self, username, pw, role_label="مالك ملعب"):
        return ('<div class="card"><h2>كلمة السر المؤقتة</h2>'
                '<p class="muted">حساب %s. ابعت البيانات دي لصاحبه على واتساب أو أي طريقة خاصة، وبلاش تكتبها في مكان عام.</p>'
                '<div class="cred"><span class="cred-k">اسم المستخدم</span><span class="cred-v"><span class="temp">%s</span>'
                '<button type="button" class="btn btn-ghost btn-sm" data-copy="%s">نسخ</button></span></div>'
                '<div class="cred"><span class="cred-k">كلمة السر المؤقتة</span><span class="cred-v"><span class="temp big">%s</span>'
                '<button type="button" class="btn btn-sm" data-copy="%s">نسخ</button></span></div>'
                '%s<p class="muted small">الكلمة دي بتظهر هنا مرة واحدة، وبتتشال من الشاشة بعد 10 دقايق. لو قفلت الصفحة قبل ما تاخدها، اعمل كلمة مؤقتة جديدة من صفحة المالكون، والكلمة القديمة هتتبطل.</p>'
                '<a class="btn btn-ghost" href="/platform/owners">رجوع للمالكون</a></div>') % (
            E(role_label), E(username), E(username), E(pw), E(pw),
            alert("هيتطلب منه يغيّرها أول ما يدخل، ومش هيكمل بيها.", "warn"))

    def g_temppw(self, c, q):
        tok = (q.get("t") or "").strip()
        v = TEMP_PW.get(tok) if TOKEN_RE.fullmatch(tok or "") else None
        if v is None or v[3] < time.time():
            return self.out(shell("كلمة سر مؤقتة", '<div class="card"><h2>الصفحة دي اتقفلت</h2><p class="muted">كلمة السر المؤقتة بتظهر مرة واحدة وبعد 10 دقايق بتتشال من الشاشة. اعمل كلمة مؤقتة جديدة من صفحة المالكون.</p><a class="btn" href="/platform/owners">المالكون</a></div>', "/platform/owners"), 410)
        return self.out(shell("كلمة سر مؤقتة", self.tempcard(*v[:3]), "/platform/owners"))
    def new_login(self, c, oid, un, ip=""):
        un = (un or "").strip().lower()
        if not USER_RE.fullmatch(un): raise Bad("اسم المستخدم 3 إلى 30 حرف إنجليزي/أرقام.", 400, "invalid_input", "username")
        pw = temp_pw(); sl, h = mk_hash(pw)
        try: c.execute("insert into users(username,role,owner_id,salt,hash,must_change,created) values(?,'owner',?,?,?,1,?)", (un, oid, sl, h, str(now())))
        except sqlite3.IntegrityError: raise Bad("اسم المستخدم مستخدم قبل كده.", 409)
        audit(c, ip, "owner_account_created", un, _tl.who)
        return temp_put(un, pw, "مالك ملعب")

    def p_login(self, c, f, ip):
        if not rate_ok("login:" + ip, 20, 600): raise Bad("محاولات دخول كتير من نفس الجهاز. جرّب بعد شوية.", 429, "login_ip_limit")
        un = f.get("username", "").strip().lower()[:64]; pw = f.get("password", "")[:200]
        LOCKMSG = "محاولات دخول غلط كتير. جرّب تاني بعد 10 دقايق."; BAD = "اسم المستخدم أو كلمة السر غير صحيحة."
        c.execute("delete from attempts where last<?", (str(now() - dt.timedelta(days=1)),))
        a = c.execute("select * from attempts where username=?", (un,)).fetchone()
        if a and a['locked_until'] and a['locked_until'] > str(now()):
            check_pw(None, pw); return self.out(public(self.loginform(LOCKMSG, field=None), "دخول", "auth"), 429)
        u = c.execute("select * from users where username=?", (un,)).fetchone()
        if check_pw(u, pw):
            c.execute("delete from attempts where username=?", (un,)); self.cookies_out.append(session_cookie(u))
            return self.out(b"", 303, self.dest(c, u))
        fails = (a['fails'] if a else 0) + 1; lock = None
        if fails >= MAX_FAILS: lock = str(now() + dt.timedelta(minutes=LOCK_MIN)); fails = 0; audit(c, ip, "account_locked", un)
        c.execute("insert into attempts(username,fails,locked_until,last) values(?,?,?,?) on conflict(username) do update set fails=?,locked_until=?,last=?", (un, fails, lock, str(now()), fails, lock, str(now())))
        return self.out(public(self.loginform(LOCKMSG if lock else BAD, field=None if lock else "password"), "دخول", "auth"), 429 if lock else 401)

    def p_setup(self, c, f, ip):
        if not rate_ok("setup:" + ip, 10, 600): raise Bad("محاولات كتير.", 429)
        un = f.get("username", "").strip().lower(); pw = f.get("password", ""); fail = None; ffield = ""
        if SETUP_CODE and not hmac.compare_digest(f.get("code", ""), SETUP_CODE): audit(c, ip, "setup_bad_code"); fail = "كود الإعداد غلط."; ffield = "code"
        elif not USER_RE.fullmatch(un): fail = "اسم المستخدم 3 إلى 30 حرف إنجليزي/أرقام."; ffield = "username"
        elif pw != f.get("confirm"): fail = "كلمة السر وتأكيدها مش متطابقين."; ffield = "confirm"
        else: fail = pw_problem(pw, un); ffield = "password"
        if fail: return self.out(public(self.setupform(fail, ffield), "الإعداد الأول", "auth"), 400)
        c.execute("begin immediate")
        if c.execute("select 1 from users where role='platform'").fetchone(): c.execute("rollback"); raise Bad("الإعداد الأول اتعمل قبل كده.", 403, "setup_repeat")
        sl, h = mk_hash(pw); cur = c.execute("insert into users(username,role,salt,hash,must_change,created) values(?,'platform',?,?,0,?)", (un, sl, h, str(now()))); c.execute("commit")
        self.cookies_out.append(session_cookie(c.execute("select * from users where id=?", (cur.lastrowid,)).fetchone())); audit(c, ip, "platform_setup", un)
        return self.out(b"", 303, "/admin")

    def p_pw(self, c, f):
        u = self.user; forced = bool(u['must_change']); un = u['username']; solo = self.only_platform_admin(c)
        a = c.execute("select * from attempts where username=?", (un,)).fetchone()
        if a and a['locked_until'] and a['locked_until'] > str(now()): return self.out(public(self.pwform(True, "محاولات غلط كتير. جرّب بعد 10 دقايق.", solo=solo), "كلمة السر", "auth"), 429)
        def show(msg, code=400, field="current"): return self.out(public(self.pwform(True, msg, solo=solo, field=field), "كلمة السر", "auth") if forced else shell("حسابي", self.pwform(False, msg, solo=solo, field=field), ""), code)
        if not check_pw(u, f.get("current", "")[:200]):
            fails = (a['fails'] if a else 0) + 1; lock = None
            if fails >= MAX_FAILS: lock = str(now() + dt.timedelta(minutes=LOCK_MIN)); fails = 0
            c.execute("insert into attempts(username,fails,locked_until,last) values(?,?,?,?) on conflict(username) do update set fails=?,locked_until=?,last=?", (un, fails, lock, str(now()), fails, lock, str(now())))
            return show("كلمة السر الحالية غلط.")
        new = f.get("new", "")
        if new != f.get("confirm"): return show("كلمة السر الجديدة وتأكيدها مش متطابقين.", field="confirm")
        pr = pw_problem(new, un)
        if pr or new == f.get("current"): return show(pr or "كلمة السر الجديدة لازم تكون مختلفة عن القديمة.", field="new")
        sl, h = mk_hash(new); c.execute("update users set salt=?,hash=?,must_change=0,pw_ver=pw_ver+1 where id=?", (sl, h, u['id'])); c.execute("delete from attempts where username=?", (un,))
        fresh = c.execute("select * from users where id=?", (u['id'],)).fetchone()
        self.cookies_out.append(session_cookie(fresh))
        audit(c, self.ip(), "first_login_password_change" if forced else "password_changed", un, _tl.who)
        return self.out(b"", 303, self.dest(c, fresh) if forced else "/account/password?changed=1")

    def p_hold(self, c, s, f, ip):
        if not rate_ok("hold:" + ip, 8, 600): raise Bad("طلبات حجز كتير. استنى شوية وحاول تاني.", 429, "hold_rate_limit")
        p, d, a = slot_check(c, s, f.get("pitch"), f.get("day"), f.get("start"))  # everything below is re-derived from the pitch row, never from the form
        rn, rp = f.get("name", ""), f.get("phone", ""); name = valid_name(rn); phone = norm_phone(rp); errs = {}
        if name is None: errs["name"] = "اكتب الاسم بشكل صحيح (حروف فقط، من 2 إلى 50 حرف)."
        if phone is None: errs["phone"] = "رقم الموبايل غير صحيح. لازم رقم مصري من 11 رقم يبدأ بـ 010 أو 011 أو 012 أو 015."
        if errs:
            audit(c, ip, "invalid_input", "hold: %s" % ",".join(sorted(errs)))
            return self.out(public(book_form(c, s, p, d, a, errs, rn[:50], rp[:20]), "حجز", "narrow"), 400)
        c.execute("begin immediate")
        try:
            if c.execute("select count(*) from bookings where phone=? and status in('held','awaiting')", (phone,)).fetchone()[0] >= 3:
                c.execute("rollback"); raise Bad("عندك حجوزات كتير لسه ماتأكدتش. كمّل الدفع أو استنى انتهاء المهلة.", 429, "phone_hold_limit")
            same = c.execute("select * from bookings where pitch_id=? and day=? and start_min=? and phone=? and status in('held','awaiting') order by id desc limit 1",
                             (p['id'], str(d), a, phone)).fetchone()
            if same:  # a repeated submit (double click, refresh) is the same request, not a second booking
                c.execute("commit"); return self.out(b"", 303, "/pay?t=" + same['token'])
            if busy(c, p['id'], str(d), a, a + pitch_slot(p, s)):
                c.execute("rollback"); return self.out(public('<div class="card"><h2>الموعد اتحجز</h2><p>الموعد ده اتحجز أو قيد الدفع من شخص تاني.</p><a class="btn" href="/?day=%s">اختار موعد تاني</a></div>' % d, "حجز", "narrow"), 409)
            amt = int(price(p, s, a)) * 100; fee = fee_pounds(p, s) * 100
            c.execute("insert or ignore into customers(phone,name,created) values(?,?,?)", (phone, name, str(now()))); cid = c.execute("select id from customers where phone=?", (phone,)).fetchone()[0]
            tok = secrets.token_urlsafe(18)
            cur = c.execute("insert into bookings(pitch_id,day,start_min,end_min,name,phone,amount,status,held_until,created,owner_id,gateway_fee,platform_cut,owner_cut,paid_total,token,customer_id) values(?,?,?,?,?,?,?,'held',?,?,?,0,?,?,?,?,?)",
                            (p['id'], str(d), a, a + pitch_slot(p, s), name, phone, amt, str(now() + dt.timedelta(minutes=s['hold_min'])), str(now()), p['owner_id'], fee, amt, amt + fee, tok, cid))
            c.execute("update bookings set pay_ref=? where id=?", ("MLB-%04d" % cur.lastrowid, cur.lastrowid)); c.execute("commit")
        except sqlite3.IntegrityError:
            c.execute("rollback"); return self.out(public('<div class="card"><h2>الموعد اتحجز</h2><p>الموعد ده اتحجز من شخص تاني.</p><a class="btn" href="/?day=%s">اختار موعد تاني</a></div>' % d, "حجز", "narrow"), 409)
        return self.out(b"", 303, "/pay?t=" + tok)

    def p_submit(self, c, s, f, ip):
        if not rate_ok("submit:" + ip, 20, 600): raise Bad("طلبات كتير. استنى شوية.", 429, "submit_rate_limit")
        b = bk_by_token(c, f.get("t", ""))
        if b is None: self.miss(c); raise Bad("غير موجود.", 404)
        if b['status'] != 'held': return self.out(b"", 303, "/pay?t=" + b['token'])
        ref = valid_ref(f.get("transfer_ref", "")); note = safe_text(f.get("note", ""), 120) if f.get("note", "").strip() else ""
        err = ""; err_field = "transfer_ref"; audited = False
        if ref is None: err = "رقم مرجع التحويل أرقام بس (من 6 لـ 20)، زي 140658985692."
        elif note is None: err = "الملاحظة فيها رموز غير مسموحة."; err_field = "note"
        elif note and bad_note(note):
            audit(c, ip, "note_rejected", "booking %d" % b['id']); audited = True  # the offending text is never stored or logged
            err = "الملاحظة مش مناسبة. خلّيها محترمة أو سيبها فاضية."; err_field = "note"
        elif c.execute("select 1 from bookings where lower(transfer_ref)=lower(?) and id<>? and status in('awaiting','confirmed')", (ref, b['id'])).fetchone():
            audit(c, ip, "duplicate_transfer_ref", "booking %d" % b['id']); audited = True; err = "المرجع ده اتسجّل قبل كده على حجز تاني. اتأكد من المرجع أو كلّم صاحب الخدمة."
        if err:
            if not audited: audit(c, ip, "invalid_input", "pay/submit: transfer_ref/note")
            return self.out(public(pay_page(c, s, b, err, self.link_base(), err_field), "الدفع", "narrow"), 400)
        c.execute("update bookings set status='awaiting',held_until=null,transfer_ref=?,pay_note=?,submitted_at=? where id=? and status='held'", (ref, note, str(now()), b['id']))
        return self.out(b"", 303, "/pay?t=" + b['token'])

    def p_cancel(self, c, s, f):
        b = bk_by_token(c, f.get("t", ""))
        if b is None: self.miss(c); raise Bad("غير موجود.", 404)
        c.execute("begin immediate")
        b = c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.id=?", (b['id'],)).fetchone()  # re-read inside the transaction
        if b['status'] == 'held': c.execute("update bookings set status='cancelled',cancelled_by='customer',cancelled_at=? where id=?", (str(now()), b['id']))
        elif b['status'] == 'confirmed':
            st, cut, ok = refund_state(b, s)  # the refund decision is made here, from the server clock, not from the page the customer saw
            if now() < st:
                c.execute("update bookings set status='cancelled',cancelled_by='customer',cancelled_at=? where id=?", (str(now()), b['id']))
                if ok: c.execute("insert into refunds(booking_id,amount,reason,created) values(?,?,?,?)", (b['id'], b['paid_total'], "إلغاء من العميل قبل الموعد بأكتر من %d ساعات" % s['refund_hours'], str(now())))
        c.execute("commit")
        b = c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.id=?", (b['id'],)).fetchone()
        return self.out(public(cancel_card(c, b, s), "حجزك", "narrow"))

    def p_block(self, c, f, who):
        """Owner/platform closes or reopens one slot on one day. Blocked slots are stored per pitch+day+start, so closing today never touches tomorrow."""
        s = S(c)
        pid = to_int(f.get("pitch", ""), 1, 10 ** 9, "الملعب"); d = to_day(f.get("day", "")); a = to_int(f.get("start", ""), 0, 2000, "الموعد")
        op = f.get("op", "")
        if op not in ("close", "open"): raise Bad("طلب غير صحيح.", 400, "invalid_input", "block op")
        p = c.execute("select * from pitches where id=?", (pid,)).fetchone()
        if not p or (who != "platform" and p['owner_id'] != who): raise Bad("غير موجود.", 404, "idor_attempt", "block pitch %d" % pid)
        if not slot_ok(p, s, a): raise Bad("الموعد غير صحيح.", 400, "invalid_input", "block slot not on grid")
        if op == "close":
            if dt.datetime.combine(d, dt.time()) + dt.timedelta(minutes=a) <= now(): raise Bad("الموعد ده عدّى، مش محتاج قفل.", 400, "invalid_input", "block past slot")
            if c.execute("select 1 from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') and start_min<? and end_min>?", (pid, str(d), a + pitch_slot(p, s), a)).fetchone():
                raise Bad("مينفعش تقفل الميعاد ده: عليه حجز شغّال. اقفل ميعاد فاضي بس، أو ابدأ بإلغاء الحجز.", 400, "invalid_input", "block booked slot")
            c.execute("insert or ignore into blocks(pitch_id,day,start_min) values(?,?,?)", (pid, str(d), a))
            audit(c, self.ip(), "slot_blocked", "pitch %d %s %s" % (pid, d, hm(a)), _tl.who)
        else:
            c.execute("delete from blocks where pitch_id=? and day=? and start_min=?", (pid, str(d), a))
            audit(c, self.ip(), "slot_unblocked", "pitch %d %s %s" % (pid, d, hm(a)), _tl.who)
        return self.out(b"", 303, "/admin/bookings?day=" + str(d))

    def p_hours(self, c, f, who):
        self.need_platform(who); v = {}
        for k, lo, hi, nm in (("open_h", 0, 23, "ساعة الفتح"), ("close_h", 1, 27, "ساعة الإغلاق"), ("evening_from", 0, 24, "بداية السعر المسائي"), ("hold_min", 1, 240, "مهلة الدفع"), ("refund_hours", 0, 72, "مهلة الاسترداد"), ("platform_fee", 0, 10000, "عمولة المنصة"), ("idle_owner_min", 1, 240, "خروج المالك التلقائي"), ("idle_admin_min", 1, 120, "خروج أدمن المنصة")):
            if k in f: v[k] = str(to_int(f[k], lo, hi, nm))
        if "slot_min" in f:
            if f["slot_min"] not in ("30", "60", "90", "120"): raise Bad("مدة الحجز غير صحيحة.", 400, "invalid_input", "slot_min")
            v["slot_min"] = f["slot_min"]
        s = S(c); o = int(v.get("open_h", s['open_h'])); cl = int(v.get("close_h", s['close_h'])); sm = int(v.get("slot_min", s['slot_min']))
        check_hours(o, cl, sm)
        if "instapay_handle" in f:
            h = clean(f["instapay_handle"], 40)
            if h is None or (h and not re.fullmatch(r"[A-Za-z0-9@._+\- ]{3,40}", h)): raise Bad("عنوان InstaPay غير صحيح.", 400, "invalid_input", "instapay_handle")
            v["instapay_handle"] = h
        if "instapay_note" in f:
            n = safe_text(f["instapay_note"], 200)
            if n is None: raise Bad("التعليمات فيها رموز غير مسموحة أو طويلة.", 400, "invalid_input", "instapay_note")
            v["instapay_note"] = n
        for k, val in v.items(): c.execute("update settings set v=? where k=?", (val, k))
        return self.out(b"", 303, "/admin/settings?saved=1")

    def p_pitch(self, c, s, f, own):
        if own and ("fee_override" in f or "owner_id" in f): raise Bad("غير مسموح.", 403, "forbidden", "owner sent platform-only pitch field")
        name = safe_text(f.get("name", ""), 40, 2); size = safe_text(f.get("size", ""), 20)
        if name is None or size is None: raise Bad("اسم أو حجم الملعب غير صحيح.", 400, "invalid_input", "pitch name/size")
        price_ = to_int(f.get("price"), 0, 100000, "السعر"); ev = to_int(f.get("evening_price") or "0", 0, 100000, "سعر المساء")
        fo = to_int(f["fee_override"], 0, 10000, "العمولة") if f.get("fee_override", "").strip() else None
        active = 1 if f.get("active") else 0
        oh = to_int(f["open_h"], 0, 23, "ساعة الفتح") if f.get("open_h", "").strip() else None
        ch = to_int(f["close_h"], 1, 27, "ساعة الإغلاق") if f.get("close_h", "").strip() else None
        if (oh is None) != (ch is None): raise Bad("حدد ساعة الفتح والإغلاق معاً.", 400, "invalid_input", "hours pair")
        sv = f.get("slot_min", "").strip()
        if sv and sv not in ("30", "60", "90", "120"): raise Bad("مدة الحجز غير صحيحة.", 400, "invalid_input", "slot_min")
        smv = int(sv) if sv else None
        if active and price_ <= 0: raise Bad("لازم تحدد سعر للملعب اللي بيعمل.", 400, "invalid_input", "price")
        new_id = None
        if f.get("id"):
            pid = to_int(f["id"], 1, 10 ** 9, "الملعب"); p = c.execute("select * from pitches where id=?", (pid,)).fetchone()
            if not p or (own and p['owner_id'] != own): raise Bad("غير موجود.", 404, "idor_attempt", "pitch %d" % pid)
            oh = oh if oh is not None else pitch_hours(p, s)[0]; ch = ch if ch is not None else pitch_hours(p, s)[1]; smv = smv or pitch_slot(p, s); check_hours(oh, ch, smv)
            if own: c.execute("update pitches set name=?,size=?,price=?,evening_price=?,active=?,open_h=?,close_h=?,slot_min=? where id=?", (name, size, price_, ev, active, oh, ch, smv, pid))
            else: c.execute("update pitches set name=?,size=?,price=?,evening_price=?,active=?,fee_override=?,open_h=?,close_h=?,slot_min=? where id=?", (name, size, price_, ev, active, fo, oh, ch, smv, pid))
        else:
            oid = own or to_int(f.get("owner_id"), 1, 10 ** 9, "المالك")
            if not c.execute("select 1 from owners where id=?", (oid,)).fetchone(): raise Bad("المالك غير موجود.", 404, "invalid_input", "owner")
            if oh is None: oh, ch = s['open_h'], s['close_h']
            smv = smv or s['slot_min']; check_hours(oh, ch, smv)
            new_id = c.execute("insert into pitches(name,size,price,evening_price,active,owner_id,fee_override,open_h,close_h,slot_min) values(?,?,?,?,?,?,?,?,?,?)", (name, size, price_, ev, active, oid, fo, oh, ch, smv)).lastrowid
        return self.out(b"", 303, "/admin/settings?saved=1" + ("&new=%d" % new_id if new_id else ""))

    def p_owner(self, c, f, ip):
        nm = safe_text(f.get("name", ""), 50, 2)
        if nm is None: raise Bad("اسم المالك غير صحيح.", 400, "invalid_input", "owner name")
        un = f.get("username", "").strip().lower()
        if not USER_RE.fullmatch(un): raise Bad("اسم المستخدم 3 إلى 30 حرف إنجليزي/أرقام.", 400, "invalid_input", "username")
        c.execute("begin immediate")
        if c.execute("select 1 from users where username=?", (un,)).fetchone(): c.execute("rollback"); raise Bad("اسم المستخدم مستخدم قبل كده.", 409)
        oid = c.execute("insert into owners(name) values(?)", (nm,)).lastrowid
        try: tok = self.new_login(c, oid, un, ip)
        except Bad: c.execute("rollback"); raise
        c.execute("commit"); return self.out(b"", 303, "/platform/temppw?t=" + tok)

    def p_settle(self, c, f):
        oid = to_int(f.get("owner_id"), 1, 10 ** 9, "المالك"); day = str(to_day(f.get("day", "")))
        c.execute("begin immediate")
        if not c.execute("select 1 from owners where id=?", (oid,)).fetchone(): c.execute("rollback"); raise Bad("غير موجود.", 404)
        r = c.execute("select sum(owner_cut) t,count(*) n from bookings where owner_id=? and day=? and status='confirmed' and settlement_id is null", (oid, day)).fetchone()
        d = c.execute("select coalesce(sum(owner_cut),0) d,count(*) n from bookings where owner_id=? and status='cancelled' and settlement_id is not null and adj_settlement_id is null", (oid,)).fetchone()
        if r['n'] or d['n']:
            g = r['t'] or 0; net = g - d['d']
            sid = c.execute("insert into settlements(owner_id,period_start,period_end,owed,paid,paid_at,created,gross,deductions) values(?,?,?,?,?,?,?,?,?)", (oid, day, day, net, net, str(now()), str(now()), g, d['d'])).lastrowid
            c.execute("update bookings set settlement_id=? where owner_id=? and day=? and status='confirmed' and settlement_id is null", (sid, oid, day))
            c.execute("update bookings set adj_settlement_id=? where owner_id=? and status='cancelled' and settlement_id is not null and adj_settlement_id is null", (sid, oid))
        c.execute("commit"); return self.out(b"", 303, "/platform?day=" + day)


def slot_check(c, s, pid_raw, day_raw, start_raw):
    """Validate a slot the customer asked for. Returns (pitch row, date, start minute) or raises Bad."""
    pid = to_int(pid_raw, 1, 10 ** 9, "الملعب"); d = to_day(day_raw); a = to_int(start_raw, 0, 2000, "الموعد")
    p = c.execute("select * from pitches where id=? and active=1", (pid,)).fetchone()
    if not p or p['price'] <= 0: raise Bad("الملعب غير متاح.", 404, "invalid_input", "pitch %d" % pid)
    t = biz_lo(c, s)
    if d < t or d > dt.date.today() + dt.timedelta(BOOK_AHEAD_DAYS): raise Bad("التاريخ خارج الفترة المسموحة للحجز.", 400, "invalid_input", "day out of range")
    if not slot_ok(p, s, a): raise Bad("الموعد غير صحيح.", 400, "invalid_input", "slot not on grid")
    if dt.datetime.combine(d, dt.time()) + dt.timedelta(minutes=a) <= now(): raise Bad("الموعد ده عدّى.", 400, "invalid_input", "slot in the past")
    if c.execute("select 1 from blocks where pitch_id=? and day=? and start_min=?", (p['id'], str(d), a)).fetchone():
        raise Bad("الميعاد ده مقفول من صاحب الملعب.", 400, "invalid_input", "slot blocked")
    return p, d, a


def db_diag_card():
    """Platform admin only: which config file the app booted with, so nobody has to hunt the log.

    A wrong name or a folder the panel writes somewhere else used to be invisible:
    the boot log only listed the paths it tried, not what the folders held.
    """
    st = core.db_status()
    if not st:
        return ""
    note = ""
    if st.get("inside_deploy"):
        note = ('<p class="muted small">تحذير: الملف ده جوه فولدر الديبلوي، أي ديبلوي هيمسحه. '
                'حطه في فولدر db اللي جنب site1 باسم malaeb-db.bak.</p>')
    return ('<div class="card"><h3>قاعدة البيانات</h3><p class="muted small">%s · <span class="ltr">%s</span></p>%s</div>'
            % (E(st.get("backend") or "?"), E(st.get("path") or "مفيش ملف إعداد مستخدم"), note))


def reset_platform_password():
    import getpass
    init(); c = db(); u = c.execute("select * from users where role='platform' order by id limit 1").fetchone()
    if not u: raise SystemExit("No platform account yet. Open /setup in the browser first.")
    p1 = getpass.getpass("New password for %s: " % u['username']); p2 = getpass.getpass("Repeat: ")
    pr = pw_problem(p1, u['username'])
    if p1 != p2 or pr: raise SystemExit(pr or "Passwords do not match.")
    sl, h = mk_hash(p1); c.execute("update users set salt=?,hash=?,must_change=0,pw_ver=pw_ver+1 where id=?", (sl, h, u['id'])); c.execute("delete from attempts where username=?", (u['username'],))
    print("Password changed for %s. All sessions were signed out." % u['username'])


if __name__ == "__main__":
    if "--reset-platform-password" in sys.argv: raise SystemExit(reset_platform_password())
    init()
    port = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 8091; host = os.environ.get("MALAEB_HOST", "127.0.0.1")
    print("malaeb running on http://%s:%d" % (host, port)); ThreadingHTTPServer((host, port), H).serve_forever()
