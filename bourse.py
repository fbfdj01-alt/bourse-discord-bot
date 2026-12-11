import json
import os
import time
from datetime import datetime, timezone, timedelta
import discord
from discord import app_commands
from discord.ext import commands

DATA_FILE = "market_data.json"
TOKEN = os.getenv("DISCORD_TOKEN")

# توقيت سوريا (UTC+3) وفترة النوم (12 منتصف الليل إلى 6 صباحاً)
SYRIA_TZ = timezone(timedelta(hours=3))
SLEEP_START_HOUR = 0   # 12:00 منتصف الليل
SLEEP_END_HOUR = 6     # 06:00 صباحاً

# === إعدادات الكريدت والأسهم ===
START_CREDITS = 250_000.0
START_SHARE_PRICE = 250_000.0
MIN_SHARE_PRICE = 50_000.0
MAX_SHARE_PRICE = 1_000_000_000.0

MSG_COOLDOWN = 15               # فاصل زمني بين الرسائل المحتسبة (بالثواني)
MSG_SHARE_GAIN = 10_000.0       # +10,000 كريدت لقيمة السهم عند كل رسالة
IDLE_SECONDS = 1800             # 30 دقيقة (نصف ساعة)
IDLE_SHARE_LOSS = 50_000.0      # -50,000 كريدت عند الخمول نصف ساعة

# === إعدادات الدعوات (Invites) ===
INVITE_JOIN_BONUS = 50_000.0    # +50,000 كريدت لصاحب الدعوة عند دخول عضو جديد
INVITED_MSG_BONUS = 2_500.0     # +2,500 كريدت لصاحب الدعوة لكل رسالة من المدعو

# === جوائز المتجر (الاسترداد بسحب السهم) ===
REWARDS = {
    "wheel_5": {
        "label": "5 لفات عجلة",
        "min_price": 100_000_000.0,
        "max_price": None,
    },
    "nitro_link": {
        "label": "نيترو رابط",
        "min_price": 500_000_000.0,
        "max_price": 700_000_000.0,
    },
    "custom_pkg": {
        "label": "بكج مخصص من الإدارة (ملزم بالقبول)",
        "min_price": 1_000_000_000.0,
        "max_price": None,
    },
}

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.invites = True

bot = commands.Bot(command_prefix="!", intents=intents)
invite_cache: dict[int, dict[str, int]] = {}


def load_data() -> dict:
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("log_channels", {})
            data.setdefault("holdings", {})
            return data
    return {
        "users": {},
        "stocks": {},
        "holdings": {},
        "invited_by": {},
        "redemptions": [],
        "log_channels": {},
    }



def only_admin_added_stocks(data: dict) -> None:
    if not isinstance(data.get("stocks"), dict):
        data["stocks"] = {}
        return
    valid = {}
    for uid, info in data["stocks"].items():
        if isinstance(info, dict) and info.get("added_by_admin") is True and int(info.get("shares_count", 0)) > 0:
            valid[uid] = info
    data["stocks"] = valid


def cap_share_price(price: float) -> float:
    return min(MAX_SHARE_PRICE, round(float(price), 2))


def get_user_total_shares(data: dict, uid: str) -> int:
    uid = str(uid)
    direct = int(data.get("stocks", {}).get(uid, {}).get("shares_count", 0))
    held = 0
    for _, h_map in data.get("holdings", {}).items():
        if isinstance(h_map, dict):
            held += int(h_map.get(uid, 0))
    return max(0, direct + held)

def get_user_held_for_owner(data: dict, holder_uid: str, owner_uid: str) -> int:
    holder_uid, owner_uid = str(holder_uid), str(owner_uid)
    if holder_uid == owner_uid:
        return int(data.get("stocks", {}).get(owner_uid, {}).get("shares_count", 0))
    return int(data.get("holdings", {}).get(holder_uid, {}).get(owner_uid, 0))


def get_all_stock_holders_view(data: dict) -> dict:
    stocks = data.get("stocks", {})
    holdings = data.get("holdings", {})
    view = {}
    for owner_id, st in stocks.items():
        if isinstance(st, dict) and not st.get("withdrawn"):
            cnt = int(st.get("shares_count", 0))
            if cnt > 0:
                view[str(owner_id)] = {
                    "price": min(1_000_000_000.0, float(st.get("price", START_SHARE_PRICE))),
                    "count": cnt,
                    "active": True,
                }
    for holder_id, h_map in holdings.items():
        if not isinstance(h_map, dict):
            continue
        for src_owner_id, qty in h_map.items():
            qty = int(qty or 0)
            if qty <= 0:
                continue
            src_st = stocks.get(str(src_owner_id), {})
            p_val = min(1_000_000_000.0, float(src_st.get("price", START_SHARE_PRICE)))
            hid = str(holder_id)
            if hid not in view:
                view[hid] = {"price": p_val, "count": qty, "active": True}
            else:
                # إذا كان موجوداً أصلاً في stocks، نضيف المحول إليه فقط إذا لم يكن محسوباً
                if hid != str(src_owner_id):
                    view[hid]["count"] += qty
    return view



def sync_individual_lots_from_legacy(data: dict) -> None:
    lots = data.setdefault("individual_lots", {})
    stocks = data.get("stocks", {})
    now = time.time()
    for uid, st in stocks.items():
        if not isinstance(st, dict) or st.get("withdrawn"):
            continue
        cnt = max(0, int(st.get("shares_count", 0)))
        uid_lots = [x for x in lots.get(str(uid), []) if str(x.get("owner_id")) == str(uid)]
        if cnt > 0 and len(uid_lots) == 0:
            lots.setdefault(str(uid), [])
            p = min(MAX_SHARE_PRICE, round(float(st.get("price", START_SHARE_PRICE)), 2))
            for idx in range(cnt):
                lots[str(uid)].append({
                    "id": f"{uid}_{int(now)}_{idx}",
                    "owner_id": str(uid),
                    "from_id": "admin",
                    "price": p,
                    "created_at": now,
                    "last_active_ts": now,
                    "last_idle_check_ts": now,
                    "withdrawn": False,
                    "mode": "individual",
                })

def record_individual_share_transfer(data: dict, from_uid: str, to_uid: str, owner_uid: str, qty: int, price: float) -> None:
    from_uid, to_uid, owner_uid = str(from_uid), str(to_uid), str(owner_uid)
    qty = max(0, int(qty))
    if qty <= 0:
        return
    safe_price = min(1_000_000_000.0, round(float(price), 2))
    data.setdefault("individual_lots", {})
    data["individual_lots"].setdefault(to_uid, [])
    for _ in range(qty):
        data["individual_lots"][to_uid].append({
            "owner_id": owner_uid,
            "from_id": from_uid,
            "price": safe_price,
            "mode": "individual",
        })


def expand_individual_shares_for_view(data: dict) -> list:
    sync_individual_lots_from_legacy(data)
    lots = data.get("individual_lots", {})
    items = []
    for holder_id, user_lots in lots.items():
        if not isinstance(user_lots, list):
            continue
        for idx, lot in enumerate(user_lots, start=1):
            if lot.get("withdrawn"):
                continue
            items.append({
                "lot_id": lot.get("id", f"{holder_id}_{idx}"),
                "holder_id": str(holder_id),
                "owner_id": str(lot.get("owner_id", holder_id)),
                "price": min(MAX_SHARE_PRICE, round(float(lot.get("price", START_SHARE_PRICE)), 2)),
                "index": idx,
                "active": True,
            })
    if items:
        return items
    items = []
    stocks = data.get("stocks", {})
    holdings = data.get("holdings", {})

    for owner_id, st in stocks.items():
        if not isinstance(st, dict) or st.get("withdrawn"):
            continue
        cnt = max(0, int(st.get("shares_count", 0)))
        price = min(1_000_000_000.0, round(float(st.get("price", START_SHARE_PRICE)), 2))
        for i in range(cnt):
            items.append({
                "holder_id": str(owner_id),
                "owner_id": str(owner_id),
                "price": price,
                "index": i + 1,
                "active": True,
            })

    for holder_id, h_map in holdings.items():
        if not isinstance(h_map, dict):
            continue
        for src_owner_id, qty in h_map.items():
            qty = max(0, int(qty or 0))
            if qty <= 0 or str(holder_id) == str(src_owner_id):
                continue
            src_st = stocks.get(str(src_owner_id), {})
            if isinstance(src_st, dict) and src_st.get("withdrawn"):
                continue
            price = min(1_000_000_000.0, round(float(src_st.get("price", START_SHARE_PRICE)), 2))
            for i in range(qty):
                items.append({
                    "holder_id": str(holder_id),
                    "owner_id": str(src_owner_id),
                    "price": price,
                    "index": i + 1,
                    "active": True,
                })

    return items


def get_combined_shares_for_user(data: dict, holder_uid: str, owner_uid: str) -> int:
    holder_uid, owner_uid = str(holder_uid), str(owner_uid)
    h_cnt = int(data.get("holdings", {}).get(holder_uid, {}).get(owner_uid, 0))
    s_cnt = int(data.get("stocks", {}).get(owner_uid, {}).get("shares_count", 0)) if holder_uid == owner_uid else 0
    # في حال كانت الأسهم مسجلة في stocks لصاحبها أو في holdings لحاملها
    if holder_uid == owner_uid:
        return max(s_cnt, h_cnt)
    return h_cnt

def deduct_combined_shares(data: dict, holder_uid: str, owner_uid: str, qty: int) -> bool:
    holder_uid, owner_uid = str(holder_uid), str(owner_uid)
    qty = int(qty)
    avail = get_combined_shares_for_user(data, holder_uid, owner_uid)
    if qty <= 0 or avail < qty:
        return False

    rem = qty
    holdings = data.setdefault("holdings", {}).setdefault(holder_uid, {})
    h_cur = int(holdings.get(owner_uid, 0))
    if h_cur > 0:
        take_h = min(h_cur, rem)
        new_h = h_cur - take_h
        if new_h > 0:
            holdings[owner_uid] = new_h
        else:
            holdings.pop(owner_uid, None)
        rem -= take_h

    if rem > 0 and holder_uid == owner_uid and owner_uid in data.get("stocks", {}):
        st = data["stocks"][owner_uid]
        s_cur = int(st.get("shares_count", 0))
        st["shares_count"] = max(0, s_cur - rem)
        rem = 0

    # مزامنة shares_count إذا كان المالك يسحب من أسهمه
    if holder_uid == owner_uid and owner_uid in data.get("stocks", {}):
        st = data["stocks"][owner_uid]
        new_total = max(0, avail - qty)
        st["shares_count"] = new_total
        if new_total == 0:
            holdings.pop(owner_uid, None)

    return True


def get_real_user_shares(data: dict, holder_uid: str, owner_uid: str) -> int:
    holder_uid, owner_uid = str(holder_uid), str(owner_uid)
    h_cnt = int(data.get("holdings", {}).get(holder_uid, {}).get(owner_uid, 0))
    s_cnt = int(data.get("stocks", {}).get(owner_uid, {}).get("shares_count", 0)) if holder_uid == owner_uid else 0
    if holder_uid == owner_uid:
        return max(s_cnt, h_cnt)
    return h_cnt

def spend_real_user_shares(data: dict, holder_uid: str, owner_uid: str, qty: int) -> bool:
    holder_uid, owner_uid = str(holder_uid), str(owner_uid)
    qty = int(qty)
    avail = get_real_user_shares(data, holder_uid, owner_uid)
    if qty <= 0 or avail < qty:
        return False
    new_total = max(0, avail - qty)
    holdings = data.setdefault("holdings", {}).setdefault(holder_uid, {})
    if new_total > 0:
        holdings[owner_uid] = new_total
    else:
        holdings.pop(owner_uid, None)
    if holder_uid == owner_uid and owner_uid in data.get("stocks", {}):
        data["stocks"][owner_uid]["shares_count"] = new_total
    return True


from datetime import datetime
from zoneinfo import ZoneInfo

def is_syria_no_penalty_window(start_hour: int = 0, end_hour: int = 12) -> bool:
    now_sy = datetime.now(ZoneInfo("Asia/Damascus"))
    h = now_sy.hour
    if start_hour <= end_hour:
        return start_hour <= h < end_hour
    return h >= start_hour or h < end_hour


IDLE_PENALTY_INTERVAL_SEC = 1800  # كل 30 دقيقة (نصف ساعة)
IDLE_PENALTY_AMOUNT = 20000.0     # خصم 20,000 كريدت لكل فترة عدم تفاعل

def apply_half_hour_idle_penalty(data: dict, now_ts: float = None) -> None:
    import time
    if now_ts is None:
        now_ts = time.time()
    if "is_syria_no_penalty_window" in globals() and is_syria_no_penalty_window():
        return

    stocks = data.get("stocks", {})
    if not isinstance(stocks, dict):
        return

    for uid, st in stocks.items():
        if not isinstance(st, dict) or st.get("withdrawn"):
            continue
        last_act = float(st.get("last_activity_ts", st.get("last_msg_ts", now_ts)))
        last_pen = float(st.get("last_idle_penalty_ts", last_act))
        elapsed = now_ts - max(last_act, last_pen)
        if elapsed >= IDLE_PENALTY_INTERVAL_SEC:
            steps = int(elapsed // IDLE_PENALTY_INTERVAL_SEC)
            cur_price = float(st.get("price", globals().get("START_SHARE_PRICE", 220000)))
            new_price = max(0.0, min(1_000_000_000.0, round(cur_price - (steps * IDLE_PENALTY_AMOUNT), 2)))
            st["price"] = new_price
            st["last_idle_penalty_ts"] = last_pen + (steps * IDLE_PENALTY_INTERVAL_SEC)

def save_data(data: dict) -> None:
    if not isinstance(data.get("stocks"), dict):
        data["stocks"] = {}
    data["stocks"] = {
        uid: info for uid, info in data["stocks"].items()
        if isinstance(info, dict)
        and info.get("added_by_admin") is True
        and int(info.get("shares_count", 0)) > 0
    }
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def syria_now() -> datetime:
    return datetime.now(SYRIA_TZ)


def is_syria_sleep_time(ts: float | None = None) -> bool:
    dt = datetime.fromtimestamp(ts, SYRIA_TZ) if ts is not None else syria_now()
    return SLEEP_START_HOUR <= dt.hour < SLEEP_END_HOUR


def syria_today_str() -> str:
    return syria_now().strftime("%Y-%m-%d")


def count_awake_idle_periods(start_ts: float, end_ts: float) -> int:
    if end_ts - start_ts < IDLE_SECONDS:
        return 0
    periods = 0
    cursor = start_ts
    while cursor + IDLE_SECONDS <= end_ts:
        mid_ts = cursor + (IDLE_SECONDS / 2)
        if not is_syria_sleep_time(mid_ts):
            periods += 1
        cursor += IDLE_SECONDS
    return periods


def ensure_user(data: dict, uid: str, create_stock: bool = False) -> None:
    now = time.time()
    data.setdefault("users", {})
    data.setdefault("stocks", {})
    data.setdefault("holdings", {})
    if uid not in data["users"]:
        data["users"][uid] = {
            "credits": START_CREDITS,
            "last_msg_ts": 0.0,
            "last_active_ts": now,
            "last_idle_check_ts": now,
            "last_dm_warn_date": "",
        }
    else:
        data["users"][uid].setdefault("last_dm_warn_date", "")
    if create_stock and uid not in data["stocks"]:
        data["stocks"][uid] = {
            "price": START_SHARE_PRICE,
            "shares_count": 0,
            "msgs": 0,
            "invited_msgs": 0,
            "withdrawn": False,
            "withdrawn_at": None,
            "added_by_admin": True,
        }
    data["holdings"].setdefault(uid, {})

def total_held_shares_of_owner(data: dict, owner_uid: str) -> int:
    total = 0
    for buyer_map in data.get("holdings", {}).values():
        total += int(buyer_map.get(owner_uid, 0))
    return total


async def send_log_embed(guild: discord.Guild | None, data: dict, title: str, desc: str, color: discord.Color) -> None:
    if not guild:
        return
    ch_id = data.get("log_channels", {}).get(str(guild.id))
    if not ch_id:
        return
    channel = guild.get_channel(int(ch_id))
    if isinstance(channel, discord.TextChannel):
        try:
            embed = discord.Embed(title=title, description=desc, color=color, timestamp=syria_now())
            await channel.send(embed=embed)
        except discord.Forbidden:
            pass


async def send_daily_idle_dm(uid: str, data: dict, old_price: float, new_price: float) -> None:
    today = syria_today_str()
    if data["users"][uid].get("last_dm_warn_date") == today:
        return
    data["users"][uid]["last_dm_warn_date"] = today
    user = bot.get_user(int(uid))
    if user is None:
        try:
            user = await bot.fetch_user(int(uid))
        except Exception:
            return
    try:
        await user.send(
            f"⚠️ **تنبيه خمول الأسهم**\n"
            f"بسبب توقفك عن التفاعل لمدة 30 دقيقة، انخفضت قيمة سهمك من **{old_price:,.0f}** إلى **{new_price:,.0f}** كريدت.\n"
            f"تفاعل في السيرفر لرفع قيمة سهمك مجدداً! *(هذا التنبيه يصلك مرة واحدة يومياً فقط)*."
        )
    except Exception:
        pass


async def apply_idle_penalty_guard_check():
    return is_syria_no_penalty_window()

async def apply_idle_penalty(data: dict, uid: str, guild: discord.Guild | None = None) -> bool:
    ensure_user(data, uid, create_stock=False)
    if uid not in data["stocks"]:
        return False
    stock = data["stocks"][uid]
    if stock.get("withdrawn"):
        return False

    now = time.time()
    last_check = data["users"][uid].get("last_idle_check_ts", now)
    last_active = data["users"][uid].get("last_active_ts", now)
    baseline = max(last_check, last_active)

    if now - baseline < IDLE_SECONDS:
        return False

    total_ticks = int((now - baseline) // IDLE_SECONDS)
    awake_periods = count_awake_idle_periods(baseline, now)
    data["users"][uid]["last_idle_check_ts"] = baseline + (total_ticks * IDLE_SECONDS)

    if awake_periods <= 0:
        return True

    old_price = float(stock["price"])
    loss = awake_periods * IDLE_SHARE_LOSS
    new_price = max(MIN_SHARE_PRICE, round(old_price - loss, 2))
    stock["price"] = new_price
    for _h_lots in data.get("individual_lots", {}).values():
        if isinstance(_h_lots, list):
            for _lot in _h_lots:
                if str(_lot.get("owner_id")) == str(uid) and not _lot.get("withdrawn"):
                    _lot_base = max(float(_lot.get("last_idle_check_ts", now)), float(_lot.get("last_active_ts", now)), float(_lot.get("created_at", now)))
                    if now - _lot_base >= IDLE_SECONDS:
                        _lot_ticks = int((now - _lot_base) // IDLE_SECONDS)
                        _lot_awake = count_awake_idle_periods(_lot_base, now)
                        _lot["last_idle_check_ts"] = _lot_base + (_lot_ticks * IDLE_SECONDS)
                        if _lot_awake > 0:
                            _lp = float(_lot.get("price", START_SHARE_PRICE))
                            _lot["price"] = max(MIN_SHARE_PRICE, round(_lp - (_lot_awake * IDLE_SHARE_LOSS), 2))

    if new_price < old_price:
        await send_daily_idle_dm(uid, data, old_price, new_price)
        await send_log_embed(
            guild,
            data,
            "📉 انخفاض قيمة سهم بسبب الخمول",
            f"العضو: <@{uid}>\nالسعر السابق: **{old_price:,.0f}** كريدت\nالسعر الحالي: **{new_price:,.0f}** كريدت",
            discord.Color.red(),
        )
    return True


async def refresh_guild_invites(guild: discord.Guild) -> None:
    try:
        invites = await guild.invites()
        invite_cache[guild.id] = {inv.code: (inv.uses or 0) for inv in invites}
    except discord.Forbidden:
        invite_cache[guild.id] = {}



@bot.event
async def on_invite_create(invite: discord.Invite):
    if invite.guild:
        invite_cache.setdefault(invite.guild.id, {})[invite.code] = invite.uses or 0


@bot.event
async def on_invite_delete(invite: discord.Invite):
    if invite.guild and invite.guild.id in invite_cache:
        invite_cache[invite.guild.id].pop(invite.code, None)


@bot.event
async def on_member_join(member: discord.Member):
    if member.bot or not member.guild:
        return

    guild = member.guild
    old_map = invite_cache.get(guild.id, {})
    inviter_id: str | None = None

    try:
        current_invites = await guild.invites()
        new_map: dict[str, int] = {}
        for inv in current_invites:
            uses = inv.uses or 0
            new_map[inv.code] = uses
            if uses > old_map.get(inv.code, 0) and inv.inviter and not inv.inviter.bot:
                inviter_id = str(inv.inviter.id)
        invite_cache[guild.id] = new_map
    except discord.Forbidden:
        return

    if not inviter_id or inviter_id == str(member.id):
        return

    data = load_data()
    invited_uid = str(member.id)
    ensure_user(data, inviter_id)
    ensure_user(data, invited_uid)
    await apply_idle_penalty(data, inviter_id, guild)

    if invited_uid not in data["invited_by"]:
        data["invited_by"][invited_uid] = inviter_id
        if inviter_id in data["stocks"] and not data["stocks"][inviter_id].get("withdrawn"):
            old_p = float(data["stocks"][inviter_id]["price"])
            new_p = cap_share_price(old_p + INVITE_JOIN_BONUS)
            data["stocks"][inviter_id]["price"] = new_p
            await send_log_embed(
                guild,
                data,
                "📈 ارتفاع سهم (دعوة عضو جديد)",
                f"صاحب الدعوة: <@{inviter_id}>\nالعضو الجديد: {member.mention}\nالزيادة: **+{INVITE_JOIN_BONUS:,.0f}** كريدت\nقيمة السهم الآن: **{new_p:,.0f}** كريدت",
                discord.Color.green(),
            )
        save_data(data)




@bot.tree.command(name="اضافة_سهم", description="إضافة عدد أسهم (1، 2، 3...) لعضو أو لمشتري أسهم منه")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    owner="العضو صاحب السهم",
    amount="عدد الأسهم المراد إضافتها (مثال: 1 أو 2 أو 3)",
    buyer="اختياري: العضو المشتري للأسهم لإضافتها في حيازته"
)
async def add_share_cmd(
    interaction: discord.Interaction,
    owner: discord.Member,
    amount: app_commands.Range[int, 1, 1000],
    buyer: discord.Member | None = None,
):
    if owner.bot or (buyer and buyer.bot):
        await interaction.response.send_message("❌ لا يمكن التعامل مع البوتات.", ephemeral=True)
        return

    data = load_data()
    owner_uid = str(owner.id)
    sync_individual_lots_from_legacy(data)
    ensure_user(data, owner_uid, create_stock=True)
    now_ts = time.time()
    data["users"][owner_uid]["last_active_ts"] = now_ts
    data["users"][owner_uid]["last_idle_check_ts"] = now_ts

    stock = data["stocks"][owner_uid]
    if stock.get("withdrawn"):
        stock["withdrawn"] = False
        stock["withdrawn_at"] = None

    stock["added_by_admin"] = True
    stock["added_by_admin"] = True
    stock["shares_count"] = int(stock.get("shares_count", 0)) + int(amount)
    target_holder = str(buyer.id) if buyer else owner_uid
    data.setdefault("individual_lots", {}).setdefault(target_holder, [])
    now_lot_ts = time.time()
    for i in range(int(amount)):
        data["individual_lots"][target_holder].append({
            "id": f"{owner_uid}_{int(now_lot_ts*1000)}_{i}",
            "owner_id": owner_uid,
            "from_id": "admin",
            "price": float(START_SHARE_PRICE),
            "created_at": now_lot_ts,
            "last_active_ts": now_lot_ts,
            "last_idle_check_ts": now_lot_ts,
            "withdrawn": False,
            "mode": "individual",
        })

    if buyer:
        buyer_uid = str(buyer.id)
        ensure_user(data, buyer_uid)
        current_held = int(data["holdings"][buyer_uid].get(owner_uid, 0))
        data["holdings"][buyer_uid][owner_uid] = current_held + int(amount)
        target_msg = f"تمت إضافة **{amount}** سهم من أسهم {owner.mention} إلى حيازة {buyer.mention}."
    else:
        target_msg = f"تمت إضافة **{amount}** سهم إلى سهم {owner.mention}."

    save_data(data)

    await send_log_embed(
        interaction.guild,
        data,
        "➕ إضافة أسهم",
        f"{target_msg}\nإجمالي عدد أسهم {owner.mention}: **{stock['shares_count']}**\nقيمة السهم: **{stock['price']:,.0f}** كريدت",
        discord.Color.green(),
    )
    await interaction.response.send_message(f"✅ {target_msg}")


@bot.tree.command(name="سحب_سهم", description="سحب عدد أسهم (1، 2، 3...) من عضو أو من مشتري أسهم")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(
    owner="العضو صاحب السهم",
    amount="عدد الأسهم المراد سحبها (مثال: 1 أو 2 أو 3)",
    buyer="اختياري: العضو المشتري لسحب الأسهم من حيازته"
)
async def remove_share_cmd(
    interaction: discord.Interaction,
    owner: discord.Member,
    amount: app_commands.Range[int, 1, 1000],
    buyer: discord.Member | None = None,
):
    if owner.bot or (buyer and buyer.bot):
        await interaction.response.send_message("❌ لا يمكن التعامل مع البوتات.", ephemeral=True)
        return

    data = load_data()
    owner_uid = str(owner.id)
    ensure_user(data, owner_uid, create_stock=True)
    await apply_idle_penalty(data, owner_uid, interaction.guild)

    stock = data["stocks"][owner_uid]
    current_total = int(stock.get("shares_count", 1))

    if buyer:
        buyer_uid = str(buyer.id)
        ensure_user(data, buyer_uid)
        held = int(data["holdings"][buyer_uid].get(owner_uid, 0))
        if held < amount:
            await interaction.response.send_message(
                f"❌ {buyer.mention} يملك فقط **{held}** سهم من أسهم {owner.mention} ولا يمكن سحب **{amount}**.",
                ephemeral=True,
            )
            return
        remaining_held = held - int(amount)
        if remaining_held > 0:
            data["holdings"][buyer_uid][owner_uid] = remaining_held
        else:
            data["holdings"][buyer_uid].pop(owner_uid, None)

        stock["shares_count"] = max(0, current_total - int(amount))
        target_msg = f"تم سحب **{amount}** سهم من حيازة {buyer.mention} (أسهم {owner.mention})."
    else:
        if current_total < amount:
            await interaction.response.send_message(
                f"❌ عدد أسهم {owner.mention} الحالي هو **{current_total}** فقط ولا يمكن سحب **{amount}**.",
                ephemeral=True,
            )
            return
        stock["shares_count"] = current_total - int(amount)
        target_msg = f"تم سحب **{amount}** سهم من سهم {owner.mention}."

    save_data(data)

    await send_log_embed(
        interaction.guild,
        data,
        "➖ سحب أسهم",
        f"{target_msg}\nإجمالي عدد أسهم {owner.mention} المتبقية: **{stock['shares_count']}**\nقيمة السهم: **{stock['price']:,.0f}** كريدت",
        discord.Color.orange(),
    )
    await interaction.response.send_message(f"✅ {target_msg}")


@bot.tree.command(name="تحديد_روم", description="تحديد روم إخطارات وحالة الأسهم عند الارتفاع والانخفاض")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(channel="الروم المخصصة لإرسال إخطارات الأسهم")
async def set_log_channel_cmd(interaction: discord.Interaction, channel: discord.TextChannel):
    if not interaction.guild:
        return
    data = load_data()
    data["log_channels"][str(interaction.guild.id)] = str(channel.id)
    save_data(data)
    await interaction.response.send_message(
        f"✅ تم تحديد روم {channel.mention} لاستقبال إخطارات الأسهم وحالتها عند الارتفاع والانخفاض."
    )


@bot.tree.command(name="اسهم", description="عرض قائمة الأسهم الموجودة في السيرفر وقيمة كل سهم بالكريدت")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
async def stocks_list_cmd(interaction: discord.Interaction):
    data = load_data()
    items = expand_individual_shares_for_view(data)
    if not items:
        await interaction.response.send_message("📭 لا توجد أسهم مسجلة حالياً.", ephemeral=True)
        return

    lines_out = []
    for i, it in enumerate(items, start=1):
        holder_id = it["holder_id"]
        owner_id = it["owner_id"]
        price_val = min(1_000_000_000.0, float(it["price"]))
        status_txt = "🟢 نشط" if it.get("active", True) else "🔴 مسحوب"
        if holder_id == owner_id:
            lines_out.append(f"`{i}.` <@{holder_id}> — **{price_val:,.0f}** كريدت | {status_txt}")
        else:
            lines_out.append(f"`{i}.` <@{holder_id}> *(سهم <@{owner_id}>)* — **{price_val:,.0f}** كريدت | {status_txt}")

    total_count = len(items)
    embed = discord.Embed(
        title="📊 قائمة الأسهم (بالكريدت)",
        description="\n".join(lines_out[:40]),
        color=discord.Color.gold(),
    )
    embed.set_footer(text=f"إجمالي الأسهم المسجلة: {total_count}")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="سهم", description="عرض تفاصيل سهم عضو محدد وقيمته بالكريدت")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(member="العضو المطلوب فحص سهمه")
async def single_share_cmd(interaction: discord.Interaction, member: discord.Member):
    if member.bot:
        await interaction.response.send_message("البوتات ليس لها أسهم.", ephemeral=True)
        return

    data = load_data()
    uid = str(member.id)
    ensure_user(data, uid)
    await apply_idle_penalty(data, uid, interaction.guild)
    save_data(data)

    st = data["stocks"][uid]
    status_txt = "🔒 مسحوب (تم الاسترداد)" if st.get("withdrawn") else "🟢 نشط"
    inviter_id = data["invited_by"].get(uid)
    inviter_txt = f"<@{inviter_id}>" if inviter_id else "دخول مباشر"
    held_total = total_held_shares_of_owner(data, uid)

    embed = discord.Embed(title=f"📈 سهم {member.display_name}", color=discord.Color.green())
    embed.add_field(name="قيمة السهم", value=f"**{st['price']:,.0f}** كريدت", inline=True)
    embed.add_field(name="الحالة", value=status_txt, inline=True)
    embed.add_field(name="دعاه", value=inviter_txt, inline=True)
    embed.add_field(name="عدد الأسهم", value=f"**{st.get('shares_count', 1)}**", inline=True)
    embed.add_field(name="الأسهم المشتراة/المملوكة عند الأعضاء", value=f"**{held_total}**", inline=True)
    embed.add_field(name="رسائل صاحبه", value=f"**{st['msgs']}**", inline=True)
    embed.add_field(name="رسائل المدعوين", value=f"**{st['invited_msgs']}**", inline=True)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="متجر", description="عرض إيمبد متجر الاسترداد بسحب السهم")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
async def store_cmd(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🏪 متجر الاسترداد (سحب السهم مقابل الجائزة)",
        description=(
            "عند الاسترداد يتم **سحب السهم نهائياً** مقابل الجائزة:\n\n"
            "🎡 **5 لفات عجلة** — قيمة السهم **100,000,000** كريدت (100 مليون) فأكثر.\n"
            "🚀 **نيترو رابط** — قيمة السهم بين **500,000,000** و **700,000,000** كريدت.\n"
            "📦 **بكج مخصص من الإدارة** — قيمة السهم **1,000,000,000** كريدت (1 مليار) فأكثر "
            "(تحدده الإدارة وعلى العضو القبول به مهما كان)."
        ),
        color=discord.Color.gold(),
    )
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="استرداد", description="استرداد جائزة من المتجر وسحب السهم نهائياً")
@app_commands.default_permissions(administrator=True)
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(reward="اختر الجائزة المناسبة لقيمة سهمك")
@app_commands.choices(reward=[
    app_commands.Choice(name="5 لفات عجلة (100 مليون+)", value="wheel_5"),
    app_commands.Choice(name="نيترو رابط (500 - 700 مليون)", value="nitro_link"),
    app_commands.Choice(name="بكج مخصص من الإدارة (1 مليار+)", value="custom_pkg"),
])
async def redeem_cmd(interaction: discord.Interaction, reward: app_commands.Choice[str]):
    data = load_data()
    uid = str(interaction.user.id)
    ensure_user(data, uid)
    await apply_idle_penalty(data, uid, interaction.guild)

    st = data["stocks"][uid]
    if st.get("withdrawn"):
        await interaction.response.send_message("تم سحب سهمك مسبقاً عند الاسترداد.", ephemeral=True)
        return

    price = float(st["price"])
    key = reward.value
    rule = REWARDS[key]

    eligible = (
        (key == "wheel_5" and price >= rule["min_price"])
        or (key == "nitro_link" and rule["min_price"] <= price <= rule["max_price"])
        or (key == "custom_pkg" and price >= rule["min_price"])
    )

    if not eligible:
        await interaction.response.send_message(
            f"❌ قيمة سهمك الحالية (**{price:,.0f}** كريدت) لا تطابق شروط **{rule['label']}**.",
            ephemeral=True,
        )
        return

    st["withdrawn"] = True
    st["withdrawn_at"] = time.time()
    data["redemptions"].append({
        "timestamp": time.time(),
        "user_id": uid,
        "reward_key": key,
        "reward_label": rule["label"],
        "stock_price": price,
        "withdrawn": True,
    })
    save_data(data)

    await send_log_embed(
        interaction.guild,
        data,
        "🔒 سحب سهم واسترداد جائزة",
        f"العضو: {interaction.user.mention}\nالجائزة: **{rule['label']}**\nقيمة السهم المسحوب: **{price:,.0f}** كريدت",
        discord.Color.gold(),
    )

    note = "\n⚠️ البكج تحدده الإدارة وأنت ملزم بالقبول به مهما كان." if key == "custom_pkg" else ""
    await interaction.response.send_message(
        f"✅ تم استرداد **{rule['label']}** وتم **سحب سهمك** نهائياً بقيمة (**{price:,.0f}** كريدت).{note}"
    )







@bot.tree.command(name="تحويل_سهم", description="تحويل عدد من أسهمك إلى عضو آخر بنفس القيمة تماماً")
@app_commands.describe(
    owner="صاحب السهم المراد تحويله",
    recipient="العضو المستلم للأسهم",
    amount="عدد الأسهم المراد تحويلها"
)
async def transfer_share_cmd(
    interaction: discord.Interaction,
    owner: discord.Member,
    recipient: discord.Member,
    amount: app_commands.Range[int, 1, 1000],
):
    if owner.bot or recipient.bot:
        await interaction.response.send_message("❌ لا يمكن التحويل مع البوتات.", ephemeral=True)
        return
    if str(interaction.user.id) == str(recipient.id):
        await interaction.response.send_message("❌ لا يمكنك تحويل الأسهم إلى نفسك.", ephemeral=True)
        return

    data = load_data()
    sender_uid = str(interaction.user.id)
    receiver_uid = str(recipient.id)
    owner_uid = str(owner.id)

    ensure_user(data, sender_uid, create_stock=False)
    ensure_user(data, receiver_uid, create_stock=False)

    if owner_uid not in data.get("stocks", {}):
        await interaction.response.send_message("❌ هذا العضو لا يملك سهماً مسجلاً.", ephemeral=True)
        return

    await apply_idle_penalty(data, owner_uid, interaction.guild)

    stock = data["stocks"][owner_uid]
    if stock.get("withdrawn"):
        await interaction.response.send_message("❌ هذا السهم مسحوب ولا يمكن تحويله.", ephemeral=True)
        return

    if sender_uid == owner_uid:
        sender_avail = int(stock.get("shares_count", 0))
    else:
        sender_avail = int(data["holdings"].get(sender_uid, {}).get(owner_uid, 0))

    if sender_avail < int(amount):
        await interaction.response.send_message(
            f"❌ رصيدك المتاح من أسهم {owner.mention} هو **{sender_avail}** فقط.",
            ephemeral=True,
        )
        return

    if sender_uid == owner_uid:
        stock["shares_count"] = sender_avail - int(amount)
    else:
        rem = sender_avail - int(amount)
        if rem > 0:
            data["holdings"][sender_uid][owner_uid] = rem
        else:
            data["holdings"][sender_uid].pop(owner_uid, None)

    recv_current = int(data["holdings"][receiver_uid].get(owner_uid, 0))
    data["holdings"][receiver_uid][owner_uid] = recv_current + int(amount)

    exact_price = min(1_000_000_000.0, round(float(stock.get("price", START_SHARE_PRICE)), 2))
    stock["price"] = exact_price

    save_data(data)

    await send_log_embed(
        interaction.guild,
        data,
        "🔄 تحويل أسهم",
        (
            f"المحول: {interaction.user.mention}\n"
            f"المستلم: {recipient.mention}\n"
            f"صاحب السهم: {owner.mention}\n"
            f"العدد: **{amount}**\n"
            f"قيمة السهم (ثابتة بدون تغيير): **{exact_price:,.0f}** كريدت"
        ),
        discord.Color.blurple(),
    )

    await interaction.response.send_message(
        f"✅ تم تحويل **{amount}** سهم (من أسهم {owner.mention}) إلى {recipient.mention} "
        f"بنفس القيمة تماماً (**{exact_price:,.0f}** كريدت) بدون أي زيادة أو نقصان."
    )

@bot.event
async def on_ready():
    try:
        synced = await bot.tree.sync()
        print("SYNCED_COMMANDS:", [c.name for c in synced])
    except Exception as e:
        print("SYNC_ERROR:", e)


@bot.event
async def on_ready():
    try:
        synced = await bot.tree.sync()
        print("SYNCED_OK:", [c.name for c in synced])
    except Exception as e:
        print("SYNC_ERR:", e)




@bot.event
async def on_message(message: discord.Message):
    if message.author.bot or not message.guild:
        return

    raw = (message.content or "").strip()
    parts = raw.split()
    if parts and parts[0] == "تحويل":
        if len(message.mentions) < 1 or len(parts) < 3:
            await message.reply(
                "❌ الصيغة الصحيحة: تحويل @الشخص العدد أو تحويل @الشخص العدد @صاحب_السهم",
                mention_author=False,
            )
            return

        recipient = message.mentions[0]
        owner = message.mentions[1] if len(message.mentions) >= 2 else message.author

        amount_val = None
        for tok in parts[1:]:
            if tok.isdigit():
                amount_val = int(tok)
                break

        if amount_val is None or amount_val <= 0:
            await message.reply("❌ يرجى كتابة عدد صحيح أكبر من 0 للأسهم.", mention_author=False)
            return

        if recipient.bot or owner.bot:
            await message.reply("❌ لا يمكن التحويل مع البوتات.", mention_author=False)
            return

        if str(message.author.id) == str(recipient.id):
            await message.reply("❌ لا يمكنك تحويل الأسهم إلى نفسك.", mention_author=False)
            return

        data = load_data()
        sender_uid = str(message.author.id)
        receiver_uid = str(recipient.id)
        owner_uid = str(owner.id)

        ensure_user(data, sender_uid, create_stock=False)
        ensure_user(data, receiver_uid, create_stock=False)

        if owner_uid not in data.get("stocks", {}):
            await message.reply("❌ هذا العضو لا يملك سهماً مسجلاً.", mention_author=False)
            return

        if "apply_idle_penalty" in globals() and not is_syria_no_penalty_window():
            await apply_idle_penalty(data, owner_uid, message.guild)

        stock = data["stocks"][owner_uid]
        if stock.get("withdrawn"):
            await message.reply("❌ هذا السهم مسحوب ولا يمكن تحويله.", mention_author=False)
            return

        if sender_uid == owner_uid:
            sender_avail = int(stock.get("shares_count", 0))
        else:
            sender_avail = int(data.get("holdings", {}).get(sender_uid, {}).get(owner_uid, 0))

        if sender_avail < amount_val:
            await message.reply(
                f"❌ رصيدك المتاح من أسهم {owner.mention} هو **{sender_avail}** فقط.",
                mention_author=False,
            )
            return

        if sender_uid == owner_uid:
            stock["shares_count"] = sender_avail - amount_val
        else:
            rem = sender_avail - amount_val
            if rem > 0:
                data["holdings"][sender_uid][owner_uid] = rem
            else:
                data["holdings"][sender_uid].pop(owner_uid, None)

        data.setdefault("holdings", {}).setdefault(receiver_uid, {})
        data["holdings"][receiver_uid][owner_uid] = int(data["holdings"][receiver_uid].get(owner_uid, 0)) + amount_val
        record_individual_share_transfer(data, sender_uid, receiver_uid, owner_uid, amount_val, exact_price)
        if receiver_uid in data.get("stocks", {}):
            data["stocks"][receiver_uid]["shares_count"] = int(data["stocks"][receiver_uid].get("shares_count", 0)) + int(amount_val)

        exact_price = min(1_000_000_000.0, round(float(stock.get("price", START_SHARE_PRICE)), 2))
        stock["price"] = exact_price

        if receiver_uid not in data["stocks"]:
            data["stocks"][receiver_uid] = {
                "price": exact_price,
                "shares_count": 0,
                "msgs": 0,
                "invited_msgs": 0,
                "withdrawn": False,
                "withdrawn_at": None,
                "added_by_admin": True,
            }

        save_data(data)

        if "send_log_embed" in globals():
            log_text = (
                f"المحول: {message.author.mention}\n"
                f"المستلم: {recipient.mention}\n"
                f"صاحب السهم: {owner.mention}\n"
                f"العدد: **{amount_val}**\n"
                f"قيمة السهم (ثابتة بدون تغيير): **{exact_price:,.0f}** كريدت"
            )
            await send_log_embed(
                message.guild,
                data,
                "🔄 تحويل أسهم",
                log_text,
                discord.Color.blurple(),
            )

        await message.reply(
            f"✅ تم تحويل **{amount_val}** سهم (من أسهم {owner.mention}) إلى {recipient.mention} "
            f"بنفس القيمة تماماً (**{exact_price:,.0f}** كريدت) بدون أي زيادة أو نقصان.",
            mention_author=False,
        )
        return

    data = load_data()

    # تحديث عداد الرسائل وزيادة قيمة السهم بحد أقصى 1,000,000,000
    _u_id = str(message.author.id)
    if _u_id in data.get("stocks", {}) and isinstance(data["stocks"][_u_id], dict):
        _st = data["stocks"][_u_id]
        if not _st.get("withdrawn"):
            _st["msgs"] = int(_st.get("msgs", 0)) + 1
        _st["last_activity_ts"] = __import__("time").time()
        _st["last_idle_penalty_ts"] = _st["last_activity_ts"]
        _step = float(globals().get("PRICE_PER_MSG", 5000))
        _cur_p = float(_st.get("price", globals().get("START_SHARE_PRICE", 220000)))
        _st["price"] = min(1_000_000_000.0, round(_cur_p + _step, 2))
        _now_m = __import__("time").time()
        data.setdefault("users", {}).setdefault(_u_id, {})["last_active_ts"] = _now_m
        data["users"][_u_id]["last_idle_check_ts"] = _now_m
        for _h_lots in data.get("individual_lots", {}).values():
            if isinstance(_h_lots, list):
                for _lot in _h_lots:
                    if str(_lot.get("owner_id")) == _u_id and not _lot.get("withdrawn"):
                        _lp = float(_lot.get("price", START_SHARE_PRICE))
                        _lot["price"] = min(1_000_000_000.0, round(_lp + _step, 2))
                        _lot["last_active_ts"] = _now_m
                        _lot["last_idle_check_ts"] = _now_m

    save_data(data)
    await bot.process_commands(message)

bot.run(TOKEN)
