# bot.py — Mini World Bot Final (Permissões: Admin > Staff(Whitelist) > Público(Tudo))
# Requisitos: pip install discord.py aiohttp cachetools python-dotenv
# Config: .env com DISCORD_TOKEN, WORKER_URL, RPC_UIN, ADMIN_IDS=[...], KEEPER_* (opcional)

import os
import re
import json
import time
import asyncio
import tempfile
import hashlib
import base64
import secrets
import urllib.parse
from typing import Optional, Dict, Any, List, Set

import discord
from discord.ext import commands
import aiohttp
from cachetools import TTLCache

# ============================================================
# CONFIG / SETTINGS (Stdlib only)
# ============================================================
def getenv(key: str, default: str = "") -> str:
    v = os.getenv(key)
    return v if v is not None and v != "" else default

class Settings:
    DISCORD_TOKEN: str = os.getenv("DISCORD_TOKEN", "")
    WORKER_URL: str = os.getenv("WORKER_URL", "https://mini-worldmap.apiminiworld.workers.dev")
    RPC_UIN: str = os.getenv("RPC_UIN", "1338660860")
    ADMIN_IDS_RAW: str = os.getenv("ADMIN_IDS", "[]")
    KEEPER_UIN: str = os.getenv("KEEPER_UIN", "1359475089")
    KEEPER_S2: str = os.getenv("KEEPER_S2", "")
    KEEPER_S2T: str = os.getenv("KEEPER_S2T", "")
    RPC_KEY: str = os.getenv("RPC_KEY", "#Chat@Push.99#")
    ROOM_KEY: str = os.getenv("ROOM_KEY", "f5711eb1640712de051e5aedc35329c3")
    API_KEYS: list = json.loads(os.getenv("API_KEYS", '["dev-key"]'))

settings = Settings()

try:
    ADMIN_IDS: Set[int] = set(json.loads(settings.ADMIN_IDS_RAW))
except Exception:
    ADMIN_IDS = set()

# ============================================================
# CONSTANTES / GLOBAIS
# ============================================================
PROTECTED_FILE = "protegidos.json"
STAFF_FILE = "staff.json"

PROTECTED_UIDS: Set[str] = set()
STAFF_IDS: Set[int] = set()
HOLDS: Dict[str, asyncio.Task] = {}

_save_lock = asyncio.Lock()
_worker_sema = asyncio.Semaphore(3)
_nick_cache = TTLCache(maxsize=500, ttl=300)
_session: Optional[aiohttp.ClientSession] = None

GAME_HEADERS = {'User-Agent': 'Rainbow/1.0 (WindowsPlayer; U; Linux 10.0; pt)', 'Accept': '*/*', 'Accept-Encoding': 'deflate, gzip', 'Connection': 'keep-alive'}
UA_OKHTTP = "okhttp/3.12.0"

RPC_KEY = settings.RPC_KEY
CIPHER = (18, 35, 52, 69)

# ============================================================
# UTILIDADES / CRYPTO / HELPERS
# ============================================================
def normalizar_uid(uid: str) -> str:
    uid = str(uid).strip()
    if not re.fullmatch(r"\d{6,12}", uid): raise ValueError(f"UID inválido: `{uid}` (6-12 dígitos)")
    if len(uid) == 9 and not uid.startswith("1"): return "1" + uid
    return uid

def parse_duracao(s: str) -> int:
    if not s: return 0
    m = re.fullmatch(r"(\d+)\s*([smhd]?)", s.strip().lower())
    if not m: raise ValueError(f"Duração inválida: `{s}` (ex: 30s, 5m, 1h, 1d)")
    n, u = int(m.group(1)), m.group(2) or "s"
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[u]

def fmt_duracao(seg: int) -> str:
    if seg <= 0: return "0s"
    partes = []
    for nome, f in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seg >= f: q, seg = divmod(seg, f); partes.append(f"{q}{nome}")
    return " ".join(partes) or "0s"

def ok(v): return "sucesso" if v is None or isinstance(v, (dict, list)) else v

def sanitizar(obj):
    if obj is None: return "sucesso"
    if isinstance(obj, list): return [sanitizar(x) for x in obj]
    if isinstance(obj, dict):
        proibidas = {"enviado", "resposta", "raw", "bruto", "extend_data", "auth", "token", "mmsum", "cthash", "s2", "s2t"}
        return {k: sanitizar(v) for k, v in obj.items() if k not in proibidas}
    return obj

def bloco_seguro(texto: str, lang="json", max_b=4):
    if not texto: return []
    blocos = [texto[i:i+1900] for i in range(0, len(texto), 1900)]
    out = [f"```{lang}\n{b}\n```" for b in blocos[:max_b]]
    if len(blocos) > max_b: out.append(f"⚠️ Truncado ({max_b}/{len(blocos)} blocos)")
    return out

async def enviar_erro(ctx, msg):
    e = discord.Embed(title="❌ Erro", description=str(msg)[:2000], color=discord.Color.red())
    await ctx.send(embed=e)

# --- Crypto RPC ---
def rot3xor_encrypt(data: bytes) -> bytes:
    out = bytearray(len(data))
    for i, b in enumerate(data): out[i] = (((b << 3) | (b >> 5)) & 0xFF) ^ CIPHER[i % 4]
    return bytes(out)

def rot3xor_decrypt(data: bytes) -> bytes:
    out = bytearray(len(data))
    for i, b in enumerate(data):
        c = (b ^ CIPHER[i % 4]) & 0xFF
        out[i] = ((c >> 3) | (c << 5)) & 0xFF
    return bytes(out)

def b64_custom_encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode().replace('+', '-').replace('/', ';').replace('=', '_')

def b64_custom_decode(text: str) -> bytes:
    s = text.replace('-', '+').replace(';', '/').replace('_', '=')
    s += '=' * ((4 - len(s) % 4) % 4)
    return base64.b64decode(s)

def make_auth(uin: str, ts: int = None) -> tuple[str, str]:
    if ts is None: ts = int(time.time())
    ts_str = str(ts)
    auth = hashlib.md5((ts_str + RPC_KEY + str(uin)).encode()).hexdigest()
    return ts_str, auth

def encode_extend(payload: list) -> str:
    blob = json.dumps(payload, separators=(',', ':'), ensure_ascii=False).encode()
    return b64_custom_encode(rot3xor_encrypt(blob))

def build_rpc_url(uin: str, payload: list) -> str:
    ts, auth = make_auth(uin)
    ed = encode_extend(payload)
    q = f"uid={uin}&time={ts}&auth={auth}&extend_data={urllib.parse.quote(ed, safe='')}"
    return f"http://shequ.miniworldgame.com:19601/minilb/rpc/?{q}"

# ============================================================
# PERSISTÊNCIA ATÔMICA
# ============================================================
async def atomic_save(path: str, data: Set):
    async with _save_lock:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with tempfile.NamedTemporaryFile("w", delete=False, dir=os.path.dirname(path), prefix=os.path.basename(path) + ".") as tf:
            json.dump(sorted(list(data)), tf, indent=2, ensure_ascii=False)
            tmp = tf.name
        os.replace(tmp, path)

async def load_json_set(path: str) -> Set:
    if not os.path.exists(path): return set()
    async with _save_lock:
        with open(path, "r", encoding="utf-8") as f: return set(json.load(f))

async def carregar_tudo():
    global PROTECTED_UIDS, STAFF_IDS
    PROTECTED_UIDS = await load_json_set(PROTECTED_FILE)
    STAFF_IDS = {int(x) for x in await load_json_set(STAFF_FILE)}

async def salvar_protegidos(): await atomic_save(PROTECTED_FILE, PROTECTED_UIDS)
async def salvar_staff(): await atomic_save(STAFF_FILE, STAFF_IDS)

# ============================================================
# PERMISSÕES (FINAL)
# ============================================================
def is_admin(ctx): return ctx.author.id in ADMIN_IDS
def is_staff(ctx): return ctx.author.id in ADMIN_IDS or ctx.author.id in STAFF_IDS
def is_protegido(uid): return str(uid) in PROTECTED_UIDS

async def verificar_protegido(ctx, uid):
    if is_protegido(uid):
        nome = await pegar_nome(uid)
        await ctx.send(embed=discord.Embed(title="🛡️ Protegido", description=f"**{nome}** (`{uid}`) está na whitelist.", color=discord.Color.blue()))
        return True
    return False

# ============================================================
# CACHE DE NOMES
# ============================================================
async def pegar_nome(uid: str) -> str:
    uid = str(uid)
    if uid in _nick_cache: return _nick_cache[uid]
    data, _ = await get_worker("/perfil", {"uin": uid}, timeout=10)
    if data and data.get("nick") and data["nick"] != "Desconhecido": _nick_cache[uid] = data["nick"]; return data["nick"]
    data2, _ = await get_worker("/rpc/estado", {"uin": uid}, timeout=10)
    if data2 and data2.get("nick"): _nick_cache[uid] = data2["nick"]; return data2["nick"]
    _nick_cache[uid] = uid; return uid

# ============================================================
# HTTP WORKER
# ============================================================
async def get_worker(path: str, params: dict = None, timeout: int = 35):
    async with _worker_sema:
        url = f"{settings.WORKER_URL}{path}"
        try:
            async with _session.get(url, params=params or {}, timeout=aiohttp.ClientTimeout(total=timeout)) as resp:
                if resp.status == 429: return None, "HTTP 429 - Rate Limit"
                try: data = await resp.json()
                except: return None, f"HTTP {resp.status} - Invalid JSON"
                if isinstance(data, dict) and data.get("erro"): return data, data["erro"]
                return data, None
        except asyncio.TimeoutError: return None, f"Timeout {timeout}s"
        except Exception as e: return None, f"Rede: {type(e).__name__}"

# ============================================================
# AÇÕES RPC
# ============================================================
async def kick_combo(uid: str) -> tuple[dict, str]:
    return await get_worker("/rpc/kick", {"alvo": uid, "uin": settings.RPC_UIN}, timeout=30)

async def check_ingame(uid: str) -> bool:
    data, _ = await get_worker("/rpc/estado", {"uin": uid}, timeout=10)
    if not data: return False
    sala = data.get("sala")
    return bool(data.get("emJogo") and sala and sala.get("roomname"))

async def send_routemore(route: str, target_uid: str, body: Any, requester_uin: str = None) -> tuple[dict, str]:
    uin = requester_uin or settings.RPC_UIN
    payload = ["buddysvr", "routemore", [route, int(target_uid), body]]
    url = build_rpc_url(uin, payload)
    async with _session.get(url, headers=GAME_HEADERS, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        body_bytes = await resp.read()
    if not body_bytes: return None, "Empty response"
    try:
        text = body_bytes.decode().strip()
        buf = b64_custom_decode(text)
        dec = rot3xor_decrypt(buf)
        return json.loads(dec.decode('utf-8')), None
    except Exception as e:
        return None, f"Decode fail: {e}"

# ============================================================
# SMART KICK LOOP (!kickOP / !charge)
# ============================================================
async def smart_kick_loop(ctx, uid: str, duracao_s: int):
    uid = str(uid)
    inicio = time.monotonic()
    fim = inicio + duracao_s
    envios = 0
    cancelado = False
    ultimo_status = None

    try:
        while time.monotonic() < fim:
            ingame = await check_ingame(uid)
            agora = time.monotonic()
            restante = int(fim - agora)

            if ingame != ultimo_status:
                status_txt = "🟢 ENTROU NA SALA" if ingame else "🔴 SAIU DA SALA"
                await ctx.send(f"**{await pegar_nome(uid)}** → {status_txt} | ⏳ {fmt_duracao(restante)}")
                ultimo_status = ingame

            if ingame:
                kick_data, kick_erro = await kick_combo(uid)
                envios += 1
                status = "✅" if kick_data and kick_data.get("mudou") else ("⚠️" if kick_erro else "➡️")
                if envios % 10 == 1 or kick_erro:
                    await ctx.send(f"`[{envios}]` {status} Combo → **{await pegar_nome(uid)}** | ⏳ {fmt_duracao(restante)}")

            try:
                await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                cancelado = True
                raise

    except asyncio.CancelledError:
        cancelado = True
    except Exception as e:
        await ctx.send(f"❌ Erro no Loop: `{type(e).__name__}: {e}`")
    finally:
        HOLDS.pop(uid, None)
        try:
            nome = await pegar_nome(uid)
            if cancelado:
                await ctx.send(f"🛑 **Loop CANCELADO** → **{nome}** | Total combos: {envios}")
            else:
                await ctx.send(f"⏰ **Loop FINALIZADO (Tempo)** → **{nome}** | Total combos: {envios}")
        except: pass

# ============================================================
# BOT SETUP
# ============================================================
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

@bot.event
async def on_ready():
    global _session
    _session = aiohttp.ClientSession()
    await carregar_tudo()
    print(f"✅ Bot online: {bot.user} | Prot: {len(PROTECTED_UIDS)} | Staff: {len(STAFF_IDS)}")

@bot.event
async def on_close():
    if _session: await _session.close()

# ============================================================
# COMANDOS: ADMIN (SÓ DONO)
# ============================================================
@bot.command(name="addstaff", help="Adiciona staff (Só Dono)")
async def addstaff(ctx, membro: discord.Member):
    if not is_admin(ctx): return await enviar_erro(ctx, "Só o dono.")
    if membro.id in STAFF_IDS: return await ctx.send("Já é staff.")
    STAFF_IDS.add(membro.id); await salvar_staff()
    await ctx.send(embed=discord.Embed(title="👥 Staff +", description=f"{membro.mention} adicionado.", color=discord.Color.green()))

@bot.command(name="removestaff", help="Remove staff (Só Dono)")
async def removestaff(ctx, membro: discord.Member):
    if not is_admin(ctx): return await enviar_erro(ctx, "Só o dono.")
    STAFF_IDS.discard(membro.id); await salvar_staff()
    await ctx.send(f"👥 **{membro.display_name}** removido.")

@bot.command(name="stafflist", help="Lista staff (Só Dono)")
async def stafflist(ctx):
    if not is_admin(ctx): return await enviar_erro(ctx, "Só o dono.")
    e = discord.Embed(title="👥 Staff", color=discord.Color.blue())
    for sid in STAFF_IDS: e.add_field(name=ctx.guild.get_member(sid) or f"ID {sid}", value=f"`{sid}`", inline=True)
    await ctx.send(embed=e)

# ============================================================
# WHITELIST (STAFF + ADMIN)
# ============================================================
@bot.command(name="whis", help="Protege UID (Staff)")
async def whis(ctx, uid: str):
    if not is_staff(ctx): return await enviar_erro(ctx, "Perm: Staff.")
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    if uid in PROTECTED_UIDS: return await ctx.send("Já protegido.")
    PROTECTED_UIDS.add(uid); await salvar_protegidos()
    await ctx.send(embed=discord.Embed(title="🛡️ Protegido", description=f"**{await pegar_nome(uid)}** (`{uid}`)", color=discord.Color.green()))

@bot.command(name="unwhis", help="Remove proteção (Staff)")
async def unwhis(ctx, uid: str):
    if not is_staff(ctx): return await enviar_erro(ctx, "Perm: Staff.")
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    if uid not in PROTECTED_UIDS: return await ctx.send("Não protegido.")
    PROTECTED_UIDS.discard(uid); await salvar_protegidos()
    await ctx.send(embed=discord.Embed(title="🛡️ Removido", description=f"**{await pegar_nome(uid)}** (`{uid}`)", color=discord.Color.orange()))

@bot.command(name="whislist", help="Lista protegidos (Staff)")
async def whislist(ctx):
    if not is_staff(ctx): return await enviar_erro(ctx, "Perm: Staff.")
    if not PROTECTED_UIDS: return await ctx.send("Vazia.")
    e = discord.Embed(title=f"🛡️ Whitelist ({len(PROTECTED_UIDS)})", color=discord.Color.blue())
    for uid in list(PROTECTED_UIDS)[:25]: e.add_field(name=await pegar_nome(uid), value=f"`{uid}`", inline=True)
    await ctx.send(embed=e)

# ============================================================
# PÚBLICO: CONSULTAS & SALAS
# ============================================================
@bot.command(name="status", help="Verifica se está em sala")
async def status(ctx, uid: str):
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    data, err = await get_worker("/rpc/estado", {"uin": uid})
    if data is None: return await enviar_erro(ctx, err)
    sala = data.get("sala")
    nome = await pegar_nome(uid)
    if data.get("emJogo") and sala:
        e = discord.Embed(title=f"🟢 {nome} em jogo", color=discord.Color.green())
        e.add_field(name="Sala", value=sala.get("roomname", "?"), inline=True)
        e.add_field(name="Host", value="Sim" if sala.get("isHost") else "Não", inline=True)
        await ctx.send(embed=e)
    else: await ctx.send(f"🔴 **{nome}** fora de sala.")

@bot.command(name="info", help="Friend_info COMPLETO")
async def info(ctx, uid: str, bruto: str = None):
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    data, err = await get_worker("/friend_info", {"uin": uid}, timeout=30)
    if data is None: return await enviar_erro(ctx, err)
    if not data.get("encontrado"): return await enviar_erro(ctx, data.get("erro", "Não encontrado"))
    
    bi = data.get("baseinfo", {}); pr = data.get("perfil", {}); sala = data.get("sala", {}); rel = data.get("relacoes", {}); raw = data.get("raw", {}); nick = data.get("nick", "?"); online = data.get("online"); em_jogo = data.get("emJogo")
    e = discord.Embed(title=f"🔎 {ok(nick)}", description=ok(pr.get("moodText")) or "Sem status", color=discord.Color.green() if online else discord.Color.dark_grey())
    if pr.get("avatar"): e.set_thumbnail(url=pr["avatar"])
    e.add_field(name="🆔 UID", value=f"`{uid}`", inline=True); e.add_field(name="🟢 Online", value="Sim" if online else "Não", inline=True); e.add_field(name="🎮 Em Jogo", value="Sim" if em_jogo else "Não", inline=True)
    bi_txt = f"ApiID: `{ok(bi.get('apiiD'))}`\nCltVersion: `{ok(bi.get('cltVersion'))}`\nModel: `{ok(bi.get('model'))}`\nSkinID: `{ok(bi.get('skinId'))}`\nÚltimo Login: `{ok(bi.get('lastLogin'))}`"
    e.add_field(name="📋 BaseInfo", value=bi_txt, inline=True)
    gen_map = {1: "Masculino", 2: "Feminino"}; gen = gen_map.get(pr.get("genero"), "Outro")
    pr_txt = f"País: `{ok(pr.get('pais'))}`\nGênero: `{gen}`\nIdioma: `{ok(pr.get('idioma'))}`\nDownloads: `{ok(pr.get('downloads'))}`\nAtualizado: `{ok(pr.get('atualizado'))}`"
    e.add_field(name="👤 Perfil", value=pr_txt, inline=True)
    if sala:
        sala_txt = f"Nome: **{ok(sala.get('roomname'))}**\nPlayers: `{ok(sala.get('curPlayerNum'))}/{ok(sala.get('maxPlayerNum'))}`\nHost: `{'Sim' if sala.get('isHost') else 'Não'}`\nRoomID: `{ok(sala.get('roomID'))}`\nTipo: `{ok(sala.get('roomtype'))}`\nLabel: `{ok(sala.get('roomlabel'))}`"
        e.add_field(name="🏠 Sala Atual", value=sala_txt, inline=False)
    if rel: e.add_field(name="🤝 Relações", value="\n".join(f"`{k}`: {v}" for k, v in list(rel.items())[:10])[:1000], inline=False)
    if data.get("statusinfo"): e.add_field(name="📡 StatusInfo (Raw)", value=f"```\n{str(data['statusinfo'])[:500]}\n```", inline=False)
    await ctx.send(embed=e)
    if bruto and bruto.lower() in ("bruto", "raw", "tudo"):
        for b in bloco_seguro(json.dumps(sanitizar(raw), indent=2, ensure_ascii=False)): await ctx.send(b)

@bot.command(name="nick", help="Nick rápido")
async def nick_cmd(ctx, uid: str):
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    data, err = await get_worker("/nick", {"uin": uid}, timeout=15)
    if data is None: return await enviar_erro(ctx, err)
    await ctx.send(embed=discord.Embed(title="👤 Nick", description=f"**{ok(data.get('nick'))}**", color=discord.Color.blue()).add_field(name="UID", value=f"`{uid}`", inline=True).add_field(name="Online", value="🟢" if data.get("online") else "🔴", inline=True))

@bot.command(name="perfil", help="Perfil HTTP (Game) Expandido")
async def perfil(ctx, uid: str):
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    data, err = await get_worker("/perfil", {"uin": uid})
    if data is None: return await enviar_erro(ctx, err)
    g = int(data.get("gender", 0)) if data.get("gender") else 0
    gen = {1: "Masculino", 2: "Feminino"}.get(g, "Outro")
    e = discord.Embed(title=f"👤 {ok(data.get('nick'))}", description=ok(data.get("mood")), color=discord.Color.blue())
    if data.get("head_id"): e.set_thumbnail(url=f"http://ak-hwavatar.miniworldgame.com/avatar/{data['head_id']}.png")
    fields = [("UID", data.get('uin')), ("Gênero", gen), ("País", data.get('country')), ("Idioma", data.get('lang')), ("VIP", data.get('vip_level')), ("HeadID", data.get('head_id')), ("HeadFrame", data.get('head_frame_id')), ("MoodIcon", data.get('mood_icon')), ("MoodText", data.get('mood_text')), ("Online", "🟢" if data.get("online") else "🔴"), ("DeviceID", data.get('DeviceID')), ("CreateTime", data.get('_t_')), ("Popularity", data.get('popularity')), ("Permission", data.get('permission', {}).get('display', '?')), ("Model", data.get('model')), ("SkinID", data.get('skin_id'))]
    for k, v in fields: e.add_field(name=k, value=str(ok(v)), inline=True)
    await ctx.send(embed=e)

# ============================================================
# SALAS (GRUPO !rooms) — PÚBLICO
# ============================================================
@bot.group(name="rooms", invoke_without_command=True, help="Comandos de salas: all, map, maps, owners")
async def rooms_group(ctx):
    await ctx.send(embed=discord.Embed(title="🏠 Salas", color=discord.Color.blue(), description=(
        "`!rooms all` — Lista todas as salas abertas\n"
        "`!rooms map <map_type>` — Salas de um mapa específico\n"
        "`!rooms maps` — Lista mapas únicos com contagem\n"
        "`!rooms owners` — Lista donos das salas abertas"
    )))

@rooms_group.command(name="all", help="Todas as salas abertas")
async def rooms_all(ctx):
    data, err = await get_worker("/todas")
    if data is None: return await enviar_erro(ctx, err)
    lst = data.get("list") or []
    e = discord.Embed(title=f"🏠 Salas abertas ({len(lst)})", color=discord.Color.green())
    if not lst: e.description = "Nenhuma sala aberta."
    for s in lst[:12]:
        if isinstance(s, dict):
            e.add_field(name=str(ok(s.get("room_name")) or "Sem nome"), value=f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\nPlayers: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**\nMapa: `{ok(s.get('map_type'))}`", inline=False)
    await ctx.send(embed=e)

@rooms_group.command(name="map", help="Salas de um mapa específico")
async def rooms_map(ctx, map_type: str):
    data, err = await get_worker("/mapa", {"map_type": map_type})
    if data is None: return await enviar_erro(ctx, err)
    lst = data.get("roomlist") or []
    e = discord.Embed(title=f"🗺️ Mapa {map_type} ({len(lst)})", color=discord.Color.green())
    for s in lst[:12]:
        if isinstance(s, dict):
            e.add_field(name=str(ok(s.get("room_name")) or "Sem nome"), value=f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\nPlayers: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**", inline=False)
    await ctx.send(embed=e)

@rooms_group.command(name="maps", help="Lista mapas únicos com contagem")
async def rooms_maps(ctx):
    data, err = await get_worker("/todas")
    if data is None: return await enviar_erro(ctx, err)
    mapas = {}
    for s in (data.get("list") or []):
        if not isinstance(s, dict): continue
        mt = str(s.get("map_type") or "").strip()
        if not mt: continue
        nome = s.get("map_name") or s.get("room_name") or "Sem nome"
        if mt not in mapas: mapas[mt] = {"nome": nome, "salas": 1, "players": int(s.get("cur_count") or 0)}
        else: mapas[mt]["salas"] += 1; mapas[mt]["players"] += int(s.get("cur_count") or 0)
    ordenados = sorted(mapas.items(), key=lambda x: x[1]["salas"], reverse=True)
    e = discord.Embed(title=f"🗺️ Mapas Ativos ({len(ordenados)})", description="Use `!rooms map <map_type>`", color=discord.Color.green())
    for mt, info in ordenados[:25]: e.add_field(name=info["nome"][:40], value=f"`{mt}`\nSalas: **{info['salas']}**", inline=True)
    await ctx.send(embed=e)

@rooms_group.command(name="owners", help="Lista donos das salas")
async def rooms_owners(ctx):
    data, err = await get_worker("/todas")
    if data is None: return await enviar_erro(ctx, err)
    donos = {}
    for s in (data.get("list") or []):
        if isinstance(s, dict) and s.get("uin"): donos[str(s["uin"])] = {"nick": s.get("uname") or "?", "sala": s.get("room_name") or "?"}
    e = discord.Embed(title=f"👑 Donos ({len(donos)})", color=discord.Color.gold())
    for uin, info in list(donos.items())[:20]: e.add_field(name=info["nick"], value=f"`{uin}`\n{info['sala']}", inline=True)
    await ctx.send(embed=e)

@bot.command(name="salas", aliases=["roomslist"], help="Alias: !rooms all ou !salas <mapa>")
async def salas_cmd(ctx, mapa: str = None):
    if mapa: await rooms_map(ctx, mapa)
    else: await rooms_all(ctx)

# ============================================================
# AÇÕES PÚBLICAS: KICK / TELA / ROTA LIVRE
# ============================================================
@bot.command(name="kick", help="Kick único (combo: capture → update → kick)")
async def kick(ctx, uid: str):
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid): return
    await ctx.send(f"👢 Kick → **{await pegar_nome(uid)}**...")
    data, err = await kick_combo(uid)
    await ctx.send(embed=discord.Embed(title=f"👢 Kick → {await pegar_nome(uid)}", color=discord.Color.red()).add_field(name="Status", value="✅ OK" if data and data.get("mudou") else f"⚠️ {err or 'Falha'}", inline=True))

@bot.command(name="tela", help="Tela preta (capture + update)")
async def tela(ctx, uid: str):
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid): return
    await ctx.send(f"⬛ Tela → **{await pegar_nome(uid)}**...")
    await get_worker("/rpc/rota", {"rota": "data.capture", "alvo": uid, "corpo": 0})
    await get_worker("/rpc/rota", {"rota": "data.update", "alvo": uid, "corpo": 0})
    await ctx.send(embed=discord.Embed(title=f"⬛ Tela → {await pegar_nome(uid)}", color=discord.Color.dark_grey()).add_field(name="Status", value="Enviado", inline=True))

@bot.command(name="route", help="🚀 Rota Livre (buddysvr routemore). Uso: !route <rota> <uid> [body_json]")
async def route_cmd(ctx, rota: str, uid: str, *, body: str = "0"):
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid): return
    try: body_parsed = json.loads(body)
    except: body_parsed = body
    await ctx.send(f"🚀 Enviando `{rota}` → **{await pegar_nome(uid)}**...")
    res, err = await send_routemore(rota, uid, body_parsed)
    if err: return await enviar_erro(ctx, f"Falha: {err}")
    await ctx.send(embed=discord.Embed(title=f"🚀 {rota} → {await pegar_nome(uid)}", color=discord.Color.green()).add_field(name="Resposta", value=str(res)[:1000], inline=False))

# ============================================================
# LOOP INTELIGENTE PÚBLICO: !kickOP / !charge
# ============================================================
@bot.command(name="kickOP", aliases=["kop"], help="🎯 LOOP INTELIGENTE 1s: Chuta (cap+upd+kick) SÓ se na sala. Para se sai. Retoma se entrar. !kickOP <uid> <tempo>")
async def kickOP(ctx, uid: str, duracao: str):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
    except ValueError as e: return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid): return
    if uid in HOLDS: return await enviar_erro(ctx, "Já existe loop nesse UID.")
    if len(HOLDS) >= 5: return await enviar_erro(ctx, "Limite global: 5 loops.")

    nome = await pegar_nome(uid)
    await ctx.send(
        f"🎯 **KickOP INICIADO** → **{nome}** (`{uid}`)\n"
        f"⏱️ Duração: **{fmt_duracao(seg)}** | Intervalo: **1s fixo**\n"
        f"🎯 **Lógica**: Combo (cap+upd+kick) **só se `ingame`**.\n"
        f"🚪 Se sair: **Para de chutar**, monitora.\n"
        f"🔁 Se entrar: **Volta a chutar** automaticamente.\n"
        f"⏰ Fim em **{fmt_duracao(seg)}**.\n"
        f"🛑 Cancelar: `!stop {uid}`"
    )
    HOLDS[uid] = asyncio.create_task(smart_kick_loop(ctx, uid, seg))

@bot.command(name="charge", aliases=["ck"], help="Alias do !kickOP (Loop inteligente 1s)")
async def charge(ctx, uid: str, duracao: str):
    await kickOP(ctx, uid, duracao)

@bot.command(name="stop", help="Para loop: !stop <uid> ou !stop all")
async def stop(ctx, alvo: str):
    if alvo.lower() == "all":
        n = 0
        for uid, task in list(HOLDS.items()): task.cancel(); HOLDS.pop(uid, None); n += 1
        return await ctx.send(f"🛑 **{n} loops cancelados.**")
    try: uid = normalizar_uid(alvo)
    except ValueError as e: return await enviar_erro(ctx, e)
    task = HOLDS.get(uid)
    if not task: return await enviar_erro(ctx, f"Nenhum loop em `{uid}`.")
    task.cancel(); HOLDS.pop(uid, None)
    await ctx.send(f"🛑 Loop parado → **{await pegar_nome(uid)}**")

@bot.command(name="holdstop", hidden=True)
async def holdstop(ctx, uid: str): await stop(ctx, uid)

# ============================================================
# ADMIN / STAFF / WHITELIST (PERMISSÕES ESPECÍFICAS)
# ============================================================
@bot.command(name="addstaff", help="Adiciona staff (Só Dono)")
async def addstaff(ctx, membro: discord.Member):
    if not is_admin(ctx): return await enviar_erro(ctx, "Só o dono.")
    if membro.id in STAFF_IDS: return await ctx.send("Já é staff.")
    STAFF_IDS.add(membro.id); await salvar_staff()
    await ctx.send(embed=discord.Embed(title="👥 Staff +", description=f"{membro.mention} adicionado.", color=discord.Color.green()))

@bot.command(name="removestaff", help="Remove staff (Só Dono)")
async def removestaff(ctx, membro: discord.Member):
    if not is_admin(ctx): return await enviar_erro(ctx, "Só o dono.")
    STAFF_IDS.discard(membro.id); await salvar_staff()
    await ctx.send(f"👥 **{membro.display_name}** removido.")

@bot.command(name="stafflist", help="Lista staff (Só Dono)")
async def stafflist(ctx):
    if not is_admin(ctx): return await enviar_erro(ctx, "Só o dono.")
    e = discord.Embed(title="👥 Staff", color=discord.Color.blue())
    for sid in STAFF_IDS: e.add_field(name=ctx.guild.get_member(sid) or f"ID {sid}", value=f"`{sid}`", inline=True)
    await ctx.send(embed=e)

@bot.command(name="whis", help="Protege UID (Staff)")
async def whis(ctx, uid: str):
    if not is_staff(ctx): return await enviar_erro(ctx, "Perm: Staff.")
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    if uid in PROTECTED_UIDS: return await ctx.send("Já protegido.")
    PROTECTED_UIDS.add(uid); await salvar_protegidos()
    await ctx.send(embed=discord.Embed(title="🛡️ Protegido", description=f"**{await pegar_nome(uid)}** (`{uid}`)", color=discord.Color.green()))

@bot.command(name="unwhis", help="Remove proteção (Staff)")
async def unwhis(ctx, uid: str):
    if not is_staff(ctx): return await enviar_erro(ctx, "Perm: Staff.")
    try: uid = normalizar_uid(uid)
    except ValueError as e: return await enviar_erro(ctx, e)
    if uid not in PROTECTED_UIDS: return await ctx.send("Não protegido.")
    PROTECTED_UIDS.discard(uid); await salvar_protegidos()
    await ctx.send(embed=discord.Embed(title="🛡️ Removido", description=f"**{await pegar_nome(uid)}** (`{uid}`)", color=discord.Color.orange()))

@bot.command(name="whislist", help="Lista protegidos (Staff)")
async def whislist(ctx):
    if not is_staff(ctx): return await enviar_erro(ctx, "Perm: Staff.")
    if not PROTECTED_UIDS: return await ctx.send("Vazia.")
    e = discord.Embed(title=f"🛡️ Whitelist ({len(PROTECTED_UIDS)})", color=discord.Color.blue())
    for uid in list(PROTECTED_UIDS)[:25]: e.add_field(name=await pegar_nome(uid), value=f"`{uid}`", inline=True)
    await ctx.send(embed=e)

# ============================================================
# HELP
# ============================================================
@bot.command(name="help")
async def help_cmd(ctx):
    e = discord.Embed(title="📋 Mini World Bot — Comandos", color=discord.Color.gold(), description="Prefixo: `!` | **Admin**: Gerencia Staff. **Staff**: Gerencia Whitelist. **Público**: Tudo o resto.")
    
    e.add_field(name="👑 **Admin (Dono)**", value="`!addstaff @` `!removestaff @` `!stafflist`", inline=False)
    e.add_field(name="🛡️ **Staff**", value="`!whis <uid>` `!unwhis <uid>` `!whislist`", inline=False)
    
    e.add_field(name="🌍 **Público (Todos)**", value=(
        "**Loops & Ações:**\n"
        "`!kickOP <uid> <tempo>` — Loop 1s inteligente (cap+upd+kick se na sala)\n"
        "`!charge <uid> <tempo>` — Alias do kickOP\n"
        "`!kick <uid>` — Kick único\n"
        "`!tela <uid>` — Tela preta\n"
        "`!route <rota> <uid> [json]` — Rota livre (ex: `gm.kick`, `data.capture`)\n"
        "`!stop <uid|all>` — Para loop\n"
        "\n"
        "**Consultas & Salas:**\n"
        "`!info <uid> [bruto]` `!perfil <uid>` `!status <uid>` `!nick <uid>`\n"
        "`!salas [mapa]` `!rooms all|map|maps|owners` `!whislist` (Staff only)"
    ), inline=False)
    
    e.add_field(name="🛠️ Rotas p/ !route", value="`gm.kick` `punisher.kick` `punisher.mute` `data.capture` `data.update` `mapbag.update` `recharge.pc` `teamservice.notifyMember` `mail.update` `report.log` `device_limit_kick` `sys.resetnick.update` `countryauthpi.update`", inline=False)
    e.set_footer(text="Intervalo fixo 1s | Combo: capture → update → kick | Whitelist bloqueia | Limite 5 loops simultâneos")
    await ctx.send(embed=e)

# ============================================================
# ENTRY POINT
# ============================================================
if __name__ == "__main__":
    if not settings.DISCORD_TOKEN:
        print("❌ DEFINE DISCORD_TOKEN NO .env")
    else:
        bot.run(settings.DISCORD_TOKEN)