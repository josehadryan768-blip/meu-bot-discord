# bot.py — Mini World Bot Final + Cloud Room + Notificações + HackFans
# Permissões: Admin (1269500476995407945) > Staff (Whitelist) > Público
# Requisitos: pip install discord.py aiohttp cachetools python-dotenv
# Config: .env com DISCORD_TOKEN, WORKER_URL, RPC_UIN, ADMIN_IDS=[...]
# Cloud: akun_cloud.json na raiz OU CLOUD_UIN / CLOUD_S2 / CLOUD_S2T no .env
# Fans: contas_existentes.txt (uin:senha), core.py, stub.py, fans.py na pasta

import os
import re
import json
import time
import asyncio
import tempfile
import hashlib
import secrets
import urllib.parse
from typing import Optional, Dict, Any, List, Set

from dotenv import load_dotenv
load_dotenv()

import discord
from discord.ext import commands
import aiohttp
from cachetools import TTLCache

from fans import FansRunner, load_cfg as fans_load_cfg

# ============================================================
# CONFIG
# ============================================================
def getenv(key: str, default: str = "") -> str:
    v = os.getenv(key)
    return v if v is not None and v != "" else default

class Settings:
    DISCORD_TOKEN: str = getenv("DISCORD_TOKEN")
    WORKER_URL: str = getenv("WORKER_URL", "https://mini-world-map.apiminiworld.workers.dev")
    RPC_UIN: str = getenv("RPC_UIN", "1338660860")
    ADMIN_IDS_RAW: str = getenv("ADMIN_IDS", "[]")
    CLOUD_UIN: str = getenv("CLOUD_UIN", "")
    CLOUD_S2: str = getenv("CLOUD_S2", "")
    CLOUD_S2T: str = getenv("CLOUD_S2T", "")

settings = Settings()

ADMIN_IDS: Set[int] = {1269500476995407945}
try:
    ADMIN_IDS |= set(json.loads(settings.ADMIN_IDS_RAW))
except Exception:
    pass

PROTECTED_FILE = "protegidos.json"
STAFF_FILE = "staff.json"
PROTECTED_UIDS: Set[str] = set()
STAFF_IDS: Set[int] = set()
HOLDS: Dict[str, asyncio.Task] = {}
LOOP_OWNER: Dict[str, int] = {}

_save_lock = asyncio.Lock()
_worker_sema = asyncio.Semaphore(3)
_nick_cache = TTLCache(maxsize=500, ttl=300)
_session: Optional[aiohttp.ClientSession] = None

# ============================================================
# CLOUD CONSTANTS
# ============================================================
CLOUD_RENT = "http://cs-rentser-sg.miniworldgame.com:8070"
CLOUD_DEFAULT_AID = "41834052663740"
CLOUD_SLOTS = 12000
CLOUD_MAX_ROOMS = 500
CLOUD_CEILING = 240
CLOUD_LIFE = 60.0
CLOUD_REPLACE = 55.4
CLOUD_RATE = 4.0
CLOUD_WORKERS = 6
CLOUD_HOSTS = [
    "cs-gsmgr-sg.miniworldgame.com",
    "cs-gsmgr-hk.miniworldgame.com",
    "cs-gsmgr-de.miniworldgame.com",
    "cs-gsmgr-br.miniworldgame.com",
    "cs-gsmgr-mx.miniworldgame.com",
]
CLOUD_UA_API = "Rainbow/1.0 (WindowsPlayer; U; Linux 10.0; en)"
CLOUD_UA_OK = "okhttp/3.12.0"
CLOUD_STATE_FILE = "akun_cloud.json"
CLOUD_LAST_FILE = "fleet_last.json"
CLOUD_LOG_FILE = "cloud_fleet.log"

# ============================================================
# HELPERS GERAIS
# ============================================================
def normalizar_uid(uid: str) -> str:
    uid = str(uid).strip()
    if not re.fullmatch(r"\d{6,12}", uid):
        raise ValueError(f"UID inválido: `{uid}` (6-12 dígitos)")
    if len(uid) == 9:
        return "1" + uid
    if len(uid) == 10 and not uid.startswith("1"):
        return "1" + uid
    return uid

def normalizar_alvo_fans(uid: str) -> str:
    """Normaliza o UID alvo do fans: 7->1+, 8->10+, 9->1+, resto mantém."""
    s = re.sub(r"\D", "", str(uid or ""))
    if not s:
        raise ValueError("UID alvo vazio")
    if len(s) == 7:
        return "1" + s
    if len(s) == 8:
        return "10" + s
    if len(s) == 9:
        return "1" + s
    if len(s) >= 10:
        return s
    raise ValueError(f"UID alvo inválido: `{uid}` (mínimo 7 dígitos)")

def parse_duracao(s: str) -> int:
    if not s:
        return 0
    m = re.fullmatch(r"(\d+)\s*([smhd]?)", s.strip().lower())
    if not m:
        raise ValueError(f"Duração inválida: `{s}` (ex: 30s, 5m, 1h, 1d)")
    n, u = int(m.group(1)), m.group(2) or "s"
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[u]

def fmt_duracao(seg: int) -> str:
    if seg <= 0:
        return "0s"
    partes = []
    for nome, f in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seg >= f:
            q, seg = divmod(seg, f)
            partes.append(f"{q}{nome}")
    return " ".join(partes) or "0s"

def ok(v):
    return "sucesso" if v is None or isinstance(v, (dict, list)) else v

def hex32() -> str:
    return secrets.token_hex(16)

async def enviar_erro(ctx, msg):
    e = discord.Embed(title="❌ Erro", description=str(msg)[:2000], color=discord.Color.red())
    await ctx.send(embed=e)

# ============================================================
# PERSISTÊNCIA
# ============================================================
async def atomic_save(path: str, data: Set):
    async with _save_lock:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with tempfile.NamedTemporaryFile("w", delete=False, dir=os.path.dirname(path), prefix=os.path.basename(path) + ".") as tf:
            json.dump(sorted(list(data)), tf, indent=2, ensure_ascii=False)
            tmp = tf.name
        os.replace(tmp, path)

async def load_json_set(path: str) -> Set:
    if not os.path.exists(path):
        return set()
    async with _save_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list):
                return set()
            return set(data)
        except Exception as e:
            print(f"⚠️ Falha ao ler {path}: {e}")
            return set()

async def carregar_tudo():
    global PROTECTED_UIDS, STAFF_IDS
    PROTECTED_UIDS = await load_json_set(PROTECTED_FILE)
    try:
        STAFF_IDS = {int(x) for x in await load_json_set(STAFF_FILE)}
    except Exception as e:
        print(f"⚠️ Falha ao carregar staff: {e}")
        STAFF_IDS = set()

async def salvar_protegidos():
    await atomic_save(PROTECTED_FILE, PROTECTED_UIDS)

async def salvar_staff():
    await atomic_save(STAFF_FILE, STAFF_IDS)

# ============================================================
# PERMISSÕES
# ============================================================
def is_admin_id(uid: int) -> bool:
    return uid in ADMIN_IDS

def is_staff_id(uid: int) -> bool:
    return uid in ADMIN_IDS or uid in STAFF_IDS

def is_admin(ctx):
    return is_admin_id(ctx.author.id)

def is_staff(ctx):
    return is_staff_id(ctx.author.id)

def is_protegido(uid):
    return str(uid) in PROTECTED_UIDS

async def verificar_protegido(ctx, uid):
    if is_protegido(uid):
        nome = await pegar_nome(uid)
        await ctx.send(embed=discord.Embed(
            title="🛡️ Protegido",
            description=f"**{nome}** (`{uid}`) está na whitelist.",
            color=discord.Color.blue()
        ))
        return True
    return False

# ============================================================
# HTTP WORKER (bot)
# ============================================================
async def get_worker(path: str, params: dict = None, timeout: int = 35, retries: int = 2):
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession()
    async with _worker_sema:
        base = settings.WORKER_URL.rstrip("/")
        url = f"{base}{path}"
        for attempt in range(retries + 1):
            try:
                async with _session.get(url, params=params or {}, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                    if resp.status == 429:
                        if attempt < retries:
                            await asyncio.sleep(1.5 * (attempt + 1))
                            continue
                        return None, "HTTP 429 - Rate Limit"
                    try:
                        data = await resp.json()
                    except Exception:
                        return None, f"HTTP {resp.status} - Invalid JSON"
                    if isinstance(data, dict) and data.get("erro"):
                        return data, data["erro"]
                    return data, None
            except asyncio.TimeoutError:
                if attempt < retries:
                    await asyncio.sleep(1.0 * (attempt + 1))
                    continue
                return None, f"Timeout {timeout}s"
            except Exception as e:
                return None, f"Rede: {type(e).__name__}"
        return None, "HTTP 429 - Rate Limit"

async def pegar_nome(uid: str) -> str:
    uid = normalizar_uid(uid)
    if uid in _nick_cache:
        return _nick_cache[uid]
    data, _ = await get_worker("/nick", {"uin": uid, "conta": settings.RPC_UIN}, timeout=15)
    if data and data.get("nick"):
        _nick_cache[uid] = data["nick"]
        return data["nick"]
    data2, _ = await get_worker("/friend_info", {"uin": uid, "conta": settings.RPC_UIN}, timeout=15)
    if data2 and data2.get("nick"):
        _nick_cache[uid] = data2["nick"]
        return data2["nick"]
    _nick_cache[uid] = uid
    return uid

# ============================================================
# ESTADO DO JOGADOR / KICK
# ============================================================
async def get_friend_info(uid: str):
    uid = normalizar_uid(uid)
    return await get_worker("/friend_info", {"uin": uid, "conta": settings.RPC_UIN}, timeout=30)

async def check_online(uid: str) -> bool:
    try:
        data, _ = await get_friend_info(uid)
        if not data or data.get("erro"):
            return False
        return bool(data.get("online"))
    except Exception:
        return False

async def check_ingame(uid: str) -> bool:
    try:
        data, _ = await get_friend_info(uid)
        if not data or data.get("erro"):
            return False
        sala = data.get("sala") or {}
        return bool(data.get("emJogo") and sala.get("roomname"))
    except Exception:
        return False

async def confirmar_fora(uid: str, tentativas: int = 2, intervalo: float = 0.5) -> bool:
    for _ in range(tentativas):
        if await check_ingame(uid):
            return False
        await asyncio.sleep(intervalo)
    return True

async def send_rota(rota: str, uid: str, corpo: Any = 0):
    uid = normalizar_uid(uid)
    return await get_worker(
        "/rpc/rota",
        {"uin": settings.RPC_UIN, "rota": rota, "alvo": uid, "corpo": corpo},
        timeout=20,
    )

async def kick_combo(uid: str):
    uid = normalizar_uid(uid)
    errs = []
    online = await check_online(uid)
    if not online:
        return {"mudou": False, "online": False, "ingame": False}, None
    ingame = await check_ingame(uid)

    _, err = await send_rota("data.capture", uid, 0)
    if err:
        errs.append(f"capture: {err}")
    await asyncio.sleep(0.2)

    _, err = await send_rota("data.update", uid, 0)
    if err:
        errs.append(f"update: {err}")
    await asyncio.sleep(0.2)

    mudou = False
    if ingame:
        data, err = await get_worker(
            "/rpc/kick",
            {"uin": settings.RPC_UIN, "alvo": uid, "rota": "gm.kick", "corpo": 0},
            timeout=25,
        )
        if err:
            errs.append(f"kick: {err}")
        mudou = bool(data and data.get("mudou")) or await confirmar_fora(uid, tentativas=2)

    return {"mudou": mudou, "online": True, "ingame": ingame}, ("; ".join(errs) if errs else None)

# ============================================================
# NOTIFICAÇÃO (teamservice.notifyMember / NotifyTips)
# ============================================================
async def send_noti(uid: str, texto: str,
                    route: str = "teamservice.notifyMember",
                    notif_type: str = "NotifyTips",
                    except_ids: int = 1000,
                    fix: bool = True):
    uid = normalizar_uid(uid)
    return await get_worker(
        "/notificar",
        {
            "uin": uid,
            "text": texto,
            "route": route,
            "type": notif_type,
            "except": except_ids,
            "fix": "1" if fix else "0",
            "conta": settings.RPC_UIN,
        },
        timeout=25,
    )

# ============================================================
# MAP LIST — integrado ao Cloud
# ============================================================
async def fetch_maps_from_worker() -> list:
    data, err = await get_worker("/todas")
    if data is None:
        return []
    lst = data.get("list") or []
    maps = []
    for s in lst:
        if isinstance(s, dict):
            maps.append({
                "map_type": s.get("map_type"),
                "room_name": s.get("room_name") or s.get("uname") or "Sem nome",
                "uin": s.get("uin"),
                "cur_count": s.get("cur_count"),
                "max_count": s.get("max_count"),
            })
    return maps

def build_map_list_fields(maps: list) -> list:
    fields = []
    for m in maps[:10]:
        uid = m.get("uin") or "?"
        mt = m.get("map_type") or "?"
        nome = m.get("room_name") or "Sem nome"
        players = f"{m.get('cur_count','?')}/{m.get('max_count','?')}"
        fields.append((
            f"{nome[:40]}",
            f"`map_type:` `{mt}`\n`UID sala:` `{uid}`\n`Players:` {players}"
        ))
    return fields

# ============================================================
# CLOUD HELPERS
# ============================================================
cloud_fleet = None

def cloud_log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(CLOUD_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    if cloud_fleet is not None:
        cloud_fleet.last_log = line

async def cloud_http(url, method="GET", body=None, timeout=25, ua=CLOUD_UA_API, retries=1):
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession()
    headers = {"User-Agent": ua, "Accept": "*/*", "Accept-Encoding": "identity"}
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    last_err = None
    for attempt in range(retries + 1):
        try:
            async with _session.request(method, url, data=body, headers=headers,
                                        timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                text = await resp.text()
                return resp.status, text
        except Exception as e:
            last_err = e
            if attempt < retries:
                await asyncio.sleep(0.7)
    return -1, f"{type(last_err).__name__}: {last_err}"

async def rent_act(acc, q, timeout=25):
    t = str(int(time.time()))
    auth = hashlib.md5((t + str(acc["s2"]) + str(acc["uin"])).encode()).hexdigest()
    url = (
        f"{CLOUD_RENT}/miniw/rent_server?{q}&time={t}&auth={auth}"
        f"&s2t={acc['s2t']}&uin={acc['uin']}&ver=1.7.15&apiid=410"
        f"&lang=1&country=ID&apply_id=1"
    )
    try:
        _, text = await cloud_http(url, timeout=timeout, ua=CLOUD_UA_API)
        return text
    except Exception as e:
        return "ERR " + type(e).__name__

async def record_info(acc):
    rid = str(acc["uin"]) + "_1000001"
    out = await rent_act(acc, "act=getRoomByList&list=" + rid)
    d = {}
    for k in ("room_name", "room_memo", "origin_name", "room_name_stat",
              "player_max", "stat", "valid", "map_owner", "wid", "fromowid",
              "nick_name"):
        mm = re.search(r'\["%s"\]="?([^",}]+)' % k, out)
        d[k] = mm.group(1) if mm else None
    return d

async def create_record(acc, name, max_player, aid):
    fields = [
        ("room_memo", "cloud"), ("password", ""), ("room_type", 1),
        ("auth_friend", 1), ("auth_white_list", 1), ("room_player", 8),
        ("player_max", min(int(max_player), 40)),
        ("worldid", aid), ("worldname", "BVM"), ("label", 0),
        ("worldtype", 5), ("maintain", 0), ("fromowid", aid),
    ]
    q = "act=create_room&ext=1&" + "&".join(f"{k}={v}" for k, v in fields)
    q += "&rent_section=Rent_SGP"
    if name:
        q += "&room_name=" + urllib.parse.quote(str(name), safe="")
    return await rent_act(acc, q)

async def push_meta(acc, name=None, memo=None, index="1000001"):
    fields = []
    if name:
        fields.append("room_name=" + urllib.parse.quote(str(name), safe=""))
    if memo is not None:
        fields.append("room_memo=" + urllib.parse.quote(str(memo), safe=""))
    if not fields:
        return "SKIP empty"
    ct = hashlib.md5((str(acc["uin"]) + str(acc["s2t"])).encode()).hexdigest()[6:16]
    q = (
        f"act=setting_room&ext=1&room_id={index}&room_uin={acc['uin']}&op=info&"
        f"{'&'.join(fields)}&pub_name={urllib.parse.quote(str(name or ''), safe='')}"
        f"&rent_section=Rent_SGP&mmsum=nil&cthash={ct}"
    )
    out = await rent_act(acc, q, timeout=60)
    if "params_error" in out or '["ret"]=97' in out:
        cloud_log("server rejected the session; refresh akun_cloud.json")
    return out

async def ensure_record(acc, aid, name, max_player, memo="cloud"):
    rec = await record_info(acc)
    if rec.get("stat") is None:
        out = await create_record(acc, name, max_player, aid)
        for _ in range(5):
            await asyncio.sleep(1.5)
            rec = await record_info(acc)
            if rec.get("stat") is not None:
                break
        cloud_log(f"record created: {rec.get('room_name')} | {out[:80]}")
    if rec.get("stat") is None:
        return None
    want_aid = str(aid)
    if rec.get("wid") and str(rec.get("wid")) != want_aid:
        cloud_log(f"record bound to map {rec.get('wid')} ({rec.get('origin_name')}); rooms created on AID {want_aid}")
    if name and (rec.get("room_name") or "") != name:
        out = await push_meta(acc, name, rec.get("room_memo"))
        await asyncio.sleep(1.2)
        rec = await record_info(acc)
        if (rec.get("room_name") or "") == name:
            cloud_log(f"record name set -> {rec.get('room_name')!r}")
        else:
            cloud_log(f"name write answered {out[:60]!r} | room_name={rec.get('room_name')!r} nick={rec.get('nick_name')!r}")
    return rec

async def gsm(acc, path, extra, host=None):
    now = int(time.time())
    ex = dict(extra)
    aid_val = str(ex.pop("aid", CLOUD_DEFAULT_AID))
    p = {
        "uin": str(acc["uin"]),
        "clversion": "67343",
        "country": "ID",
        "apiid": "410",
        "cltapiid": "410",
        "appid": "1002",
        "log_id": hex32(),
        "channel": "410",
        "aid": aid_val,
        "language": "1",
        "session_id": hex32(),
        "s2t": str(acc["s2t"]),
        "ts": str(now),
        "auth": hashlib.md5((str(acc["s2"]) + str(now)).encode()).hexdigest(),
        "version": "1.7.15",
        "scene": "1004",
    }
    p.update({k: str(v) for k, v in ex.items()})
    body = "&".join(f"{k}={v}" for k, v in p.items())
    order = ([host] if host else []) + [h for h in CLOUD_HOSTS if h != host]
    for h in order:
        try:
            _, text = await cloud_http(
                f"http://{h}/{path}?", method="POST", body=body, timeout=15, ua=CLOUD_UA_API
            )
            return json.loads(text)
        except Exception:
            continue
    return {"code": -2, "msg": "no host"}

async def start_room(acc, rid, max_player, aid, host=None):
    return await gsm(acc, "v2/room/create", {
        "aid": aid,
        "room_id": rid,
        "max_player": max_player,
        "mode": 6,
        "style": 0,
        "password": "",
        "game_session_id": hex32(),
    }, host)

def slot_ids(uin, i):
    if i == 1:
        return [f"{uin}_{1000000 + i}"]
    return [f"{uin}_{1000000 + i}", f"{uin}_{1500000 + i}"]

def room_plan(max_player, rooms):
    fit = min(CLOUD_CEILING, max(1, CLOUD_SLOTS // max(1, int(max_player))))
    return min(fit, int(rooms)), fit

def load_cloud_session():
    candidates = [CLOUD_STATE_FILE, os.path.join("buka_cloud", CLOUD_STATE_FILE)]
    state_path = next((p for p in candidates if os.path.exists(p)), None)
    raw = None
    if state_path:
        try:
            with open(state_path, "r", encoding="utf-8-sig") as f:
                raw = json.load(f)
        except Exception as e:
            return None, state_path, f"cannot read {state_path}: {e}"
    acc = None
    if isinstance(raw, dict):
        clouds = raw.get("clouds")
        if isinstance(clouds, list) and clouds and isinstance(clouds[0], dict):
            acc = dict(clouds[0])
        elif raw.get("uin"):
            acc = dict(raw)
    if not acc:
        uin = settings.CLOUD_UIN or getenv("CLOUD_UIN")
        s2 = settings.CLOUD_S2 or getenv("CLOUD_S2")
        s2t = settings.CLOUD_S2T or getenv("CLOUD_S2T")
        if uin and s2 and s2t:
            acc = {"uin": uin, "s2": s2, "s2t": s2t}
            state_path = "env"
    if not acc:
        return None, state_path, "akun_cloud.json não encontrado/inválido (ou CLOUD_UIN/S2/S2T no .env)"
    acc["uin"] = str(acc.get("uin", ""))
    for k in ("uin", "s2", "s2t"):
        if not acc.get(k):
            return None, state_path, f"akun_cloud.json sem campo {k}"
    return acc, state_path, None

def save_fleet_last(cfg: dict):
    try:
        data = {
            "rooms": int(cfg.get("rooms", 10)),
            "max_player": int(cfg.get("max_player", 300)),
            "aid": str(cfg.get("aid", CLOUD_DEFAULT_AID)),
            "name": str(cfg.get("name", "")),
        }
        with open(CLOUD_LAST_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError:
        pass

def load_fleet_last():
    try:
        with open(CLOUD_LAST_FILE, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None

class AsyncRate:
    def __init__(self, rate, burst):
        self.rate = max(0.1, float(rate))
        self.burst = max(1.0, float(burst))
        self.tokens = self.burst
        self.ts = time.monotonic()

    def try_take(self) -> float:
        now = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (now - self.ts) * self.rate)
        self.ts = now
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return 0.0
        return (1.0 - self.tokens) / self.rate

# ============================================================
# CLOUD FLEET
# ============================================================
class CloudFleet:
    def __init__(self):
        self.task: Optional[asyncio.Task] = None
        self.running: bool = False
        self.stop_requested: bool = False
        self.config: dict = {}
        self.stats: dict = {}
        self.codes: dict = {}
        self.last_log: str = "—"
        self.error: Optional[str] = None
        self.started_at: float = 0.0
        self.finished_at: float = 0.0
        self.panel_message: Optional[discord.Message] = None
        self.panel_channel: Optional[discord.abc.Messageable] = None
        self.last_panel_edit: float = 0.0
        self.attempts: int = 0
        self.success: int = 0
        self.cancel_reason: str = ""
        self.record: dict = {}
        self.acc: Optional[dict] = None
        self._maps_cache: list = []

    def is_running(self) -> bool:
        if not self.running:
            return False
        if self.task is None:
            return False
        if self.task.done():
            self.running = False
            return False
        return True

    def build_embed(self) -> discord.Embed:
        cfg = self.config
        st = self.stats
        running = self.is_running()
        color = discord.Color.green() if running else (discord.Color.red() if self.error else discord.Color.dark_grey())
        embed = discord.Embed(
            title="☁️ Cloud Room + 🗺️ Mapas/Salas",
            description=f"`Status:` {'🟢 ATIVO' if running else '🔴 PARADO'}",
            color=color,
        )
        if cfg:
            dur = cfg.get("seconds", 0)
            embed.add_field(name="⚙️ Config", value=(
                f"AID: `{cfg.get('aid')}`\n"
                f"Salas: `{cfg.get('rooms')}` (alvo ~`{st.get('show', '?')}`)\n"
                f"Max players: `{cfg.get('max_player')}`\n"
                f"Nome da sala: `{cfg.get('name') or 'sem nome'}`\n"
                f"Duração: `{fmt_duracao(int(dur)) if dur else '∞'}`\n"
                f"Rate/Workers: `{cfg.get('rate')}/{cfg.get('workers')}`"
            ), inline=True)
        rec = self.record or {}
        if rec:
            embed.add_field(name="📋 Record", value=(
                f"Nome: `{rec.get('room_name')}`\n"
                f"Nick: `{rec.get('nick_name')}`\n"
                f"Origin: `{rec.get('origin_name')}`\n"
                f"WID: `{rec.get('wid')}` / stat: `{rec.get('stat')}` / valid: `{rec.get('valid')}`"
            ), inline=False)
        if st:
            embed.add_field(name="📊 Monitor", value=(
                f"Alive ~`{st.get('alive', 0)}/{cfg.get('rooms', 0)}`\n"
                f"Tentativas: `{self.attempts}` | Sucessos: `{self.success}`\n"
                f"Codes: `{str(self.codes or {})[:120]}`\n"
                f"Uptime: `{fmt_duracao(int(time.time() - self.started_at)) if self.started_at and running else '—'}`"
            ), inline=False)
        if self.error:
            embed.add_field(name="❌ Erro", value=str(self.error)[:1000], inline=False)
        if self.last_log:
            embed.add_field(name="📝 Último log", value=f"```\n{str(self.last_log)[:900]}\n```", inline=False)

        maps = self._maps_cache or []
        if maps:
            embed.add_field(
                name=f"🗺️ Mapas/Salas ({len(maps)})",
                value="Use os botões **Atualizar** e **Copiar UID da sala** abaixo.",
                inline=False
            )
            for nome, valor in build_map_list_fields(maps):
                embed.add_field(name=nome, value=valor, inline=False)
            if len(maps) > 10:
                embed.set_footer(text=f"Mostrando 10 de {len(maps)} salas • Atualizar para recarregar")
        else:
            embed.add_field(name="🗺️ Mapas/Salas", value="Nenhuma sala carregada. Clique em **Atualizar**.", inline=False)

        embed.set_footer(text="Painel: !cloud • Botões: Iniciar/Parar/Novo/Atualizar/Copiar UID")
        return embed

    async def update_panel(self, force: bool = False):
        if self.panel_message is None:
            return
        now = time.monotonic()
        if not force and now - self.last_panel_edit < 2.0:
            return
        self.last_panel_edit = now
        embed = self.build_embed()
        try:
            await self.panel_message.edit(embed=embed, view=CloudPanelView())
        except discord.NotFound:
            self.panel_message = None
        except Exception:
            pass

    async def send_panel(self, channel, force_new=True):
        if force_new and self.panel_message is not None:
            try:
                await self.panel_message.delete()
            except Exception:
                pass
            self.panel_message = None
        if force_new or self.panel_message is None:
            try:
                self.panel_channel = channel
                self.panel_message = await channel.send(
                    embed=self.build_embed(), view=CloudPanelView()
                )
                try:
                    await self.panel_message.pin(reason="Cloud panel")
                except Exception:
                    pass
            except Exception as e:
                cloud_log(f"cannot send panel: {e}")
        else:
            await self.update_panel(force=True)
        return self.panel_message

    async def start(self, channel, rooms, max_player, aid, name="", seconds=0,
                    rate=CLOUD_RATE, workers=CLOUD_WORKERS):
        if self.is_running():
            return False, "Cloud já está ativo. Use !cloud stop primeiro."
        acc, state_path, err = load_cloud_session()
        if err:
            return False, f"Erro na sessão: {err}"
        try:
            rooms = int(rooms)
            max_player = int(max_player)
            seconds = int(seconds or 0)
        except Exception:
            return False, "rooms / max_player / seconds inválidos."
        if not (1 <= rooms <= CLOUD_MAX_ROOMS):
            return False, f"Salas deve ser 1..{CLOUD_MAX_ROOMS}."
        if not (1 <= max_player <= 300):
            return False, "Max players deve ser 1..300."
        aid = str(aid).strip()
        if not aid.isdigit() or int(aid) <= 0:
            return False, f"AID inválido (ex: {CLOUD_DEFAULT_AID})."
        name = str(name or "").strip()
        if name == "-":
            name = ""
        rate = max(1.0, min(float(rate), 12.0))
        workers = max(2, min(int(workers), 12))

        if self.task and not self.task.done():
            self.task.cancel()
            try:
                await asyncio.wait_for(self.task, timeout=2.0)
            except Exception:
                pass

        self.acc = acc
        self.config = {
            "rooms": rooms, "max_player": max_player, "aid": aid,
            "name": name, "seconds": seconds,
            "rate": rate, "workers": workers, "id_uin": acc["uin"],
        }
        self.stats = {}
        self.codes = {}
        self.error = None
        self.last_log = "Iniciando..."
        self.cancel_reason = ""
        self.stop_requested = False
        self.started_at = time.time()
        self.finished_at = 0.0
        self.attempts = 0
        self.success = 0
        self.record = {}
        self.panel_channel = channel
        save_fleet_last(self.config)
        self.running = True
        self.task = asyncio.create_task(self._runner())
        return True, "Cloud iniciado."

    async def stop(self, reason="Comando !cloud stop"):
        self.cancel_reason = reason
        self.stop_requested = True
        self.running = False
        task = self.task
        if task and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            except Exception:
                pass
        self.task = None
        try:
            await asyncio.shield(self.update_panel(force=True))
        except Exception:
            pass
        return True

    async def _runner(self):
        cfg = self.config
        acc = self.acc
        rooms = cfg["rooms"]
        max_player = cfg["max_player"]
        aid = cfg["aid"]
        name = cfg["name"]
        seconds = cfg["seconds"]
        rate = cfg["rate"]
        workers = cfg["workers"]
        id_uin = cfg["id_uin"]
        show, _fit = room_plan(max_player, rooms)
        self.stats["show"] = show
        self.running = True
        cloud_log(
            f"KEEPING {rooms} room(s) | AID={aid} | max_player={max_player} | "
            f"name={name or '(none)'} | target shown ~{show} | create {rate}/s | workers {workers}"
        )
        await self.update_panel(force=True)
        inflight = {}
        try:
            rec = await ensure_record(acc, aid, name, max_player)
            if not rec:
                self.error = "rent record could not be prepared"
                cloud_log(self.error)
                return
            self.record = rec
            await self.update_panel(force=True)

            fleet = []
            now0 = time.time()
            seed_gap = 1.0 / rate
            for i in range(1, rooms + 1):
                fleet.append({
                    "i": i,
                    "ids": slot_ids(id_uin, i),
                    "cur": 0,
                    "born": 0.0,
                    "due": now0 + (i - 1) * seed_gap,
                    "host": (i - 1) % len(CLOUD_HOSTS),
                    "miss": 0,
                })
            bucket = AsyncRate(rate, max(6.0, rate))
            busy = set()
            codes = {}
            t_end = time.time() + seconds if seconds > 0 else 0
            t_mon = time.time() - 9.0
            last_ok = time.time()
            last_warn = 0.0

            while True:
                if self.stop_requested:
                    break
                now = time.time()
                if t_end and now >= t_end:
                    self.cancel_reason = "Tempo esgotado"
                    break

                for task in list(inflight):
                    if not task.done():
                        continue
                    st, rid = inflight.pop(task)
                    busy.discard(st["i"])
                    try:
                        r = task.result()
                    except Exception:
                        r = {"code": -3}
                    code = r.get("code") if isinstance(r, dict) else -3
                    codes[str(code)] = codes.get(str(code), 0) + 1
                    self.codes = dict(codes)
                    self.attempts += 1
                    t = time.time()
                    if code == 0:
                        self.success += 1
                        st["born"] = t
                        st["miss"] = 0
                        last_ok = t
                        if st["i"] == 1:
                            st["cur"] = 0
                            st["due"] = t + CLOUD_REPLACE
                        elif len(st["ids"]) > 1:
                            st["cur"] = 1 - st["cur"]
                            st["due"] = t + CLOUD_REPLACE
                        else:
                            st["due"] = t + 59.0
                    elif code == 26:
                        if st["born"] <= 0:
                            st["born"] = t
                        if st["i"] == 1:
                            st["due"] = t + 0.8
                        elif len(st["ids"]) > 1:
                            st["cur"] = 1 - st["cur"]
                            st["due"] = t + 20.0
                        else:
                            st["due"] = t + 2.5
                    elif code == 5:
                        st["miss"] += 1
                        st["host"] = (st["host"] + 1) % len(CLOUD_HOSTS)
                        st["due"] = t + min(30.0, 6.0 + 2.0 * st["miss"])
                    elif code == 12:
                        st["due"] = t + 4.0
                    elif code == 503:
                        st["due"] = t + 5.0
                    else:
                        st["due"] = t + 6.0

                if now - last_ok > 180 and self.attempts >= 100 and now - last_warn > 600:
                    last_warn = now
                    cloud_log("no successful create for 3 min; check session file")

                for st in fleet:
                    if len(inflight) >= workers:
                        break
                    if st["i"] in busy or st["due"] > now:
                        continue
                    if bucket.try_take() > 0:
                        break
                    rid = st["ids"][st["cur"]]
                    host = CLOUD_HOSTS[st["host"] % len(CLOUD_HOSTS)]
                    task = asyncio.create_task(start_room(acc, rid, max_player, aid, host))
                    inflight[task] = (st, rid)
                    busy.add(st["i"])

                if time.time() - t_mon >= 15:
                    t_mon = time.time()
                    now2 = time.time()
                    alive = sum(1 for st in fleet if st["born"] and now2 - st["born"] < CLOUD_LIFE)
                    self.stats = {"show": show, "alive": alive}
                    cloud_log(f"alive~{alive}/{rooms} | attempts={self.attempts} | success={self.success} | codes={codes}")
                    codes = {}
                    self.codes = {}
                    await self.update_panel(force=True)

                await asyncio.sleep(0.2)

        except asyncio.CancelledError:
            self.cancel_reason = self.cancel_reason or "Cancelado"
            raise
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            cloud_log(f"CloudFleet error: {self.error}")
        finally:
            for task in list(inflight):
                task.cancel()
            if inflight:
                try:
                    await asyncio.gather(*inflight.keys(), return_exceptions=True)
                except asyncio.CancelledError:
                    pass
            self.running = False
            self.finished_at = time.time()
            self.task = None
            cloud_log(f"CloudFleet stopped: {self.cancel_reason or 'finalizado'}")
            try:
                await asyncio.shield(self.update_panel(force=True))
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

cloud_fleet = CloudFleet()

# ============================================================
# FANS (login em uin:senha + follow) — só Staff
# ============================================================
fans_runner: Optional[FansRunner] = None

@bot.command(name="hackfans", help="👥 Envia fans para um UID (Staff). Uso: !hackfans <uid>")
async def hackfans_cmd(ctx, uid: str):
    global fans_runner
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    try:
        alvo = normalizar_alvo_fans(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if fans_runner and not fans_runner.stop.is_set():
        return await enviar_erro(ctx, "Fans já está rodando. Use `!hackfans stop` primeiro.")
    cfg = fans_load_cfg()
    cfg["target"] = alvo
    fans_runner = FansRunner(cfg)
    fans_runner.start()
    await ctx.send(embed=discord.Embed(
        title="👥 HackFans iniciado",
        description=f"Alvo normalizado: `{alvo}`\nContas: `contas_existentes.txt`\nUse `!hackfans status` para acompanhar.",
        color=discord.Color.green()))

@bot.command(name="hackfansstop", help="🛑 Para o HackFans (Staff)")
async def hackfans_stop_cmd(ctx):
    global fans_runner
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    if not fans_runner or fans_runner.stop.is_set():
        return await ctx.send("🔴 Fans já está parado.")
    fans_runner.stop_run()
    await ctx.send("🛑 HackFans parado.")

@bot.command(name="hackfansstatus", help="📊 Status do HackFans (Staff)")
async def hackfans_status_cmd(ctx):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    if not fans_runner:
        return await ctx.send("🔴 HackFans nunca foi iniciado.")
    await ctx.send(fans_runner.status_text())

# ============================================================
# DISCORD UI (Cloud + Mapas integrados)
# ============================================================
class CloudConfigModal(discord.ui.Modal, title="☁️ Configurar Cloud Room"):
    def __init__(self):
        super().__init__(timeout=300)
        last = load_fleet_last() or {}
        self.add_item(discord.ui.TextInput(
            label="Salas (1-500)",
            default=str(last.get("rooms", 10)),
            required=True,
            max_length=10,
        ))
        self.add_item(discord.ui.TextInput(
            label="Max players (1-300)",
            default=str(last.get("max_player", 300)),
            required=True,
            max_length=10,
        ))
        self.add_item(discord.ui.TextInput(
            label="ROOM AID (mapa)",
            default=str(last.get("aid", CLOUD_DEFAULT_AID)),
            required=True,
            max_length=30,
        ))
        self.add_item(discord.ui.TextInput(
            label="Nome da sala (vazio/- = sem)",
            default=str(last.get("name", "")),
            required=False,
            max_length=80,
        ))
        self.add_item(discord.ui.TextInput(
            label="Duração em segundos (0 = infinito)",
            default="0",
            required=False,
            max_length=10,
        ))

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.guild is None:
            return await interaction.response.send_message("❌ Use no servidor, não no privado.", ephemeral=True)
        values = [c.value for c in self.children]
        try:
            rooms = int(values[0])
            max_player = int(values[1])
            aid = values[2].strip()
            name = values[3].strip()
            seconds = int(values[4] or 0)
        except ValueError:
            return await interaction.response.send_message("❌ Valores inválidos.", ephemeral=True)

        await interaction.response.defer()
        if cloud_fleet.panel_message is None or cloud_fleet.panel_channel != interaction.channel:
            cloud_fleet.panel_channel = interaction.channel
            cloud_fleet.panel_message = await interaction.channel.send(
                embed=discord.Embed(title="☁️ Cloud Room", description="⏳ Preparando...", color=discord.Color.blue()),
                view=CloudPanelView(),
            )
        ok_start, msg = await cloud_fleet.start(
            interaction.channel, rooms, max_player, aid, name, seconds
        )
        if not ok_start:
            await interaction.followup.send(f"❌ {msg}", ephemeral=True)
            return
        await cloud_fleet.update_panel(force=True)
        await interaction.followup.send("✅ Cloud iniciado.", ephemeral=True)

class CloudPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Iniciar", style=discord.ButtonStyle.success, emoji="▶️", custom_id="cloud_start_btn")
    async def start_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.guild is None:
            return await interaction.response.send_message("❌ Use no servidor, não no privado.", ephemeral=True)
        if cloud_fleet.is_running():
            return await interaction.response.send_message("⚠️ Cloud já está ativo.", ephemeral=True)
        await interaction.response.send_modal(CloudConfigModal())

    @discord.ui.button(label="Parar", style=discord.ButtonStyle.danger, emoji="⏹️", custom_id="cloud_stop_btn")
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        await cloud_fleet.stop("Botão Parar")
        await interaction.followup.send("🛑 Cloud parado.", ephemeral=True)

    @discord.ui.button(label="Novo painel", style=discord.ButtonStyle.secondary, emoji="🧹", custom_id="cloud_new_btn")
    async def new_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        if cloud_fleet.panel_message is not None:
            try:
                await cloud_fleet.panel_message.delete()
            except Exception:
                pass
        cloud_fleet.panel_message = None
        cloud_fleet.panel_channel = interaction.channel
        msg = await interaction.channel.send(embed=cloud_fleet.build_embed(), view=CloudPanelView())
        try:
            await msg.pin(reason="Cloud panel")
        except Exception:
            pass
        cloud_fleet.panel_message = msg
        await interaction.followup.send("🧹 Novo painel criado e fixado.", ephemeral=True)

    @discord.ui.button(label="Atualizar", style=discord.ButtonStyle.secondary, emoji="🔄", custom_id="cloud_refresh_btn")
    async def refresh_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        cloud_fleet._maps_cache = await fetch_maps_from_worker()
        if cloud_fleet.panel_message is None or cloud_fleet.panel_channel != interaction.channel:
            cloud_fleet.panel_channel = interaction.channel
            cloud_fleet.panel_message = await interaction.channel.send(
                embed=cloud_fleet.build_embed(), view=CloudPanelView()
            )
        else:
            await cloud_fleet.update_panel(force=True)
        await interaction.followup.send("🔄 Painel + lista de mapas atualizados.", ephemeral=True)

    @discord.ui.button(label="Copiar UID da sala", style=discord.ButtonStyle.primary, emoji="📋", custom_id="cloud_copy_uid_btn")
    async def copy_uid_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        maps = cloud_fleet._maps_cache or []
        if not maps:
            return await interaction.response.send_message("Nenhuma sala carregada. Clique em Atualizar.", ephemeral=True)
        uids = [str(m["uin"]) for m in maps if m.get("uin")]
        texto = "\n".join(uids[:10])
        await interaction.response.send_message(
            f"📋 **UIDs das salas:**\n```\n{texto}\n```",
            ephemeral=True
        )

# ============================================================
# BOT SETUP
# ============================================================
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

@bot.check
async def _guild_only(ctx):
    if ctx.guild is None:
        raise commands.NoPrivateMessage()
    return True

@bot.event
async def on_command_error(ctx, error):
    if isinstance(error, commands.NoPrivateMessage):
        try:
            await ctx.send("❌ Use este bot em um servidor, não no privado.")
        except Exception:
            pass
        return
    if isinstance(error, commands.CommandNotFound):
        return
    if isinstance(error, commands.CheckFailure):
        return
    print(f"[CMD ERR] {ctx.command}: {type(error).__name__}: {error}")

@bot.event
async def on_ready():
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession()
    await carregar_tudo()
    try:
        if not getattr(bot, "_cloud_view_added", False):
            bot.add_view(CloudPanelView())
            bot._cloud_view_added = True
    except Exception:
        pass
    print(f"✅ Bot online: {bot.user} | Prot: {len(PROTECTED_UIDS)} | Staff: {len(STAFF_IDS)} | Admins: {sorted(ADMIN_IDS)}")

@bot.event
async def on_close():
    global _session, fans_runner
    try:
        if cloud_fleet.is_running():
            await cloud_fleet.stop("Bot encerrando")
    except Exception:
        pass
    try:
        if fans_runner and not fans_runner.stop.is_set():
            fans_runner.stop_run()
    except Exception:
        pass
    if _session and not _session.closed:
        await _session.close()

# ============================================================
# SMART KICK LOOP
# ============================================================
async def smart_kick_loop(ctx, uid: str, duracao_s: int):
    uid = normalizar_uid(uid)
    inicio = time.monotonic()
    fim = inicio + duracao_s
    envios = 0
    cancelado = False
    ultimo_status = None
    ultimo_update = 0.0
    ultima_acao = "—"
    nome = await pegar_nome(uid)

    embed = discord.Embed(
        title=f"🎯 KickOP — {nome}",
        description=f"`UID:` {uid}\n`Status:` ⏳ Iniciando monitoramento...",
        color=discord.Color.blue()
    )
    embed.add_field(name="⏱️ Duração", value=fmt_duracao(duracao_s), inline=True)
    embed.add_field(name="📦 Combos", value="0", inline=True)
    embed.add_field(name="⏳ Restante", value=fmt_duracao(duracao_s), inline=True)
    embed.add_field(name="🎯 Última ação", value="—", inline=False)
    embed.set_footer(text="Online: capture/update (+kick se em sala) • Offline: pausa")

    try:
        msg = await ctx.send(embed=embed)
    except Exception:
        msg = None

    async def atualizar(status_txt=None, cor=None, acao=None):
        nonlocal ultimo_update, ultima_acao
        if msg is None:
            return
        agora = time.monotonic()
        if agora - ultimo_update < 1.0:
            return
        ultimo_update = agora
        if acao:
            ultima_acao = acao
        restante = max(0, int(fim - agora))
        embed.description = f"`UID:` {uid}\n`Status:` {status_txt or '—'}"
        embed.set_field_at(0, name="⏱️ Duração", value=fmt_duracao(duracao_s), inline=True)
        embed.set_field_at(1, name="📦 Combos", value=str(envios), inline=True)
        embed.set_field_at(2, name="⏳ Restante", value=fmt_duracao(restante), inline=True)
        embed.set_field_at(3, name="🎯 Última ação", value=ultima_acao, inline=False)
        if cor:
            embed.color = cor
        try:
            await msg.edit(embed=embed)
        except Exception:
            pass

    try:
        while time.monotonic() < fim:
            try:
                online = await check_online(uid)
            except Exception:
                online = False

            if not online:
                if ultimo_status != "offline":
                    ultimo_status = "offline"
                    await atualizar(
                        status_txt="⏸️ PAUSADO (jogador offline)",
                        cor=discord.Color.dark_grey(),
                        acao="Jogador fechou o jogo — aguardando abrir..."
                    )
                try:
                    await asyncio.sleep(10.0)
                except asyncio.CancelledError:
                    cancelado = True
                    raise
                continue

            try:
                ingame = await check_ingame(uid)
            except Exception:
                ingame = False

            try:
                data, err = await kick_combo(uid)
                envios += 1
                if data and data.get("mudou"):
                    ultimo_status = "em_sala"
                    await atualizar(status_txt="✅ Alvo saiu da sala", cor=discord.Color.green(), acao="✅ Alvo saiu da sala")
                elif ingame:
                    ultimo_status = "em_sala"
                    await atualizar(status_txt="🟢 EM SALA — combo enviado", cor=discord.Color.green(), acao=f"capture+update+kick {('| ' + err) if err else ''}")
                else:
                    ultimo_status = "online_fora"
                    await atualizar(status_txt="🟠 ONLINE (fora de sala)", cor=discord.Color.orange(), acao=f"capture+update {('| ' + err) if err else ''}")
            except Exception as e:
                await atualizar(status_txt="⚠️ Erro no combo", cor=discord.Color.red(), acao=f"{type(e).__name__}: {e}"[:60])

            try:
                await asyncio.sleep(2.5)
            except asyncio.CancelledError:
                cancelado = True
                raise

    except asyncio.CancelledError:
        cancelado = True
    except Exception as e:
        try:
            await ctx.send(f"❌ Erro no Loop: `{type(e).__name__}: {e}`")
        except Exception:
            pass
    finally:
        HOLDS.pop(uid, None)
        LOOP_OWNER.pop(uid, None)
        if msg is not None:
            restante = max(0, int(fim - time.monotonic()))
            embed.description = f"`UID:` {uid}\n`Status:` " + ("🛑 CANCELADO" if cancelado else "⏰ FINALIZADO")
            embed.set_field_at(0, name="⏱️ Duração", value=fmt_duracao(duracao_s), inline=True)
            embed.set_field_at(1, name="📦 Combos", value=str(envios), inline=True)
            embed.set_field_at(2, name="⏳ Restante", value=fmt_duracao(restante), inline=True)
            embed.set_field_at(3, name="🎯 Última ação", value=ultima_acao, inline=False)
            embed.color = discord.Color.dark_grey() if cancelado else discord.Color.green()
            embed.set_footer(text="Loop encerrado")
            try:
                await msg.edit(embed=embed)
            except Exception:
                pass

@bot.command(name="kickOP", aliases=["kop"], help="🎯 LOOP: offline=pausa total; online=capture/update (+kick se em sala). !kickOP <uid> <tempo>")
async def kickOP(ctx, uid: str, duracao: str):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    if uid in HOLDS:
        return await enviar_erro(ctx, "Já existe loop nesse UID.")
    autor_id = ctx.author.id
    loops_do_autor = sum(1 for owner in LOOP_OWNER.values() if owner == autor_id)
    if loops_do_autor >= 10:
        return await enviar_erro(ctx, "Limite: você já tem 10 loops ativos.")
    HOLDS[uid] = asyncio.create_task(smart_kick_loop(ctx, uid, seg))
    LOOP_OWNER[uid] = autor_id

@bot.command(name="charge", aliases=["ck"], help="Alias do !kickOP")
async def charge(ctx, uid: str, duracao: str):
    await kickOP(ctx, uid, duracao)

@bot.command(name="stop", help="Para loop: !stop <uid> ou !stop all")
async def stop(ctx, alvo: str):
    if alvo.lower() == "all":
        n = 0
        for uid, task in list(HOLDS.items()):
            task.cancel()
            HOLDS.pop(uid, None)
            LOOP_OWNER.pop(uid, None)
            n += 1
        return await ctx.send(f"🛑 **{n} loops cancelados.**")
    try:
        uid = normalizar_uid(alvo)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    task = HOLDS.get(uid)
    if not task:
        return await enviar_erro(ctx, f"Nenhum loop em `{uid}`.")
    task.cancel()
    HOLDS.pop(uid, None)
    LOOP_OWNER.pop(uid, None)
    await ctx.send(f"🛑 Loop parado → **{await pegar_nome(uid)}**")

@bot.command(name="holdstop", hidden=True)
async def holdstop(ctx, uid: str):
    await stop(ctx, uid)

# ============================================================
# NOTIFICAÇÃO — COMANDOS PÚBLICOS
# ============================================================
@bot.command(name="noti", help="📨 Envia notificação única. Uso: !noti <uid> <texto>")
async def noti_cmd(ctx, uid: str, *, texto: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    if not texto or not texto.strip():
        return await enviar_erro(ctx, "Informe o texto da notificação.")
    await ctx.send(f"📨 Enviando notificação → `{uid}`...")
    data, err = await send_noti(uid, texto)
    if err:
        return await enviar_erro(ctx, f"Falha: {err}")
    if not data or not data.get("ok"):
        return await enviar_erro(ctx, f"Falha: {data.get('erro') if data else 'sem resposta'}")
    await ctx.send(embed=discord.Embed(
        title="📨 Notificação enviada",
        description=f"`UID:` {uid}\n`Texto:` {texto[:200]}",
        color=discord.Color.green()
    ))

async def noti_loop(ctx, uid: str, texto: str, duracao_s: int):
    uid = normalizar_uid(uid)
    inicio = time.monotonic()
    fim = inicio + duracao_s
    envios = 0
    cancelado = False
    ultimo_status = None
    ultimo_update = 0.0
    ultima_acao = "—"
    nome = await pegar_nome(uid)

    embed = discord.Embed(
        title=f"📨 NotiLoop — {nome}",
        description=f"`UID:` {uid}\n`Status:` ⏳ Iniciando monitoramento...",
        color=discord.Color.blue()
    )
    embed.add_field(name="⏱️ Duração", value=fmt_duracao(duracao_s), inline=True)
    embed.add_field(name="📨 Envios", value="0", inline=True)
    embed.add_field(name="⏳ Restante", value=fmt_duracao(duracao_s), inline=True)
    embed.add_field(name="🎯 Última ação", value="—", inline=False)
    embed.set_footer(text="Notificação a cada 1s • Online: envia • Offline: pausa")

    try:
        msg = await ctx.send(embed=embed)
    except Exception:
        msg = None

    async def atualizar(status_txt=None, cor=None, acao=None):
        nonlocal ultimo_update, ultima_acao
        if msg is None:
            return
        agora = time.monotonic()
        if agora - ultimo_update < 1.0:
            return
        ultimo_update = agora
        if acao:
            ultima_acao = acao
        restante = max(0, int(fim - agora))
        embed.description = f"`UID:` {uid}\n`Status:` {status_txt or '—'}"
        embed.set_field_at(0, name="⏱️ Duração", value=fmt_duracao(duracao_s), inline=True)
        embed.set_field_at(1, name="📨 Envios", value=str(envios), inline=True)
        embed.set_field_at(2, name="⏳ Restante", value=fmt_duracao(restante), inline=True)
        embed.set_field_at(3, name="🎯 Última ação", value=ultima_acao, inline=False)
        if cor:
            embed.color = cor
        try:
            await msg.edit(embed=embed)
        except Exception:
            pass

    try:
        while time.monotonic() < fim:
            try:
                online = await check_online(uid)
            except Exception:
                online = False

            if not online:
                if ultimo_status != "offline":
                    ultimo_status = "offline"
                    await atualizar(
                        status_txt="⏸️ PAUSADO (jogador offline)",
                        cor=discord.Color.dark_grey(),
                        acao="Jogador fechou o jogo — aguardando abrir..."
                    )
                try:
                    await asyncio.sleep(10.0)
                except asyncio.CancelledError:
                    cancelado = True
                    raise
                continue

            try:
                ingame = await check_ingame(uid)
            except Exception:
                ingame = False

            try:
                data, err = await send_noti(uid, texto)
                envios += 1
                if data and data.get("ok"):
                    ultimo_status = "em_sala" if ingame else "online_fora"
                    await atualizar(
                        status_txt="✅ Notificação enviada",
                        cor=discord.Color.green(),
                        acao=f"envio #{envios} {('| ⚠️ ' + err) if err else ''}"
                    )
                elif err:
                    await atualizar(
                        status_txt="⚠️ Erro no envio",
                        cor=discord.Color.red(),
                        acao=f"{err[:60]}"
                    )
                else:
                    await atualizar(
                        status_txt="➡️ Enviado (sem confirmação)",
                        cor=discord.Color.orange(),
                        acao=f"envio #{envios}"
                    )
            except Exception as e:
                await atualizar(status_txt="⚠️ Erro no envio", cor=discord.Color.red(), acao=f"{type(e).__name__}: {e}"[:60])

            try:
                await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                cancelado = True
                raise

    except asyncio.CancelledError:
        cancelado = True
    except Exception as e:
        try:
            await ctx.send(f"❌ Erro no NotiLoop: `{type(e).__name__}: {e}`")
        except Exception:
            pass
    finally:
        HOLDS.pop(uid, None)
        LOOP_OWNER.pop(uid, None)
        if msg is not None:
            restante = max(0, int(fim - time.monotonic()))
            embed.description = f"`UID:` {uid}\n`Status:` " + ("🛑 CANCELADO" if cancelado else "⏰ FINALIZADO")
            embed.set_field_at(0, name="⏱️ Duração", value=fmt_duracao(duracao_s), inline=True)
            embed.set_field_at(1, name="📨 Envios", value=str(envios), inline=True)
            embed.set_field_at(2, name="⏳ Restante", value=fmt_duracao(restante), inline=True)
            embed.set_field_at(3, name="🎯 Última ação", value=ultima_acao, inline=False)
            embed.color = discord.Color.dark_grey() if cancelado else discord.Color.green()
            embed.set_footer(text="Loop encerrado")
            try:
                await msg.edit(embed=embed)
            except Exception:
                pass

@bot.command(name="notiloop", aliases=["notilop"], help="📨 Loop de notificação (1s). Uso: !notiloop <uid> <texto> <tempo>")
async def notiloop_cmd(ctx, uid: str, *, resto: str):
    partes = resto.rsplit(None, 1)
    if len(partes) < 2:
        return await enviar_erro(ctx, "Uso: `!notiloop <uid> <texto> <tempo>` (ex: `!notiloop 123456 Bom dia pessoal 5m`)")
    texto, duracao = partes[0].strip(), partes[1].strip()
    if not texto:
        return await enviar_erro(ctx, "Uso: `!notiloop <uid> <texto> <tempo>` (ex: `!notiloop 123456 Bom dia pessoal 5m`)")
    texto = texto[:200]
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    if uid in HOLDS:
        return await enviar_erro(ctx, "Já existe loop nesse UID.")
    autor_id = ctx.author.id
    loops_do_autor = sum(1 for owner in LOOP_OWNER.values() if owner == autor_id)
    if loops_do_autor >= 10:
        return await enviar_erro(ctx, "Limite: você já tem 10 loops ativos.")
    HOLDS[uid] = asyncio.create_task(noti_loop(ctx, uid, texto, seg))
    LOOP_OWNER[uid] = autor_id

# ============================================================
# CLOUD COMMANDS (painel único com mapas dentro)
# ============================================================
@bot.group(name="cloud", invoke_without_command=True, help="☁️ Cloud Room + Mapas (painel) — liberado para todos")
async def cloud_group(ctx):
    cloud_fleet._maps_cache = await fetch_maps_from_worker()
    await cloud_fleet.send_panel(ctx.channel, force_new=True)

@cloud_group.command(name="start", help="!cloud start <salas> <max_players> <aid> [nome] [segundos]")
async def cloud_start(ctx, salas: int, max_players: int, aid: str, nome: str = "", segundos: int = 0):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    if cloud_fleet.is_running():
        return await enviar_erro(ctx, "Cloud já está ativo. Use !cloud stop.")
    cloud_fleet._maps_cache = await fetch_maps_from_worker()
    ok_start, msg = await cloud_fleet.start(ctx.channel, salas, max_players, aid, nome, segundos)
    if not ok_start:
        return await enviar_erro(ctx, msg)
    await cloud_fleet.send_panel(ctx.channel, force_new=True)
    await ctx.send("✅ Cloud iniciado.", delete_after=5)

@cloud_group.command(name="stop", help="Para o Cloud")
async def cloud_stop(ctx):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    if not cloud_fleet.is_running():
        return await ctx.send("🔴 Cloud já está parado.")
    await cloud_fleet.stop("!cloud stop")
    await ctx.send("🛑 Cloud parado.", delete_after=5)

@cloud_group.command(name="status", help="Reenvia o painel atualizado (liberado para todos)")
async def cloud_status(ctx):
    cloud_fleet._maps_cache = await fetch_maps_from_worker()
    await cloud_fleet.send_panel(ctx.channel, force_new=True)

@cloud_group.command(name="rename", help="Altera o nome da sala (record): !cloud rename <novo_nome>")
async def cloud_rename(ctx, *, novo_nome: str):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    acc, state_path, err = load_cloud_session()
    if err:
        return await enviar_erro(ctx, err)
    rec = await record_info(acc)
    await push_meta(acc, novo_nome, rec.get("room_memo"))
    await asyncio.sleep(1.2)
    rec2 = await record_info(acc)
    if cloud_fleet.is_running():
        cloud_fleet.record = rec2
        await cloud_fleet.update_panel(force=True)
    await ctx.send(embed=discord.Embed(
        title="☁️ Record renomeado",
        description=f"Nome: `{rec2.get('room_name')}`\nNick: `{rec2.get('nick_name')}`",
        color=discord.Color.green() if rec2.get("room_name") == novo_nome else discord.Color.orange()
    ))

# ============================================================
# ADMIN / STAFF / WHITELIST
# ============================================================
@bot.command(name="addstaff", help="Adiciona staff (Só Dono)")
async def addstaff(ctx, membro: discord.Member):
    if not is_admin(ctx):
        return await enviar_erro(ctx, "Só o dono.")
    if membro.id in STAFF_IDS:
        return await ctx.send("Já é staff.")
    STAFF_IDS.add(membro.id)
    await salvar_staff()
    await ctx.send(embed=discord.Embed(title="👥 Staff +", description=f"{membro.mention} adicionado.", color=discord.Color.green()))

@bot.command(name="removestaff", help="Remove staff (Só Dono)")
async def removestaff(ctx, membro: discord.Member):
    if not is_admin(ctx):
        return await enviar_erro(ctx, "Só o dono.")
    STAFF_IDS.discard(membro.id)
    await salvar_staff()
    await ctx.send(f"👥 **{membro.display_name}** removido.")

@bot.command(name="stafflist", help="Lista staff (Só Dono)")
async def stafflist(ctx):
    if not is_admin(ctx):
        return await enviar_erro(ctx, "Só o dono.")
    e = discord.Embed(title="👥 Staff", color=discord.Color.blue())
    for sid in STAFF_IDS:
        membro = ctx.guild.get_member(sid)
        if membro is None:
            try:
                membro = await ctx.guild.fetch_member(sid)
            except Exception:
                membro = None
        nome = membro.display_name if membro else f"ID {sid}"
        e.add_field(name=nome, value=f"`{sid}`", inline=True)
    await ctx.send(embed=e)

@bot.command(name="purge", help="Apaga mensagens do canal (Admin). Uso: !purge [all|qtd]")
async def purge(ctx, arg: str = None):
    if not is_admin(ctx):
        return await enviar_erro(ctx, "Só o dono.")
    canal = ctx.channel
    if not isinstance(canal, (discord.TextChannel, discord.Thread)):
        return await enviar_erro(ctx, f"Este tipo de canal não suporta purge: `{type(canal).__name__}`")

    if arg is None or arg.lower() == "all":
        total = 0
        while True:
            try:
                deleted = await canal.purge(limit=100, bulk=True)
            except discord.Forbidden:
                return await enviar_erro(ctx, "O bot não tem permissão `Manage Messages` neste canal.")
            except Exception as e:
                return await enviar_erro(ctx, f"Falha ao apagar: {type(e).__name__}: {e}")
            total += len(deleted)
            if len(deleted) < 100:
                break
        await ctx.send(f"🧹 **{total}** mensagens apagadas.", delete_after=5)
    else:
        try:
            quantidade = int(arg)
        except ValueError:
            return await enviar_erro(ctx, "Use `!purge` (tudo), `!purge all` ou `!purge <número>`.")
        try:
            deleted = await canal.purge(limit=quantidade, bulk=True)
        except discord.Forbidden:
            return await enviar_erro(ctx, "O bot não tem permissão `Manage Messages` neste canal.")
        except Exception as e:
            return await enviar_erro(ctx, f"Falha ao apagar: {type(e).__name__}: {e}")
        await ctx.send(f"🧹 **{len(deleted)}** mensagens apagadas.", delete_after=5)

@bot.command(name="whis", help="Protege UID (Staff)")
async def whis(ctx, uid: str):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if uid in PROTECTED_UIDS:
        return await ctx.send("Já protegido.")
    PROTECTED_UIDS.add(uid)
    await salvar_protegidos()
    await ctx.send(embed=discord.Embed(title="🛡️ Protegido", description=f"**{await pegar_nome(uid)}** (`{uid}`)", color=discord.Color.green()))

@bot.command(name="unwhis", help="Remove proteção (Staff)")
async def unwhis(ctx, uid: str):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if uid not in PROTECTED_UIDS:
        return await ctx.send("Não protegido.")
    PROTECTED_UIDS.discard(uid)
    await salvar_protegidos()
    await ctx.send(embed=discord.Embed(title="🛡️ Removido", description=f"**{await pegar_nome(uid)}** (`{uid}`)", color=discord.Color.orange()))

@bot.command(name="whislist", help="Lista protegidos (Staff)")
async def whislist(ctx):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Perm: Staff.")
    if not PROTECTED_UIDS:
        return await ctx.send("Vazia.")
    e = discord.Embed(title=f"🛡️ Whitelist ({len(PROTECTED_UIDS)})", color=discord.Color.blue())
    for uid in list(PROTECTED_UIDS)[:25]:
        e.add_field(name=await pegar_nome(uid), value=f"`{uid}`", inline=True)
    await ctx.send(embed=e)

# ============================================================
# CONSULTAS
# ============================================================
@bot.command(name="status", help="Verifica se está online/em sala")
async def status(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    data, err = await get_friend_info(uid)
    if data is None:
        return await enviar_erro(ctx, err)
    if data.get("erro"):
        return await enviar_erro(ctx, data["erro"])
    sala = data.get("sala")
    nome = data.get("nick") or await pegar_nome(uid)
    if not data.get("online"):
        await ctx.send(f"⏸️ **{nome}** está offline (jogo fechado).")
    elif data.get("emJogo") and sala:
        e = discord.Embed(title=f"🟢 {nome} em jogo", color=discord.Color.green())
        e.add_field(name="Sala", value=str(sala.get("roomname") or "?"), inline=True)
        e.add_field(name="Host", value="Sim" if sala.get("isHost") else "Não", inline=True)
        await ctx.send(embed=e)
    else:
        await ctx.send(f"🟠 **{nome}** online, fora de sala.")

@bot.command(name="info", help="Friend_info COMPLETO")
async def info(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    data, err = await get_friend_info(uid)
    if data is None:
        return await enviar_erro(ctx, err)
    if data.get("erro"):
        return await enviar_erro(ctx, data["erro"])
    if not data.get("encontrado"):
        return await enviar_erro(ctx, "Não encontrado")

    bi = data.get("baseinfo", {})
    pr = data.get("perfil", {})
    sala = data.get("sala", {})
    e = discord.Embed(
        title=f"🔎 {ok(data.get('nick'))}",
        description=ok(pr.get("moodText")) or "Sem status",
        color=discord.Color.green() if data.get("online") else discord.Color.dark_grey()
    )
    if pr.get("avatar"):
        e.set_thumbnail(url=pr["avatar"])
    e.add_field(name="UID", value=f"`{uid}`", inline=True)
    e.add_field(name="Online", value="🟢 Sim" if data.get("online") else "🔴 Não", inline=True)
    e.add_field(name="Em jogo", value="🎮 Sim" if data.get("emJogo") else "—", inline=True)
    if sala:
        e.add_field(name="Sala", value=str(sala.get("roomname") or "?"), inline=False)
    if bi.get("lastLogin"):
        e.add_field(name="Último login", value=bi["lastLogin"], inline=False)
    await ctx.send(embed=e)

# ============================================================
# RUN
# ============================================================
if __name__ == "__main__":
    bot.run(settings.DISCORD_TOKEN)