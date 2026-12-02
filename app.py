import sqlite3, html, datetime as dt, urllib.parse, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
DB="malaeb.db"; E=html.escape
DEFAULTS={"open_h":"14","close_h":"24","slot_min":"60","hold_min":"30","evening_from":"18","platform_fee":"10","instapay_handle":"","instapay_note":"","confirm_by":"platform"}
def db():
    c=sqlite3.connect(DB,isolation_level=None); c.row_factory=sqlite3.Row; return c
def now(): return dt.datetime.now().replace(microsecond=0)
def init():
    c=db()
    c.executescript("""create table if not exists settings(k text primary key,v text);
    create table if not exists owners(id integer primary key,name text);
    create table if not exists pitches(id integer primary key,owner_id int,name text,size text,price integer,evening_price integer default 0,active integer default 1,fee_override integer);
    create table if not exists settlements(id integer primary key,owner_id int,period_start text,period_end text,owed int,paid int default 0,paid_at text,created text);
    create table if not exists bookings(id integer primary key,pitch_id int,day text,start_min int,end_min int,name text,phone text,
      amount int,status text,held_until text,pay_ref text,created text,owner_id int,gateway_fee int,platform_cut int,owner_cut int,settlement_id int,paid_total int,transfer_ref text,pay_note text,confirmed_by text,confirmed_at text,submitted_at text,reject_reason text);""")
    for k,v in DEFAULTS.items(): c.execute("insert or ignore into settings values(?,?)",(k,v))
    if not c.execute("select count(*) from owners").fetchone()[0]:  # first-run samples
        c.executemany("insert into owners(name) values(?)",[("ملاعب النجوم",),("ملاعب الفرسان",)])
        c.executemany("insert into pitches(owner_id,name,size,price,evening_price,fee_override) values(?,?,?,?,?,?)",[(1,"النجوم 1","خماسي",300,400,None),(1,"النجوم 2","خماسي",300,400,None),(2,"الفرسان 1","سباعي",450,600,None),(2,"الفرسان 2","خماسي",350,450,5)])
def S(c):
    d={r['k']:(r['v'] if r['k'] in ('instapay_handle','instapay_note','confirm_by') else int(r['v'])) for r in c.execute("select * from settings")}; return d
def sweep(c):  # abandoned holds are released
    c.execute("update bookings set status='expired' where status='held' and held_until<?",(str(now()),))
def eg(c):  # piasters -> text
    c=c or 0; return f"{c//100}" if c%100==0 else f"{c//100}.{c%100:02d}"
def split(gross_c,fee_c,G):
    """All in piasters. Gateway fee G is split equally: customer / platform / owner.
    Each third rounds down; the leftover piasters go to the platform line."""
    third=G//3; rem=G-3*third
    paid=gross_c+third; platform=fee_c-third-rem; owner=max(gross_c-fee_c-third,0)
    return paid,platform,owner,third
def bd(b):  # Arabic breakdown
    return f"<table><tr><th>المدفوع</th><th>عمولة البوابة</th><th>نصيب المنصة</th><th>نصيب الملعب</th></tr><tr><td>{eg(b['paid_total'])} ج</td><td>{eg(b['gateway_fee'])} ج</td><td>{eg(b['platform_cut'])} ج</td><td>{eg(b['owner_cut'])} ج</td></tr></table><p class=note>سعر الحجز {eg(b['amount'])} ج.</p>"
def hm(m): return f"{(m//60)%24:02d}:{m%60:02d}"
def price(p,s,start):
    return p['evening_price'] if p['evening_price'] and start>=s['evening_from']*60 else p['price']
def busy(c,pid,day,a,b):
    return c.execute("select 1 from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') and start_min<? and end_min>?",(pid,day,b,a)).fetchone() is not None
CSS="""body{font-family:Tahoma,Arial,sans-serif;background:#f3f6f4;margin:0;color:#1b2b21}
header{background:#1f7a3f;color:#fff;padding:14px 20px;display:flex;justify-content:space-between}
header a{color:#fff;margin-inline-start:16px;text-decoration:none}main{max-width:980px;margin:20px auto;padding:0 14px}
table{border-collapse:collapse;width:100%;background:#fff}th,td{border:1px solid #d5dfd8;padding:7px;text-align:center}
th{background:#e4efe7}.free{background:#e8f7ec}.free a{color:#14733a;font-weight:bold;text-decoration:none;display:block}
.busy{background:#fde4e4;color:#a33}.held{background:#fff3d6;color:#9a6a00}.card{background:#fff;border:1px solid #d5dfd8;border-radius:8px;padding:16px;margin:14px 0}
input,button,select{font:inherit;padding:7px;margin:3px}input[type=number]{width:80px}button{background:#1f7a3f;color:#fff;border:0;border-radius:6px;padding:8px 16px;cursor:pointer}
.x{background:#b33}.g{background:#777}.note{color:#666;font-size:13px}.warn{background:#fff3d6;border:1px solid #e2c36b;padding:8px;border-radius:6px}"""
WHO="دخول"
def page(body,title="ملاعب",stub=False):
    who=WHO
    return f"""<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>{title}</title><style>{CSS}</style>
<header><b>⚽ حجز الملاعب</b><span><a href=/>الحجز</a><a href=/admin>إدارة اليوم</a><a href=/admin/queue>طابور التأكيد</a><a href=/admin/settings>الإعدادات</a><a href=/platform>المنصة</a><a href=/login>{who}</a></span></header><main>{body}</main></html>""".encode()
def daynav(day,base):
    d=dt.date.fromisoformat(day)
    return f"<p><a href='{base}?day={d-dt.timedelta(1)}'>→ اليوم السابق</a> &nbsp; <b>{day}</b> &nbsp; <a href='{base}?day={d+dt.timedelta(1)}'>اليوم التالي ←</a></p>"
def grid(c,day,owner=None):
    s=S(c); ps=c.execute("select p.*,o.name oname from pitches p join owners o on o.id=p.owner_id where active=1"+(" and owner_id=%d"%owner if owner else "")+" order by p.id").fetchall()
    if not ps: return "<p>لا توجد ملاعب. أضفها من الإعدادات.</p>"
    t="<table><tr><th>الساعة</th>"+"".join(f"<th>{E(p['name'])} <span class=note>({E(p['size'])})</span><br><span class=note>{E(p['oname'])}</span></th>" for p in ps)+"</tr>"
    m=s['open_h']*60
    while m+s['slot_min']<=s['close_h']*60:
        t+=f"<tr><td>{hm(m)}–{hm(m+s['slot_min'])}</td>"
        for p in ps:
            r=c.execute("select status from bookings where pitch_id=? and day=? and status in('held','awaiting','confirmed') and start_min<? and end_min>?",(p['id'],day,m+s['slot_min'],m)).fetchone()
            if r and r['status']=='confirmed': t+="<td class=busy>محجوز</td>"
            elif r and r['status']=='awaiting': t+="<td class=held>بانتظار التأكيد</td>"
            elif r: t+="<td class=held>قيد الدفع</td>"
            else: t+=f"<td class=free><a href='/book?pitch={p['id']}&day={day}&start={m}'>متاح · {price(p,s,m)} ج</a></td>"
        t+="</tr>"; m+=s['slot_min']
    return t+"</table>"
class H(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def me(self):
        ck=self.headers.get("Cookie","")
        v=dict(x.strip().split("=",1) for x in ck.split(";") if "=" in x).get("u","")
        global WHO
        c=db()
        if v=="platform": WHO="المنصة (أدمن)"; return "platform"
        if v.isdigit():
            o=c.execute("select * from owners where id=?",(v,)).fetchone()
            if o: WHO="المالك: "+o['name']; return int(v)
        WHO="دخول"; return None
    def send(self,b,code=200,loc=None,cookie=None):
        self.send_response(code)
        if cookie is not None: self.send_header("Set-Cookie","u=%s; Path=/"%cookie)
        if loc: self.send_header("Location",loc)
        self.send_header("Content-Type","text/html; charset=utf-8"); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u=urllib.parse.urlparse(self.path); q={k:v[0] for k,v in urllib.parse.parse_qs(u.query).items()}
        c=db(); sweep(c); day=q.get("day",str(dt.date.today())); s=S(c)
        if u.path=="/": return self.send(page(f"<h2>احجز ملعبك</h2>{daynav(day,'/')}{grid(c,day)}<p class=note>الحجز بيتأكد بعد تحويل المبلغ على InstaPay وتأكيد استلامه. الموعد «قيد الدفع» ممكن يفضى لو العميل مادفعش.</p>"))
        if u.path=="/book":
            p=c.execute("select * from pitches where id=?",(q["pitch"],)).fetchone(); a=int(q["start"])
            return self.send(page(f"""<div class=card><h3>حجز {E(p['name'])} ({E(p['size'])})</h3><p>{q['day']} — {hm(a)} إلى {hm(a+s['slot_min'])} — <b>{price(p,s,a)} جنيه</b></p>
<form method=post action=/hold><input type=hidden name=pitch value={p['id']}><input type=hidden name=day value="{E(q['day'])}"><input type=hidden name=start value={a}>
<input name=name placeholder="الاسم" required><br><input name=phone placeholder="رقم الموبايل" required><br><button>الدفع لتأكيد الحجز</button></form>
<p class=note>الموعد هيتحجز لك مؤقتاً {s['hold_min']} دقيقة لحد ما تدفع.</p></div>"""))
        if u.path=="/pay":
            b=c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.id=?",(q["id"],)).fetchone()
            if b['status']=='confirmed': return self.send(page(f"<div class=card><h3>✅ تم تأكيد الحجز</h3><p>{E(b['name'])} — {E(b['pn'])} — {b['day']} من {hm(b['start_min'])} إلى {hm(b['end_min'])}<br>مرجع {E(b['pay_ref'])}</p>{bd(b)}<a href='/?day={b['day']}'>رجوع</a></div>"))
            if b['status']=='awaiting': return self.send(page(f"<div class=card><h3>⏳ بانتظار التأكيد</h3><p>استلمنا رقم التحويل <b>{E(b['transfer_ref'])}</b>. الموعد محجوز لك لحد ما يتم التأكيد. {E(b['pn'])} — {b['day']} من {hm(b['start_min'])} إلى {hm(b['end_min'])}<br>مبلغ {eg(b['paid_total'])} جنيه — مرجع الحجز {E(b['pay_ref'])}</p></div>"))
            if b['status']!='held':
                msg={'expired':'انتهت مهلة الدفع والموعد رجع متاح.','rejected':'لم يتم تأكيد استلام التحويل (السبب: '+E(b['reject_reason'] or '-')+')، والموعد رجع متاح. لو دفعت، كلّم صاحب الخدمة.'}.get(b['status'],'الحجز غير فعّال.')
                return self.send(page(f"<div class=card><h3>❌ لم يتم الحجز</h3><p>{msg}</p><a href='/?day={b['day']}'>احجز موعد تاني</a></div>"))
            left=int((dt.datetime.fromisoformat(b['held_until'])-now()).total_seconds()); h=s['instapay_handle']
            hb=(f"<b style='font-size:20px;direction:ltr;display:inline-block'>{E(h)}</b> <button type=button data-v='{E(h)}' onclick=\"navigator.clipboard.writeText(this.dataset.v);this.textContent='تم النسخ'\">نسخ</button>") if h else "<span class=warn>لم يتم إدخال عنوان InstaPay بعد (من إعدادات المنصة).</span>"
            return self.send(page(f"""<div class=card><h3>الدفع بالتحويل عبر InstaPay</h3><p>{E(b['pn'])} — {b['day']} من {hm(b['start_min'])} إلى {hm(b['end_min'])}<br>المبلغ المطلوب: <b>{eg(b['paid_total'])} جنيه</b><br>مرجع الحجز: <b>{E(b['pay_ref'])}</b> (اكتبه في ملاحظة التحويل لو أمكن)</p>
<p>حوّل المبلغ على: {hb}</p>{('<p class=note>'+E(s['instapay_note'])+'</p>') if s['instapay_note'] else ''}
<form method=post action=/pay/submit><input type=hidden name=id value={b['id']}><input name=transfer_ref placeholder="رقم/مرجع عملية التحويل (إجباري)" required size=34><br><input name=note placeholder="ملاحظة (اختياري)" size=34><br><button>تم التحويل، أرسل المرجع</button></form>
<p class=note>الموعد محجوز لك لمدة {left//60} دقيقة. لو المهلة خلصت قبل ما ترسل المرجع، الموعد بيرجع متاح.</p></div>"""))
        who=self.me()
        if u.path=="/login":
            ow=c.execute("select * from owners").fetchall()
            return self.send(page("<div class=card><h3>دخول تجريبي</h3><p class=note>تسجيل دخول تجريبي (بدون كلمة سر) لاختبار فصل المالكين. الدخول الحقيقي بكلمة سر يتضاف قبل أي استضافة.</p><form method=post action=/login><select name=u><option value=platform>المنصة (أدمن)</option>"+"".join(f"<option value={o['id']}>مالك: {E(o['name'])}</option>" for o in ow)+"</select><button>دخول</button></form></div>"))
        if u.path=="/logout": return self.send(b"",303,"/",cookie="")
        if u.path.startswith("/admin") or u.path=="/platform":
            if who is None: return self.send(b"",303,"/login")
        if u.path=="/platform" and who!="platform": return self.send(page("<div class=card>للمنصة فقط.</div>"),403)
        own=who if isinstance(who,int) else None
        if u.path=="/admin":
            rows=c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where day=?"+(" and p.owner_id=%d"%own if own else "")+" order by start_min,pn",(day,)).fetchall()
            conf=[r for r in rows if r['status']=='confirmed']; lab={'confirmed':'مؤكد','held':'قيد الدفع','awaiting':'بانتظار التأكيد','rejected':'مرفوض','expired':'انتهت المهلة','failed':'فشل الدفع','cancelled':'ملغي'}
            t="<table><tr><th>الوقت</th><th>الملعب</th><th>الاسم</th><th>الموبايل</th><th>المبلغ</th><th>عمولة البوابة</th>"+("<th>حصتك</th>" if own else "<th>نصيب المنصة</th>")+"<th>الحالة</th><th></th></tr>"
            for r in rows:
                share=(r['owner_cut'] if own else r['platform_cut']) if r['status']=='confirmed' else ''
                t+=f"<tr><td><a href='/admin/booking?id={r['id']}'>{hm(r['start_min'])}</a></td><td>{E(r['pn'])}</td><td>{E(r['name'])}</td><td>{E(r['phone'])}</td><td>{eg(r['paid_total']) if r['paid_total'] else eg(r['amount'])}</td><td>{'' if r['status']!='confirmed' else eg(r['gateway_fee'])}</td><td>{'' if share=='' else eg(share)}</td><td>{lab[r['status']]}</td><td>"+(f"<form method=post action=/cancel><input type=hidden name=id value={r['id']}><input type=hidden name=day value={day}><button class=x>إلغاء</button></form>" if r['status']=='confirmed' else "")+"</td></tr>"
            t+="</table>" if rows else "<tr><td colspan=9>لا حجوزات</td></tr></table>"
            cond=f"WHERE b.owner_id={own} AND " if own else "WHERE "
            tot=c.execute(f"select coalesce(sum(owner_cut),0) a,coalesce(sum(case when settlement_id is null then owner_cut end),0) u from bookings b {cond} b.status='confirmed'".replace("AND  b","AND b")).fetchone() if own else None
            sett=""
            if own:
                ss=c.execute("select * from settlements where owner_id=? order by id desc",(own,)).fetchall()
                sett=f"<div class=card><h3>مستحقاتك</h3>إجمالي حصتك من الحجوزات المؤكدة: <b>{eg(tot['a'])}</b> جنيه — لسه متسوّاش: <b>{eg(tot['u'])}</b> جنيه"+("<table><tr><th>الفترة</th><th>المستحق</th><th>المدفوع</th></tr>"+"".join(f"<tr><td>{x['period_start']} → {x['period_end']}</td><td>{eg(x['owed'])}</td><td>{x['paid'] and eg(x['paid'])+' ('+x['paid_at']+')' or 'لم يُدفع بعد'}</td></tr>" for x in ss)+"</table>" if ss else "")+"</div>"
            head2=f"<div class=card>حجوزات مؤكدة اليوم: <b>{len(conf)}</b> — إجمالي المدفوع: <b>{eg(sum(r['paid_total'] for r in conf))}</b> جنيه — "+(f"حصتك: <b>{eg(sum(r['owner_cut'] for r in conf))}</b>" if own else f"نصيب المنصة: <b>{eg(sum(r['platform_cut'] for r in conf))}</b>")+"</div>"
            return self.send(page(f"<h2>حجوزات اليوم</h2>{daynav(day,'/admin')}{head2}{t}{sett}<h3>الخريطة</h3>{grid(c,day,own)}"))
        if u.path=="/admin/queue":
            can=(own is None)
            rows=c.execute("select b.*,p.name pn from bookings b join pitches p on p.id=b.pitch_id where b.status='awaiting'"+(" and p.owner_id=%d"%own if own else "")+" order by b.submitted_at").fetchall()
            note="" if can else "<p class=warn>تأكيد استلام التحويلات من المنصة فقط. دي الحجوزات المعلّقة بتاعتك للعلم.</p>"
            def wait(r):
                m=int((now()-dt.datetime.fromisoformat(r['submitted_at'] or r['created'])).total_seconds()//60)
                return f"{m} د" if m<60 else f"{m//60} س {m%60} د"
            t="<table><tr><th>المبلغ</th><th>العميل</th><th>الموبايل</th><th>المرجع المكتوب</th><th>ملاحظة</th><th>مستني من</th><th>الملعب والموعد</th><th></th></tr>"
            for r in rows:
                btn=(f"<form method=post action=/admin/confirm style='display:inline'><input type=hidden name=id value={r['id']}><button>تأكيد الاستلام</button></form><form method=post action=/admin/reject style='margin-top:6px'><input type=hidden name=id value={r['id']}><input name=reason placeholder='سبب الرفض' list=rs required size=14><button class=x>رفض</button></form>") if can else ""
                t+=f"<tr><td><b style='font-size:17px'>{eg(r['paid_total'])}</b></td><td>{E(r['name'])}</td><td>{E(r['phone'])}</td><td><b>{E(r['transfer_ref'] or '')}</b></td><td>{E(r['pay_note'] or '')}</td><td>{wait(r)}</td><td>{E(r['pn'])}<br><span class=note>{r['day']} {hm(r['start_min'])} · {E(r['pay_ref'])}</span></td><td>{btn}</td></tr>"
            t+="</table>" if rows else "<tr><td colspan=8>لا توجد حجوزات بانتظار التأكيد</td></tr></table>"
            return self.send(page(f"<h2>طابور التأكيد ({len(rows)})</h2>{note}{t}<datalist id=rs><option value='المبلغ ماوصلش'><option value='المرجع غلط'><option value='المبلغ ناقص'></datalist><p class=note>اتأكد من وصول المبلغ في InstaPay قبل «تأكيد الاستلام». الرفض بيرجّع الموعد متاح ويظهر السبب للعميل. الأقدم فوق.</p>"))
        if u.path=="/admin/booking":
            b=c.execute("select b.*,p.name pn,p.owner_id po from bookings b join pitches p on p.id=b.pitch_id where b.id=?",(q.get("id",0),)).fetchone()
            if not b or (own and b['po']!=own): return self.send(page("<div class=card>غير موجود.</div>"),404)
            return self.send(page(f"<div class=card><h3>تفاصيل الحجز #{b['id']}</h3><p>{E(b['pn'])} — {b['day']} من {hm(b['start_min'])} إلى {hm(b['end_min'])}<br>{E(b['name'])} — {E(b['phone'])} — الحالة: {b['status']}</p>{bd(b)}<a href='/admin?day={b['day']}'>رجوع</a></div>"))
        if u.path=="/admin/settings":
            q2="select p.*,o.name oname from pitches p join owners o on o.id=p.owner_id"+(" where owner_id=%d"%own if own else "")+" order by p.id"
            ps=c.execute(q2).fetchall(); ow=c.execute("select * from owners").fetchall()
            hdr="<tr><th>الاسم</th><th>الحجم</th><th>السعر العادي</th><th>سعر المساء</th>"+("" if own else "<th>المالك</th><th>عمولة المنصة (ج) فاضي = الافتراضي</th>")+"<th>يعمل</th><th></th></tr>"
            t="<table>"+hdr
            for p in ps:
                extra="" if own else f"<td>{E(p['oname'])}</td><td><input type=number name=commission_pct value='{'' if p['fee_override'] is None else p['fee_override']}'></td>"
                t+=f"""<form method=post action=/admin/pitch><input type=hidden name=id value={p['id']}><tr><td><input name=name value="{E(p['name'])}"></td><td><input name=size value="{E(p['size'])}" size=8></td>
<td><input type=number name=price value={p['price']}></td><td><input type=number name=evening_price value={p['evening_price']}></td>{extra}<td><input type=checkbox name=active {'checked' if p['active'] else ''}></td><td><button>حفظ</button></td></tr></form>"""
            t+="</table>"
            add=f"""<div class=card><h3>إضافة ملعب</h3><form method=post action=/admin/pitch>{'' if own else "<select name=owner_id>"+"".join(f"<option value={o['id']}>{E(o['name'])}</option>" for o in ow)+"</select>"}<input name=name placeholder="الاسم" required><input name=size placeholder="الحجم" size=10 required>
<input type=number name=price placeholder="السعر" required><input type=number name=evening_price placeholder="سعر المساء"><input type=hidden name=active value=on><button>إضافة</button></form></div>"""
            if own: glob=f"<div class=card class=note>مواعيد العمل ومدة الحجز بتتحدد من المنصة: {s['open_h']}:00 إلى {s['close_h']}:00، مدة الحجز {s['slot_min']} دقيقة، السعر المسائي من {s['evening_from']}:00.<br>عمولة المنصة الثابتة {s['platform_fee']} جنيه لكل حجز.</div>"
            else: glob=f"""<div class=card><h3>إعدادات المنصة</h3><form method=post action=/admin/hours>من الساعة <input type=number name=open_h value={s['open_h']} min=0 max=23> إلى <input type=number name=close_h value={s['close_h']} min=1 max=24><br>
مدة الحجز (دقيقة) <select name=slot_min>{''.join(f"<option {'selected' if s['slot_min']==v else ''}>{v}</option>" for v in (30,60,90,120))}</select> &nbsp; السعر المسائي من الساعة <input type=number name=evening_from value={s['evening_from']} min=0 max=23><br>
مهلة الدفع (دقيقة) <input type=number name=hold_min value={s['hold_min']} min=1 max=240> <span class=note>= المدة اللي الموعد بيفضل محجوز فيها للعميل عشان يفتح تطبيق البنك ويحوّل ويكتب المرجع. بعدها بيرجع متاح. بعد إرسال المرجع الموعد بيفضل محجوز لحد ما يتأكد أو يترفض.</span><br>عنوان InstaPay اللي بيظهر للعملاء <input name=instapay_handle value="{E(str(s['instapay_handle']))}" size=26> &nbsp; تعليمات (اختياري) <input name=instapay_note value="{E(str(s['instapay_note']))}" size=34><br><span class=note>تأكيد استلام التحويلات من المنصة فقط.</span> &nbsp; <b>عمولة المنصة الثابتة لكل حجز (ج)</b> <input type=number name=platform_fee value={s['platform_fee']} min=0> <button>حفظ</button></form></div>
<div class=card><h3>المالكين</h3>{', '.join(E(o['name']) for o in ow)}<form method=post action=/platform/owner><input name=name placeholder="اسم مالك جديد" required><button>إضافة مالك</button></form></div>"""
            return self.send(page(f"<h2>الإعدادات</h2>{glob}<div class=card><h3>الملاعب</h3>{t}</div>{add}"))
        if u.path=="/platform":
            ow=c.execute("select * from owners").fetchall()
            t="<table><tr><th>المالك</th><th>حجوزات مؤكدة</th><th>المدفوع</th><th>عمولة البوابة</th><th>نصيب المنصة</th><th>مستحق للمالك اليوم</th><th>اتحوّل</th><th>لسه مستحق</th><th></th></tr>"
            for o in ow:
                r=c.execute("select count(*) n,coalesce(sum(paid_total),0) a,coalesce(sum(gateway_fee),0) gf,coalesce(sum(platform_cut),0) pc,coalesce(sum(owner_cut),0) oc,coalesce(sum(case when settlement_id is null then owner_cut end),0) un,sum(settlement_id is null) nu from bookings where owner_id=? and status='confirmed' and day=?",(o['id'],day)).fetchone()
                t+=f"<tr><td>{E(o['name'])}</td><td>{r['n']}</td><td>{eg(r['a'])}</td><td>{eg(r['gf'])}</td><td>{eg(r['pc'])}</td><td>{eg(r['oc'])}</td><td>{eg(r['oc']-r['un'])}</td><td><b>{eg(r['un'])}</b></td><td>"+(f"<form method=post action=/platform/settle><input type=hidden name=owner_id value={o['id']}><input type=hidden name=day value={day}><button>تم تحويل مستحقات اليوم</button></form>" if r['nu'] else "")+"</td></tr>"
            t+="</table>"
            ss=c.execute("select s.*,o.name oname from settlements s join owners o on o.id=s.owner_id order by s.id desc limit 30").fetchall()
            st="<table><tr><th>المالك</th><th>اليوم</th><th>المبلغ</th><th>تم التحويل</th></tr>"+"".join(f"<tr><td>{E(x['oname'])}</td><td>{x['period_start']}</td><td>{eg(x['owed'])}</td><td>{x['paid_at']}</td></tr>" for x in ss)+"</table>"
            return self.send(page(f"<h2>تسوية اليوم مع الملاعب</h2>{daynav(day,'/platform')}<div class=card>{t}<p class=note>المستحق = الحجوزات المؤكدة (بعد تأكيد استلام التحويل) في اليوم ده. الضغط على الزرار بيسجّل إنك حوّلت للمالك، مفيش تحويل فعلي من البرنامج.</p></div><h3>التحويلات المسجّلة</h3>{st}"))
        self.send(page("غير موجود"),404)
    def do_POST(self):
        n=int(self.headers.get("Content-Length",0)); f={k:v[0] for k,v in urllib.parse.parse_qs(self.rfile.read(n).decode()).items()}
        c=db(); sweep(c); s=S(c); who=self.me(); own=who if isinstance(who,int) else None
        if self.path=="/login": return self.send(b"",303,"/admin",cookie=f.get("u",""))
        if self.path=="/hold":
            p=c.execute("select * from pitches where id=?",(f["pitch"],)).fetchone(); a=int(f["start"]); b=a+s['slot_min']
            c.execute("begin immediate")
            if busy(c,p['id'],f['day'],a,b):
                c.execute("commit"); return self.send(page("<div class=card>الموعد ده اتحجز أو قيد الدفع من شخص تاني. <a href=/>اختار موعد تاني</a></div>"),409)
            amt=price(p,s,a); fee=p['fee_override'] if p['fee_override'] is not None else s['platform_fee']
            G=0  # no gateway: customer transfers via InstaPay
            paid,pc,oc,third=split(amt*100,fee*100,G)
            cur=c.execute("insert into bookings(pitch_id,day,start_min,end_min,name,phone,amount,status,held_until,created,owner_id,gateway_fee,platform_cut,owner_cut,paid_total) values(?,?,?,?,?,?,?,'held',?,?,?,?,?,?,?)",
                (p['id'],f['day'],a,b,f['name'],f['phone'],amt*100,str(now()+dt.timedelta(minutes=s['hold_min'])),str(now()),p['owner_id'],G,pc,oc,paid))
            bid=cur.lastrowid; c.execute("update bookings set pay_ref=? where id=?",("MLB-%04d"%bid,bid)); c.execute("commit")
            return self.send(b"",303,f"/pay?id={bid}")
        if self.path=="/pay/submit":
            b=c.execute("select * from bookings where id=?",(f["id"],)).fetchone()
            if b is None: return self.send(page('غير موجود'),404)
            if b['status']=='held' and f.get('transfer_ref','').strip():
                c.execute("update bookings set status='awaiting',held_until=null,transfer_ref=?,pay_note=?,submitted_at=? where id=?",(f['transfer_ref'].strip(),f.get('note','').strip(),str(now()),b['id']))
            return self.send(b"",303,f"/pay?id={b['id']}")
        staff=("/cancel","/admin/pitch")
        if self.path.startswith(("/admin","/platform")) or self.path=="/cancel":
            if who is None: return self.send(b"",303,"/login")
        if self.path.startswith("/platform") and who!="platform": return self.send(page("<div class=card>للمنصة فقط.</div>"),403)
        if self.path in ("/admin/confirm","/admin/reject"):
            b=c.execute("select b.*,p.owner_id po from bookings b join pitches p on p.id=b.pitch_id where b.id=?",(f["id"],)).fetchone()
            ok=b is not None and b['status']=='awaiting' and own is None and who=='platform'
            if not ok: return self.send(page("<div class=card>غير مسموح أو الحجز مش بانتظار التأكيد.</div>"),403)
            if self.path=="/admin/confirm": c.execute("update bookings set status='confirmed',confirmed_by=?,confirmed_at=? where id=?",("platform",str(now()),b['id']))
            else: c.execute("update bookings set status='rejected',reject_reason=? where id=?",(f.get('reason','').strip() or 'لم يتم تأكيد التحويل',b['id']))
            return self.send(b"",303,"/admin/queue")
        if self.path=="/cancel":
            q="update bookings set status='cancelled' where id=? and status='confirmed'"+(" and owner_id=%d"%own if own else "")
            c.execute(q,(f["id"],)); return self.send(b"",303,f"/admin?day={f['day']}")
        if self.path=="/admin/hours":
            if own: return self.send(page("<div class=card>للمنصة فقط.</div>"),403)
            for k in DEFAULTS:
                if k in f: c.execute("update settings set v=? where k=?",(f[k].strip() if k in ('instapay_handle','instapay_note','confirm_by') else str(int(f[k])),k))
            return self.send(b"",303,"/admin/settings")
        if self.path=="/admin/pitch":
            cp=int(f['commission_pct']) if f.get('commission_pct','').strip() else None
            base=(f['name'],f.get('size',''),int(f.get('price') or 0),int(f.get('evening_price') or 0),1 if f.get('active') else 0)
            if f.get('id'):
                if own: c.execute("update pitches set name=?,size=?,price=?,evening_price=?,active=? where id=? and owner_id=?",base+(f['id'],own))
                else: c.execute("update pitches set name=?,size=?,price=?,evening_price=?,active=?,fee_override=? where id=?",base+(cp,f['id']))
            else: c.execute("insert into pitches(name,size,price,evening_price,active,owner_id) values(?,?,?,?,?,?)",base+(own or int(f['owner_id']),))
            return self.send(b"",303,"/admin/settings")
        if self.path=="/platform/owner":
            c.execute("insert into owners(name) values(?)",(f['name'],)); return self.send(b"",303,"/admin/settings")
        if self.path=="/platform/settle":
            r=c.execute("select sum(owner_cut) t from bookings where owner_id=? and day=? and status='confirmed' and settlement_id is null",(f['owner_id'],f['day'])).fetchone()
            if r['t'] is not None:
                sid=c.execute("insert into settlements(owner_id,period_start,period_end,owed,paid,paid_at,created) values(?,?,?,?,?,?,?)",(f['owner_id'],f['day'],f['day'],r['t'],r['t'],str(now()),str(now()))).lastrowid
                c.execute("update bookings set settlement_id=? where owner_id=? and day=? and status='confirmed' and settlement_id is null",(sid,f['owner_id'],f['day']))
            return self.send(b"",303,f"/platform?day={f['day']}")
        if self.path=="/platform/paid":
            c.execute("update settlements set paid=owed,paid_at=? where id=? and paid_at is null",(str(now()),f['id'])); return self.send(b"",303,"/platform")

if __name__=="__main__":
    init(); ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1]) if len(sys.argv)>1 else 8091),H).serve_forever()
