import json
import os
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "market_data.json")
PANEL_PASS = os.environ.get("PANEL_PASS", "admin123")
SESSION_COOKIE = "bourse_auth=ok_admin"

DEFAULT_CONFIG = {
    "start_price": 250000.0,
    "max_cap": 1000000000.0,
    "price_per_msg": 5000.0,
    "idle_penalty_amount": 20000.0,
    "idle_penalty_interval_min": 30,
    "timezone": "Asia/Damascus",
    "no_penalty_start_hour": 0,
    "no_penalty_end_hour": 12,
    "commands_enabled": {
        "stocks_list": True,
        "stock_info": True,
        "withdraw_share": True,
        "transfer_text": True,
        "idle_penalty": True,
    },
}

def load_market():
    if not os.path.exists(DATA_FILE):
        data = {
            "users": {},
            "stocks": {},
            "holdings": {},
            "invited_by": {},
            "redemptions": [],
            "log_channels": {},
            "individual_lots": {},
            "config": dict(DEFAULT_CONFIG),
        }
        save_market(data)
        return data

    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        data = {}

    cfg = data.get("config", {})
    if not isinstance(cfg, dict):
        cfg = {}
    merged = dict(DEFAULT_CONFIG)
    merged.update(cfg)
    cmds = dict(DEFAULT_CONFIG["commands_enabled"])
    if isinstance(cfg.get("commands_enabled"), dict):
        cmds.update(cfg["commands_enabled"])
    merged["commands_enabled"] = cmds
    data["config"] = merged

    for k, dv in [("users", {}), ("stocks", {}), ("holdings", {}), ("invited_by", {}), ("redemptions", []), ("log_channels", {}), ("individual_lots", {})]:
        data.setdefault(k, dv)
    return data

def save_market(data):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)

def render_login(err=""):
    err_html = f'<div class="err">{err}</div>' if err else ""
    return f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>دخول لوحة البورصة</title>
<style>
body{{font-family:Tahoma,Arial;background:#0f172a;color:#f8fafc;display:flex;align-items:center;justify-content:center;height:100vh;margin:0}}
.box{{background:#1e293b;padding:26px;border-radius:14px;width:90%;max-width:350px;box-shadow:0 10px 25px rgba(0,0,0,.4)}}
h2{{margin-top:0;color:#facc15;text-align:center}}
input{{width:100%;padding:12px;margin:10px 0 16px;border-radius:8px;border:1px solid #334155;background:#0f172a;color:#fff;box-sizing:border-box}}
button{{width:100%;padding:12px;border:none;border-radius:8px;background:#eab308;color:#0f172a;font-weight:bold;cursor:pointer}}
.err{{color:#f87171;margin-bottom:12px;text-align:center}}
</style></head><body>
<div class="box"><h2>لوحة تحكم البورصة</h2>{err_html}
<form method="post" action="/login"><label>كلمة مرور الإدارة</label>
<input type="password" name="password" required autofocus><button type="submit">دخول</button></form></div></body></html>"""

def render_dashboard(data, msg=""):
    cfg = data["config"]
    cmds = cfg["commands_enabled"]
    stocks = data.get("stocks", {})
    msg_html = f'<div class="msg">{msg}</div>' if msg else ""

    lots_map = data.setdefault("individual_lots", {})
    for uid, st in stocks.items():
        if isinstance(st, dict) and not st.get("withdrawn"):
            cnt = int(st.get("shares_count", 0))
            existing = [x for x in lots_map.get(str(uid), []) if str(x.get("owner_id")) == str(uid)]
            if cnt > 0 and len(existing) == 0:
                lots_map.setdefault(str(uid), [])
                for i in range(cnt):
                    lots_map[str(uid)].append({
                        "id": f"{uid}_init_{i}",
                        "owner_id": str(uid),
                        "price": float(st.get("price", cfg["start_price"])),
                        "withdrawn": False,
                    })

    rows = []
    total_individual_count = 0
    for holder_uid, user_lots in lots_map.items():
        if not isinstance(user_lots, list):
            continue
        for idx, lot in enumerate(user_lots, start=1):
            total_individual_count += 1
            owner_uid = str(lot.get("owner_id", holder_uid))
            lot_id = str(lot.get("id", f"{holder_uid}_{idx}"))
            p = int(float(lot.get("price", cfg["start_price"])))
            st_owner = stocks.get(owner_uid, {})
            m = int(st_owner.get("msgs", 0))
            stt = "مسحوب" if lot.get("withdrawn") else "نشط"
            holder_label = f"{holder_uid} (سهم #{idx})" if holder_uid == owner_uid else f"{holder_uid} (من {owner_uid} #{idx})"
            rows.append(f"""<tr><td>{holder_label}</td><td>{stt}</td><td>{p:,}</td><td>1</td><td>{m}</td><td>
            <form method="post" action="/update-lot" style="display:flex;gap:6px;flex-wrap:wrap">
                <input type="hidden" name="holder_uid" value="{holder_uid}">
                <input type="hidden" name="lot_id" value="{lot_id}">
                <input class="sm" type="number" name="price" value="{p}">
                <button class="btn warn" type="submit">تحديث</button>
                <button class="btn out" type="submit" name="action" value="delete">حذف</button>
            </form></td></tr>""")

    if False:
        rows.append(f"""<tr>
          <td>{uid}</td><td>{p:,}</td><td>{c}</td><td>{m}</td><td>{stt}</td>
          <td><form method="post" action="/update-stock" style="display:flex;gap:6px;flex-wrap:wrap">
            <input type="hidden" name="uid" value="{uid}">
            <input class="sm" type="number" name="price" value="{p}">
            <input class="sm" type="number" name="shares_count" value="{c}">
            <button class="btn warn" type="submit">تحديث</button>
          </form></td></tr>""")
    rows_html = "".join(rows) if rows else '<tr><td colspan="6">لا توجد أسهم مسجلة حالياً.</td></tr>'

    def chk(name, label, val):
        c_attr = "checked" if val else ""
        return f'<label class="chk"><input type="checkbox" name="{name}" {c_attr}> {label}</label>'

    return f"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>لوحة التحكم الكاملة - البورصة</title>
<style>
body{{font-family:Tahoma,Arial;background:#0f172a;color:#f8fafc;margin:0;padding:14px}}
.wrap{{max-width:960px;margin:0 auto}}
.top{{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}}
h1{{margin:0;color:#facc15;font-size:20px}}
.card{{background:#1e293b;border:1px solid #334155;border-radius:12px;padding:16px;margin-bottom:16px}}
.card h2{{margin-top:0;font-size:17px;color:#38bdf8;border-bottom:1px solid #334155;padding-bottom:8px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}}
label{{display:block;font-size:13px;color:#cbd5e1;margin-bottom:4px}}
input{{width:100%;padding:9px;border-radius:8px;border:1px solid #475569;background:#0f172a;color:#fff;box-sizing:border-box}}
.checks{{display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:8px;margin-top:10px}}
.chk{{background:#0f172a;padding:9px;border-radius:8px;border:1px solid #334155;display:flex;align-items:center;gap:8px}}
.chk input{{width:auto;margin:0}}
.btn{{background:#22c55e;color:#052e16;font-weight:bold;border:none;padding:10px 18px;border-radius:8px;cursor:pointer}}
.warn{{background:#facc15;color:#0f172a;padding:6px 12px}}
.out{{background:#ef4444;color:#fff;text-decoration:none;padding:8px 12px;border-radius:8px;font-size:13px}}
.msg{{background:#14532d;color:#bbf7d0;padding:11px;border-radius:9px;margin-bottom:14px;border:1px solid #22c55e}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{border-bottom:1px solid #334155;padding:8px 6px;text-align:right}}
th{{color:#facc15}}.sm{{width:105px;padding:6px}}
</style></head><body><div class="wrap">
<div class="top"><h1>لوحة تحكم البورصة والأسهم</h1><a class="out" href="/logout">خروج</a></div>
{msg_html}
<form method="post" action="/save-settings">
<div class="card"><h2>الأسعار والحدود وخصم عدم التفاعل</h2><div class="grid">
<div><label>السعر الابتدائي للسهم</label><input type="number" name="start_price" value="{int(cfg['start_price'])}"></div>
<div><label>السقف الأقصى للسهم</label><input type="number" name="max_cap" value="{int(cfg['max_cap'])}"></div>
<div><label>زيادة السعر لكل رسالة</label><input type="number" name="price_per_msg" value="{int(cfg['price_per_msg'])}"></div>
<div><label>خصم عدم التفاعل (كريدت)</label><input type="number" name="idle_penalty_amount" value="{int(cfg['idle_penalty_amount'])}"></div>
<div><label>فترة الخصم (بالدقائق)</label><input type="number" name="idle_penalty_interval_min" value="{int(cfg['idle_penalty_interval_min'])}"></div>
<div><label>المنطقة الزمنية</label><input type="text" name="timezone" value="{cfg['timezone']}"></div>
<div><label>بداية إيقاف الخصم (ساعة 0-23)</label><input type="number" min="0" max="23" name="no_penalty_start_hour" value="{int(cfg['no_penalty_start_hour'])}"></div>
<div><label>نهاية إيقاف الخصم (ساعة 0-23)</label><input type="number" min="0" max="23" name="no_penalty_end_hour" value="{int(cfg['no_penalty_end_hour'])}"></div>
</div></div>
<div class="card"><h2>تفعيل / تعطيل الأوامر</h2><div class="checks">
{chk("cmd_stocks_list", "قائمة /اسهم", cmds.get("stocks_list", True))}
{chk("cmd_stock_info", "تفاصيل /سهم", cmds.get("stock_info", True))}
{chk("cmd_withdraw_share", "أمر /سحب_سهم", cmds.get("withdraw_share", True))}
{chk("cmd_transfer_text", "التحويل النصي", cmds.get("transfer_text", True))}
{chk("cmd_idle_penalty", "خصم عدم التفاعل", cmds.get("idle_penalty", True))}
</div><div style="margin-top:14px"><button class="btn" type="submit">حفظ الإعدادات</button></div></div>
</form>
<div class="card"><h2>الأسهم المسجلة ({total_individual_count})</h2>
<table><thead><tr><th>ID المالك</th><th>السعر</th><th>العدد</th><th>الرسائل</th><th>الحالة</th><th>تعديل</th></tr></thead>
<tbody>{rows_html}</tbody></table></div></div></body></html>"""

class Handler(BaseHTTPRequestHandler):
    def is_authed(self):
        return SESSION_COOKIE in self.headers.get("Cookie", "")

    def send_html(self, html, cookie=None):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, loc, cookie=None):
        self.send_response(302)
        self.send_header("Location", loc)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/logout":
            return self.redirect("/login", "bourse_auth=; Max-Age=0; Path=/")
        if parsed.path == "/login":
            return self.send_html(render_login())
        if not self.is_authed():
            return self.redirect("/login")
        qs = urllib.parse.parse_qs(parsed.query)
        msg = qs.get("msg", [""])[0]
        self.send_html(render_dashboard(load_market(), msg=msg))

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8", errors="ignore")
        form = {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

        if self.path == "/login":
            if form.get("password") == PANEL_PASS:
                return self.redirect("/", f"{SESSION_COOKIE}; Path=/")
            return self.send_html(render_login("كلمة المرور غير صحيحة"))

        if not self.is_authed():
            return self.redirect("/login")

        data = load_market()
        if self.path == "/update-lot":
            data = load_market()
            h_uid = str(form.get("holder_uid", ""))
            l_id = str(form.get("lot_id", ""))
            act = form.get("action", "save")
            lots_list = data.get("individual_lots", {}).get(h_uid, [])
            new_list = []
            for lot in lots_list:
                if str(lot.get("id")) == l_id:
                    if act == "delete":
                        o_uid = str(lot.get("owner_id", h_uid))
                        if o_uid in data.get("stocks", {}):
                            cur_c = int(data["stocks"][o_uid].get("shares_count", 0))
                            data["stocks"][o_uid]["shares_count"] = max(0, cur_c - 1)
                        continue
                    else:
                        lot["price"] = max(0.0, float(form.get("price", lot.get("price", 250000))))
                new_list.append(lot)
            if h_uid in data.get("individual_lots", {}):
                data["individual_lots"][h_uid] = new_list
            save_market(data)
            return self.redirect("/?msg=تم+تحديث+السهم+بنجاح")

        if self.path == "/save-settings":
            cfg = data["config"]
            max_cap = max(1.0, float(form.get("max_cap") or 1000000000))
            cfg["max_cap"] = max_cap
            cfg["start_price"] = max(0.0, min(max_cap, float(form.get("start_price") or 250000)))
            cfg["price_per_msg"] = max(0.0, min(max_cap, float(form.get("price_per_msg") or 5000)))
            cfg["idle_penalty_amount"] = max(0.0, min(max_cap, float(form.get("idle_penalty_amount") or 20000)))
            cfg["idle_penalty_interval_min"] = max(1, int(float(form.get("idle_penalty_interval_min") or 30)))
            cfg["timezone"] = (form.get("timezone") or "Asia/Damascus").strip()
            cfg["no_penalty_start_hour"] = max(0, min(23, int(float(form.get("no_penalty_start_hour") or 0))))
            cfg["no_penalty_end_hour"] = max(0, min(23, int(float(form.get("no_penalty_end_hour") or 12))))
            cfg["commands_enabled"] = {
                "stocks_list": "cmd_stocks_list" in form,
                "stock_info": "cmd_stock_info" in form,
                "withdraw_share": "cmd_withdraw_share" in form,
                "transfer_text": "cmd_transfer_text" in form,
                "idle_penalty": "cmd_idle_penalty" in form,
            }
            save_market(data)
            return self.redirect("/?msg=" + urllib.parse.quote("تم حفظ الإعدادات بنجاح"))

        if self.path == "/update-stock":
            uid = form.get("uid", "")
            if uid in data.get("stocks", {}) and isinstance(data["stocks"][uid], dict):
                max_cap = float(data["config"].get("max_cap", 1000000000))
                data["stocks"][uid]["price"] = max(0.0, min(max_cap, float(form.get("price") or 250000)))
                data["stocks"][uid]["shares_count"] = max(0, int(float(form.get("shares_count") or 0)))
                save_market(data)
            return self.redirect("/?msg=" + urllib.parse.quote(f"تم تحديث السهم {uid}"))

        self.redirect("/")

if __name__ == "__main__":
    port = int(os.environ.get("PANEL_PORT") or os.environ.get("SERVER_PORT") or "25050")
    print(f"Dashboard running on http://127.0.0.1:{port}")
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()
