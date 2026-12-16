import discord
from discord.ext import commands
import requests
import os
import json
import re
import time
import asyncio

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
WORKER_URL = os.getenv("WORKER_URL", "https://mini-worldmap.apiminiworld.workers.dev")

ADMIN_IDS = {
    1269500476995407945,
}

PROTECTED_FILE = "protegidos.json"
STAFF_FILE = "staff.json"

PROTECTED_UIDS = set()
STAFF_IDS = set()
HOLDS = {}

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# ===================== UTILIDADES =====================
def normalizar_uid(uid: str) -> str:
    uid = str(uid).strip()
    if not re.fullmatch(r"\d{6,12}", uid):
        raise ValueError(f"UID inválido: `{uid}` (só dígitos, 6–12)")
    if len(uid) == 9 and not uid.startswith("1"):
        return "1" + uid
    return uid

def parse_duracao(s: str) -> int:
    if not s:
        return 0
    s = str(s).strip().lower()
    m = re.fullmatch(r"(\d+)\s*([smhd]?)", s)
    if not m:
        raise ValueError(f"Duração inválida: `{s}` (ex: 30s, 20m, 1h, 2d)")
    n = int(m.group(1))
    return n * {"s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2) or "s"]

def fmt_duracao(seg: int) -> str:
    if seg <= 0:
        return "0s"
    partes = []
    for nome, f in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seg >= f:
            q, seg = divmod(seg, f)
            partes.append(f"{q}{nome}")
    return " ".join(partes) or "0s"

def normalizar_intervalo(valor) -> float:
    try:
        v = float(valor)
    except Exception:
        v = 1.0
    if v >= 50:  # veio em ms
        v = v / 1000.0
    return max(1.0, v)  # mínimo 1 segundo

def ok(v):
    if v is None:
        return "sucesso"
    if isinstance(v, (dict, list)):
        return "sucesso"
    return v

def sanitizar(obj):
    if obj is None:
        return "sucesso"
    if isinstance(obj, list):
        return [sanitizar(x) for x in obj]
    if isinstance(obj, dict):
        proibidas = {"enviado", "resposta", "raw", "bruto", "extend_data", "auth", "token", "mmsum", "cthash"}
        return {k: sanitizar(v) for k, v in obj.items() if k not in proibidas}
    return obj

def get_worker(path: str, params: dict = None, timeout: int = 35):
    try:
        r = requests.get(f"{WORKER_URL}{path}", params=params or {}, timeout=timeout)
        if r.status_code == 429:
            return None, "Muitas requisições (HTTP 429). Aguarde 30–60s e tente de novo."
        try:
            data = r.json()
        except ValueError:
            return None, f"HTTP {r.status_code} — resposta inválida"
        if isinstance(data, dict) and data.get("erro"):
            return data, data["erro"]
        return data, None
    except requests.exceptions.Timeout:
        return None, f"Timeout após {timeout}s"
    except Exception as e:
        return None, f"Falha de rede: {type(e).__name__}"

def bloco_seguro(texto: str, lang: str = "json", max_blocos: int = 4):
    if not texto:
        return []
    blocos = [texto[i:i + 1900] for i in range(0, len(texto), 1900)]
    out = [f"```{lang}\n{b}\n```" for b in blocos[:max_blocos]]
    if len(blocos) > max_blocos:
        out.append(f"⚠️ Resposta longa. Mostrando {max_blocos} blocos.")
    return out

async def enviar_erro(ctx, msg):
    e = discord.Embed(title="❌ Erro", description=str(msg)[:2000], color=discord.Color.red())
    await ctx.send(embed=e)

def sala_ou_none(x):
    if isinstance(x, dict) and x.get("roomname"):
        return x
    return None

def url_avatar(head_id):
    if not head_id or head_id == "sucesso":
        return None
    return f"http://ak-hwavatar.miniworldgame.com/avatar/{head_id}.png"

def esta_em_sala(uid: str):
    data, erro = get_worker("/rpc/estado", {"uin": uid})
    if data is None:
        return False, None, erro
    sala = sala_ou_none(data.get("sala"))
    return bool(data.get("emJogo") and sala), sala, None

def pegar_nome(uid: str) -> str:
    data, _ = get_worker("/perfil", {"uin": uid}, timeout=12)
    if data and data.get("nick") and data.get("nick") != "Desconhecido":
        return str(data["nick"])
    data2, _ = get_worker("/rpc/estado", {"uin": uid}, timeout=12)
    if data2 and data2.get("nick"):
        return str(data2["nick"])
    return uid

def aplicar_kick_completo(uid: str):
    """Em todo kick: data.capture → data.update → gm.kick"""
    get_worker("/rpc/rota", {"rota": "data.capture", "alvo": uid, "corpo": 0}, timeout=20)
    get_worker("/rpc/rota", {"rota": "data.update", "alvo": uid, "corpo": 0}, timeout=20)
    data, erro = get_worker("/rpc/rota", {"rota": "gm.kick", "alvo": uid, "corpo": 0}, timeout=30)
    return data, erro

def aplicar_tela(uid: str):
    get_worker("/rpc/rota", {"rota": "data.capture", "alvo": uid, "corpo": 0}, timeout=20)
    get_worker("/rpc/rota", {"rota": "data.update", "alvo": uid, "corpo": 0}, timeout=20)

# ===================== PERMISSÕES =====================
def carregar_protegidos():
    global PROTECTED_UIDS
    if os.path.exists(PROTECTED_FILE):
        try:
            with open(PROTECTED_FILE, "r", encoding="utf-8") as f:
                PROTECTED_UIDS = set(str(x) for x in json.load(f))
        except Exception:
            PROTECTED_UIDS = set()
    else:
        PROTECTED_UIDS = set()

def salvar_protegidos():
    with open(PROTECTED_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(PROTECTED_UIDS)), f, indent=2)

def carregar_staff():
    global STAFF_IDS
    if os.path.exists(STAFF_FILE):
        try:
            with open(STAFF_FILE, "r", encoding="utf-8") as f:
                STAFF_IDS = set(int(x) for x in json.load(f))
        except Exception:
            STAFF_IDS = set()
    else:
        STAFF_IDS = set()

def salvar_staff():
    with open(STAFF_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(STAFF_IDS)), f, indent=2)

def is_admin(ctx) -> bool:
    return ctx.author.id in ADMIN_IDS

def is_staff(ctx) -> bool:
    return ctx.author.id in ADMIN_IDS or ctx.author.id in STAFF_IDS

def is_protegido(uid: str) -> bool:
    return str(uid) in PROTECTED_UIDS

async def verificar_protegido(ctx, uid: str) -> bool:
    if is_protegido(uid):
        nome = pegar_nome(uid)
        embed = discord.Embed(
            title="🛡️ Jogador Protegido",
            description=f"**{nome}** (`{uid}`) está na whitelist.\nNão é possível usar comandos nele.",
            color=discord.Color.blue()
        )
        await ctx.send(embed=embed)
        return True
    return False

@bot.event
async def on_ready():
    carregar_protegidos()
    carregar_staff()
    print(f"✅ Bot online como {bot.user}")
    print(f"🛡️ {len(PROTECTED_UIDS)} protegidos | 👥 {len(STAFF_IDS)} staff")

# ===================== STAFF =====================
@bot.command(name="addstaff", help="Libera alguém para usar a whitelist (só dono)")
async def addstaff(ctx, membro: discord.Member):
    if not is_admin(ctx):
        return await enviar_erro(ctx, "Apenas o dono pode gerenciar staff.")
    if membro.id in ADMIN_IDS:
        return await ctx.send("Essa pessoa já é dona do bot.")
    if membro.id in STAFF_IDS:
        return await ctx.send(f"**{membro.display_name}** já é staff.")
    STAFF_IDS.add(membro.id)
    salvar_staff()
    embed = discord.Embed(title="👥 Staff adicionado", color=discord.Color.green())
    embed.add_field(name="Usuário", value=membro.mention, inline=True)
    embed.add_field(name="Pode usar", value="`!whis` `!unwhis` `!whislist`", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="removestaff", help="Remove staff (só dono)")
async def removestaff(ctx, membro: discord.Member):
    if not is_admin(ctx):
        return await enviar_erro(ctx, "Apenas o dono pode gerenciar staff.")
    if membro.id not in STAFF_IDS:
        return await ctx.send(f"**{membro.display_name}** não é staff.")
    STAFF_IDS.discard(membro.id)
    salvar_staff()
    await ctx.send(f"👥 **{membro.display_name}** removido da staff.")

@bot.command(name="stafflist", help="Lista staff (só dono)")
async def stafflist(ctx):
    if not is_admin(ctx):
        return await enviar_erro(ctx, "Apenas o dono pode ver a lista de staff.")
    embed = discord.Embed(title="👥 Staff da Whitelist", color=discord.Color.blue())
    if not STAFF_IDS:
        embed.description = "Nenhum staff no momento."
    else:
        for sid in list(STAFF_IDS)[:20]:
            membro = ctx.guild.get_member(sid) if ctx.guild else None
            nome = membro.display_name if membro else f"ID {sid}"
            embed.add_field(name=nome, value=f"`{sid}`", inline=True)
    await ctx.send(embed=embed)

# ===================== WHITELIST =====================
@bot.command(name="whis", help="Protege um UID (Staff)")
async def whis(ctx, uid: str):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Sem permissão para whitelist.")
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if uid in PROTECTED_UIDS:
        return await ctx.send(f"⚠️ `{uid}` já está protegido.")
    PROTECTED_UIDS.add(uid)
    salvar_protegidos()
    nome = pegar_nome(uid)
    embed = discord.Embed(title="🛡️ UID Protegido", color=discord.Color.green())
    embed.add_field(name="Jogador", value=f"**{nome}**", inline=True)
    embed.add_field(name="UID", value=uid, inline=True)
    embed.add_field(name="Por", value=ctx.author.mention, inline=True)
    await ctx.send(embed=embed)

@bot.command(name="unwhis", help="Remove proteção (Staff)")
async def unwhis(ctx, uid: str):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Sem permissão para whitelist.")
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if uid not in PROTECTED_UIDS:
        return await ctx.send(f"⚠️ `{uid}` não está na whitelist.")
    PROTECTED_UIDS.discard(uid)
    salvar_protegidos()
    nome = pegar_nome(uid)
    embed = discord.Embed(title="🛡️ Proteção removida", color=discord.Color.orange())
    embed.add_field(name="Jogador", value=f"**{nome}**", inline=True)
    embed.add_field(name="UID", value=uid, inline=True)
    await ctx.send(embed=embed)

@bot.command(name="whislist", help="Lista protegidos (Staff)")
async def whislist(ctx):
    if not is_staff(ctx):
        return await enviar_erro(ctx, "Sem permissão para ver a whitelist.")
    if not PROTECTED_UIDS:
        return await ctx.send("Whitelist vazia.")
    embed = discord.Embed(title=f"🛡️ Whitelist ({len(PROTECTED_UIDS)})", color=discord.Color.blue())
    for uid in list(PROTECTED_UIDS)[:25]:
        embed.add_field(name=pegar_nome(uid), value=f"`{uid}`", inline=True)
    await ctx.send(embed=embed)

# ===================== SALAS =====================
@bot.group(name="rooms", invoke_without_command=True, help="Comandos de salas")
async def rooms(ctx):
    embed = discord.Embed(title="🏠 Salas", color=discord.Color.blue())
    embed.add_field(name="!rooms all", value="Lista todas as salas abertas", inline=False)
    embed.add_field(name="!rooms map <map_type>", value="Salas de um mapa", inline=False)
    embed.add_field(name="!rooms maps", value="Lista map_type + nomes", inline=False)
    embed.add_field(name="!rooms owners", value="Lista donos das salas", inline=False)
    await ctx.send(embed=embed)

@rooms.command(name="all")
async def rooms_all(ctx):
    await ctx.send("🔍 Buscando salas...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("list") or []
    embed = discord.Embed(title=f"🏠 Salas abertas ({len(lista)})", color=discord.Color.green())
    if not lista:
        embed.description = "Nenhuma sala aberta."
    else:
        for s in lista[:12]:
            if not isinstance(s, dict):
                continue
            embed.add_field(
                name=str(ok(s.get("room_name")) or "Sem nome"),
                value=(
                    f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\n"
                    f"Jogadores: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**\n"
                    f"Mapa: `{ok(s.get('map_type'))}`"
                ),
                inline=False
            )
    await ctx.send(embed=embed)

@rooms.command(name="map")
async def rooms_map(ctx, map_type: str):
    await ctx.send(f"🔍 Mapa `{map_type}`...")
    data, erro = get_worker("/mapa", {"map_type": map_type})
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("roomlist") or []
    embed = discord.Embed(title=f"🗺️ Mapa {map_type} ({len(lista)})", color=discord.Color.green())
    for s in lista[:12]:
        if not isinstance(s, dict):
            continue
        embed.add_field(
            name=str(ok(s.get("room_name")) or "Sem nome"),
            value=f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\nJogadores: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**",
            inline=False
        )
    await ctx.send(embed=embed)

@rooms.command(name="maps")
async def rooms_maps(ctx):
    await ctx.send("🔍 Buscando mapas...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)
    mapas = {}
    for s in (data.get("list") or []):
        if not isinstance(s, dict):
            continue
        mt = str(s.get("map_type") or "").strip()
        if not mt:
            continue
        nome = s.get("map_name") or s.get("room_name") or "Sem nome"
        if mt not in mapas:
            mapas[mt] = {"nome": nome, "salas": 1, "jogadores": int(s.get("cur_count") or 0)}
        else:
            mapas[mt]["salas"] += 1
            mapas[mt]["jogadores"] += int(s.get("cur_count") or 0)
    ordenados = sorted(mapas.items(), key=lambda x: x[1]["salas"], reverse=True)
    embed = discord.Embed(title=f"🗺️ Mapas ({len(ordenados)})", description="`!rooms map <map_type>`", color=discord.Color.green())
    for mt, info in ordenados[:25]:
        embed.add_field(name=info["nome"][:40], value=f"`{mt}`\nSalas: **{info['salas']}**", inline=True)
    await ctx.send(embed=embed)

@rooms.command(name="owners")
async def rooms_owners(ctx):
    await ctx.send("🔍 Buscando donos...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)
    donos = {}
    for s in (data.get("list") or []):
        if isinstance(s, dict) and s.get("uin"):
            donos[str(s["uin"])] = {"nick": s.get("uname") or "?", "sala": s.get("room_name") or "?"}
    embed = discord.Embed(title=f"👑 Donos ({len(donos)})", color=discord.Color.gold())
    for uin, info in list(donos.items())[:20]:
        embed.add_field(name=info["nick"], value=f"`{uin}`\n{info['sala']}", inline=True)
    await ctx.send(embed=embed)

# ===================== PERFIL / STATUS / GRUPOS =====================
@bot.command(name="profile", help="Perfil completo")
async def profile(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    nome = pegar_nome(uid)
    await ctx.send(f"🔍 Perfil de **{nome}**...")
    data, erro = get_worker("/perfil", {"uin": uid})
    if data is None:
        return await enviar_erro(ctx, erro)
    g = data.get("gender")
    try:
        g = int(g) if g is not None else 0
    except Exception:
        g = 0
    genero = {1: "Masculino", 2: "Feminino"}.get(g, "Outro")
    embed = discord.Embed(title=f"👤 {ok(data.get('nick'))}", description=str(ok(data.get("mood")) or "Sem status"), color=discord.Color.blue())
    url_img = url_avatar(data.get("head_id"))
    if url_img:
        embed.set_thumbnail(url=url_img)
    embed.add_field(name="UID", value=f"`{ok(data.get('uin'))}`", inline=True)
    embed.add_field(name="Gênero", value=genero, inline=True)
    embed.add_field(name="País", value=str(ok(data.get("country"))), inline=True)
    embed.add_field(name="VIP", value=str(ok(data.get("vip_level"))), inline=True)
    embed.add_field(name="Online", value="🟢 sim" if data.get("online") else "🔴 não", inline=True)
    embed.add_field(name="Em jogo", value="🎮 sim" if data.get("emJogo") else "—", inline=True)
    await ctx.send(embed=embed)

@bot.command(name="status", help="Se está em sala")
async def status(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    nome = pegar_nome(uid)
    data, erro = get_worker("/rpc/estado", {"uin": uid})
    if data is None:
        return await enviar_erro(ctx, erro)
    sala = sala_ou_none(data.get("sala"))
    if data.get("emJogo") and sala:
        embed = discord.Embed(title=f"🟢 {nome} em jogo", color=discord.Color.green())
        embed.add_field(name="Sala", value=str(ok(sala.get("roomname"))), inline=True)
        embed.add_field(name="Host?", value="Sim" if sala.get("isHost") else "Não", inline=True)
        await ctx.send(embed=embed)
    else:
        await ctx.send(f"🔴 **{nome}** fora de sala.")

@bot.command(name="groups", help="Grupos da conta")
async def groups(ctx):
    data, erro = get_worker("/grupos")
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("data") or []
    embed = discord.Embed(title=f"👥 Grupos ({len(lista)})", color=discord.Color.purple())
    for g in lista[:8]:
        if isinstance(g, dict):
            embed.add_field(name=str(ok(g.get("group_name") or "Sem nome")), value=f"ID: `{ok(g.get('group_id'))}`", inline=False)
    await ctx.send(embed=embed)

# ===================== INFO / STATUSINFO / NICK / BATCH =====================
def extrair_statusinfo(data):
    si = (data or {}).get("statusinfo")
    if isinstance(si, list) and len(si) >= 2:
        return si[1], (si[2] if len(si) > 2 else None)
    if isinstance(si, str):
        return si, None
    return None, None

def parse_room_status(texto):
    if not texto:
        return {}
    out = {}
    for chave, valor in re.findall(r'\["([A-Za-z_]+)"\]=("[^"]*"|[^,}\]]*)', texto):
        v = valor.strip().strip('"')
        if v in ("true", "false"):
            out[chave] = (v == "true")
        else:
            try:
                out[chave] = int(v)
            except ValueError:
                out[chave] = v
    return out

@bot.command(name="info", help="Tudo do friend_info")
async def info(ctx, uid: str, bruto: str = None):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    await ctx.send(f"🔎 friend_info de `{uid}`...")
    data, erro = get_worker("/friend_info", {"uin": uid}, timeout=30)
    if data is None:
        return await enviar_erro(ctx, erro)
    if not data.get("encontrado"):
        return await enviar_erro(ctx, data.get("erro") or "jogador não encontrado")

    bi = data.get("baseinfo") or {}
    pr = data.get("perfil") or {}
    role = data.get("nick")
    rel = data.get("relacoes") or {}
    sala = data.get("sala") or {}

    embed = discord.Embed(
        title=f"🔎 {ok(role)}",
        description=str(pr.get("moodText") or "Sem status"),
        color=discord.Color.green() if data.get("online") else discord.Color.dark_grey()
    )
    if pr.get("avatar"):
        embed.set_thumbnail(url=pr["avatar"])
    embed.add_field(name="UID", value=f"`{uid}`", inline=True)
    embed.add_field(name="Online", value="🟢 sim" if data.get("online") else "🔴 não", inline=True)
    embed.add_field(name="Em jogo", value="🎮 sim" if data.get("emJogo") else "—", inline=True)
    embed.add_field(
        name="📋 baseinfo",
        value=(
            f"ApiID: `{ok(bi.get('apiiD'))}`\n"
            f"CltVersion: `{ok(bi.get('cltVersion'))}`\n"
            f"Model: `{ok(bi.get('model'))}`\n"
            f"SkinID: `{ok(bi.get('skinId'))}`\n"
            f"Último login: `{ok(bi.get('lastLogin'))}`"
        ),
        inline=True
    )
    genero = {1: "Masculino", 2: "Feminino"}.get(pr.get("genero"), "Outro")
    embed.add_field(
        name="👤 perfil",
        value=(
            f"País: `{ok(pr.get('pais'))}`\n"
            f"Gênero: `{genero}`\n"
            f"Idioma: `{ok(pr.get('idioma'))}`\n"
            f"Downloads: `{ok(pr.get('downloads'))}`"
        ),
        inline=True
    )
    if rel:
        linhas = "\n".join(f"`{k}`: {v}" for k, v in list(rel.items())[:8])
        embed.add_field(name="🤝 relações", value=linhas[:1000], inline=False)
    if sala:
        embed.add_field(
            name="🏠 sala",
            value=(
                f"Nome: **{ok(sala.get('roomname'))}**\n"
                f"Jogadores: `{ok(sala.get('curPlayerNum'))}/{ok(sala.get('maxPlayerNum'))}`\n"
                f"Host: `{'sim' if sala.get('isHost') else 'não'}`"
            ),
            inline=False
        )
    await ctx.send(embed=embed)
    if bruto and bruto.lower() in ("bruto", "raw", "tudo"):
        texto = json.dumps(sanitizar(data.get("raw")), indent=2, ensure_ascii=False)
        for b in bloco_seguro(texto, "json", 4):
            await ctx.send(b)

@bot.command(name="statusinfo", help="statusinfo cru e detalhado")
async def statusinfo(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    nome = pegar_nome(uid)
    data, erro = get_worker("/friend_info", {"uin": uid}, timeout=30)
    if data is None:
        return await enviar_erro(ctx, erro)
    if not data.get("encontrado"):
        return await enviar_erro(ctx, data.get("erro") or "não encontrado")
    texto, _ = extrair_statusinfo(data)
    sala = parse_room_status(texto)
    embed = discord.Embed(title=f"📡 Statusinfo — {nome}", color=discord.Color.green() if sala else discord.Color.dark_grey())
    embed.add_field(name="UID", value=f"`{uid}`", inline=True)
    embed.add_field(name="Online", value="🟢" if data.get("online") else "🔴", inline=True)
    embed.add_field(name="Em jogo", value="🎮" if data.get("emJogo") else "—", inline=True)
    if sala:
        embed.add_field(name="Sala", value=str(sala.get("roomname", "—")), inline=True)
        embed.add_field(name="Jogadores", value=f"{sala.get('curPlayerNum', '?')}/{sala.get('maxPlayerNum', '?')}", inline=True)
        embed.add_field(name="Host?", value="Sim" if sala.get("isHost") else "Não", inline=True)
        embed.add_field(name="RoomID", value=f"`{str(sala.get('roomID', '—'))[:38]}`", inline=False)
    if texto:
        embed.add_field(name="statusinfo cru", value=f"```\n{str(texto)[:900]}\n```", inline=False)
    await ctx.send(embed=embed)

@bot.command(name="nick", help="Nick rápido")
async def nick_cmd(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    data, erro = get_worker("/nick", {"uin": uid}, timeout=20)
    if data is None:
        return await enviar_erro(ctx, erro)
    embed = discord.Embed(title="👤 Nick", description=f"**{ok(data.get('nick'))}**", color=discord.Color.blue())
    embed.add_field(name="UID", value=f"`{uid}`", inline=True)
    embed.add_field(name="Online", value="🟢" if data.get("online") else "🔴", inline=True)
    await ctx.send(embed=embed)

@bot.command(name="batch", help="Vários UIDs de uma vez")
async def batch(ctx, *, uids: str):
    lista = []
    for x in re.split(r"[,\s]+", uids):
        if not x:
            continue
        try:
            lista.append(normalizar_uid(x))
        except ValueError:
            continue
    if not lista:
        return await enviar_erro(ctx, "Nenhum UID válido.")
    if len(lista) > 25:
        return await enviar_erro(ctx, "Máximo 25 UIDs.")
    await ctx.send(f"🔍 Consultando {len(lista)} jogadores...")
    data, erro = get_worker("/batch", {"uins": ",".join(lista)}, timeout=40)
    if data is None:
        return await enviar_erro(ctx, erro)
    resp = data.get("resposta")
    info = resp[1] if isinstance(resp, list) and len(resp) > 1 and isinstance(resp[1], dict) else {}
    embed = discord.Embed(title=f"👥 Lote ({len(info)})", color=discord.Color.teal())
    for u, d in list(info.items())[:20]:
        if not isinstance(d, dict):
            continue
        nick = (d.get("profile") or {}).get("RoleInfo", {}).get("NickName") or "—"
        online = "🟢" if d.get("online") else "🔴"
        embed.add_field(name=f"{online} {nick}", value=f"`{u}`", inline=True)
    await ctx.send(embed=embed)

# ===================== FUNC / TESTAR =====================
ROTAS_CONHECIDAS = {
    "punisher.warning": "Aviso de punição",
    "punisher.mute": "Silencia o jogador",
    "punisher.kick": "Expulsão por punição",
    "punisher.ban": "Banimento",
    "report.log": "Registro de denúncia",
    "gm.kick": "Expulsa da sala",
    "device_limit_kick": "Desconecta o dispositivo",
    "sys.resetnick.update": "Reset de nick",
    "countryauthpi.update": "Atualiza país",
    "mail.update": "Recarrega correio",
    "mail.item.notify": "Item no correio",
    "recharge.pc": "Tela de recarga",
    "mapbag.update": "Mochila",
    "mapstore.update": "Loja de mapas",
    "data.capture": "Tela preta",
    "data.update": "Atualiza dados",
    "teamservice.notifyMember": "Notifica equipe",
}

@bot.command(name="func", help="Testa uma rota. !func data.capture <uid>")
async def func(ctx, rota: str = None, uid: str = None, *, corpo: str = None):
    if rota is None or rota.lower() == "listar":
        embed = discord.Embed(title="🧪 Funções", color=discord.Color.gold())
        for r, desc in ROTAS_CONHECIDAS.items():
            embed.add_field(name=f"`{r}`", value=desc, inline=False)
        return await ctx.send(embed=embed)
    if uid is None:
        return await enviar_erro(ctx, "Falta UID. Ex: `!func data.capture 1116617097`")
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    nome = pegar_nome(uid)
    payload = 0
    if corpo:
        try:
            payload = json.loads(corpo)
        except ValueError:
            payload = corpo
    await ctx.send(f"🧪 `{rota}` em **{nome}**...")
    data, erro = get_worker("/rpc/rota", {"rota": rota, "alvo": uid, "corpo": payload}, timeout=40)
    if data is None:
        return await enviar_erro(ctx, erro)
    embed = discord.Embed(title=f"🧪 {rota} → {nome}", color=discord.Color.green())
    embed.add_field(name="Status", value="sucesso", inline=True)
    await ctx.send(embed=embed)

@bot.command(name="testar", help="Testa todas as rotas conhecidas")
async def testar(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    nome = pegar_nome(uid)
    await ctx.send(f"🧪 Testando {len(ROTAS_CONHECIDAS)} funções em **{nome}**...")
    resultados = []
    for rota in ROTAS_CONHECIDAS:
        data, erro = get_worker("/rpc/rota", {"rota": rota, "alvo": uid, "corpo": 0}, timeout=30)
        resp = (data or {}).get("resposta")
        sem = resp in (None, [None, None], "sucesso")
        resultados.append((rota, sem, erro))
        await asyncio.sleep(1.0)  # 1/s
    embed = discord.Embed(title=f"🧪 Teste — {nome}", color=discord.Color.orange())
    linhas = [f"{'✅' if not s else '•'} `{r}`" for r, s, _ in resultados[:14]]
    embed.add_field(name="Resultado", value="\n".join(linhas), inline=False)
    await ctx.send(embed=embed)

# ===================== KICK / TELA (data.capture + data.update + gm.kick) =====================
@bot.command(name="kick", help="data.capture + data.update + gm.kick")
async def kick(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    nome = pegar_nome(uid)
    await ctx.send(f"👢 Kick completo em **{nome}**...")
    data, erro = aplicar_kick_completo(uid)
    embed = discord.Embed(title=f"👢 Kick → {nome}", color=discord.Color.red())
    embed.add_field(name="Rotas", value="`data.capture` → `data.update` → `gm.kick`", inline=False)
    embed.add_field(name="Status", value="sucesso" if data is not None else str(erro), inline=True)
    await ctx.send(embed=embed)

@bot.command(name="tela", help="data.capture + data.update")
async def tela(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    nome = pegar_nome(uid)
    await ctx.send(f"⬛ Tela em **{nome}**...")
    aplicar_tela(uid)
    embed = discord.Embed(title=f"⬛ Tela → {nome}", color=discord.Color.dark_grey())
    embed.add_field(name="Rotas", value="`data.capture` → `data.update`", inline=False)
    embed.add_field(name="Status", value="sucesso", inline=True)
    await ctx.send(embed=embed)

@bot.command(name="kicktela", help="Mesmo que kick completo")
async def kicktela(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    nome = pegar_nome(uid)
    await ctx.send(f"⬛👢 Kick completo em **{nome}**...")
    data, erro = aplicar_kick_completo(uid)
    embed = discord.Embed(title=f"⬛👢 Kick → {nome}", color=discord.Color.dark_red())
    embed.add_field(name="Status", value="sucesso" if data is not None else str(erro), inline=True)
    await ctx.send(embed=embed)

# ===================== LOOPS (mín 1s) =====================
async def _hold_task(ctx, uid, nome, duracao_s, intervalo_s, usar_tela_extra=False):
    inicio = time.monotonic()
    envios = 0
    cancelado = False
    intervalo_s = max(1.0, float(intervalo_s))
    try:
        while time.monotonic() - inicio < duracao_s:
            if is_protegido(uid):
                break
            aplicar_kick_completo(uid)
            envios += 1
            await asyncio.sleep(intervalo_s)
    except asyncio.CancelledError:
        cancelado = True
        raise
    finally:
        HOLDS.pop(uid, None)
        try:
            await ctx.send(f"{'🛑' if cancelado else '✅'} Hold → **{nome}** | Envios: {envios}")
        except Exception:
            pass

@bot.command(name="kickhold", help="Kick em loop (mín 1s)")
async def kickhold(ctx, uid: str, duracao: str, intervalo: float = 1):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
        intervalo = normalizar_intervalo(intervalo)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    if uid in HOLDS:
        return await enviar_erro(ctx, "Já existe hold nesse UID.")
    nome = pegar_nome(uid)
    await ctx.send(f"🔁 KickHold **{nome}** por {fmt_duracao(seg)} (a cada {intervalo:.1f}s)\n`!stop {uid}`")
    HOLDS[uid] = asyncio.create_task(_hold_task(ctx, uid, nome, seg, intervalo))

@bot.command(name="kicktelahold", help="Kick completo em loop (mín 1s)")
async def kicktelahold(ctx, uid: str, duracao: str, intervalo: float = 1):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
        intervalo = normalizar_intervalo(intervalo)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    if uid in HOLDS:
        return await enviar_erro(ctx, "Já existe hold nesse UID.")
    nome = pegar_nome(uid)
    await ctx.send(f"⬛👢 KickTelaHold **{nome}** por {fmt_duracao(seg)} (a cada {intervalo:.1f}s)\n`!stop {uid}`")
    HOLDS[uid] = asyncio.create_task(_hold_task(ctx, uid, nome, seg, intervalo, True))

@bot.command(name="charge", help="Kick completo em loop (mín 1s)")
async def charge(ctx, uid: str, duracao: str, intervalo: float = 1):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
        intervalo = normalizar_intervalo(intervalo)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    if uid in HOLDS:
        return await enviar_erro(ctx, "Já existe hold nesse UID.")
    nome = pegar_nome(uid)
    await ctx.send(f"⚡ Charge **{nome}** por {fmt_duracao(seg)} (a cada {intervalo:.1f}s)\n`!stop {uid}`")
    HOLDS[uid] = asyncio.create_task(_hold_task(ctx, uid, nome, seg, intervalo, True))

@bot.command(name="stop", help="Para hold. !stop <uid> ou !stop all")
async def stop(ctx, alvo: str):
    if alvo.lower() == "all":
        n = 0
        for uid, task in list(HOLDS.items()):
            task.cancel()
            HOLDS.pop(uid, None)
            n += 1
        return await ctx.send(f"🛑 {n} hold(s) cancelado(s).")
    try:
        uid = normalizar_uid(alvo)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    task = HOLDS.get(uid)
    if not task:
        return await enviar_erro(ctx, f"Nenhum hold em `{uid}`")
    task.cancel()
    HOLDS.pop(uid, None)
    await ctx.send(f"🛑 Hold parado → **{pegar_nome(uid)}**")

@bot.command(name="holdstop", help="Alias de !stop")
async def holdstop(ctx, uid: str):
    await stop(ctx, uid)

@bot.command(name="clearserves", help="Kick em donos (1 por segundo)")
async def clearserves(ctx):
    await ctx.send("🔍 Limpando donos (1 kick/s). Protegidos ignorados...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)
    uids = {str(s["uin"]) for s in (data.get("list") or []) if isinstance(s, dict) and s.get("uin")}
    if not uids:
        return await ctx.send("Nenhum dono.")
    ok_n = ign = falha = 0
    for uid in list(uids)[:50]:
        if is_protegido(uid):
            ign += 1
            continue
        d, _ = aplicar_kick_completo(uid)
        if d is None:
            falha += 1
        else:
            ok_n += 1
        await asyncio.sleep(1.0)
    embed = discord.Embed(title="🧹 ClearServes", color=discord.Color.red())
    embed.add_field(name="Sucesso", value=str(ok_n), inline=True)
    embed.add_field(name="Protegidos", value=str(ign), inline=True)
    embed.add_field(name="Falhas", value=str(falha), inline=True)
    await ctx.send(embed=embed)

# ===================== OUTROS =====================
@bot.command(name="route", help="Rota livre")
async def route(ctx, rota: str, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    if await verificar_protegido(ctx, uid):
        return
    nome = pegar_nome(uid)
    data, erro = get_worker("/rpc/rota", {"rota": rota, "alvo": uid, "corpo": 0}, timeout=40)
    if data is None:
        return await enviar_erro(ctx, erro)
    await ctx.send(f"📡 `{rota}` → **{nome}** | sucesso")

@bot.command(name="raw", help="JSON sanitizado do Worker")
async def raw(ctx, *, caminho: str):
    if not caminho.startswith("/"):
        caminho = "/" + caminho
    try:
        r = requests.get(f"{WORKER_URL}{caminho}", timeout=30)
        if r.status_code == 429:
            return await enviar_erro(ctx, "HTTP 429 — aguarde.")
        try:
            texto = json.dumps(sanitizar(r.json()), indent=2, ensure_ascii=False)
        except ValueError:
            texto = r.text or "sucesso"
        for b in bloco_seguro(texto, "json", 4):
            await ctx.send(b)
    except Exception as e:
        await enviar_erro(ctx, str(e))

@bot.command(name="help")
async def help_cmd(ctx):
    embed = discord.Embed(title="📋 Comandos", color=discord.Color.gold())
    embed.add_field(name="🏠 Salas", value="`!rooms all` `!rooms map` `!rooms maps` `!rooms owners`", inline=False)
    embed.add_field(
        name="👤 Jogador",
        value="`!profile` `!info` `!info <uid> bruto` `!status` `!statusinfo` `!nick` `!batch` `!groups`",
        inline=False
    )
    embed.add_field(
        name="🧪 Teste",
        value="`!func listar` `!func <rota> <uid>` `!testar <uid>`",
        inline=False
    )
    embed.add_field(
        name="👢 Kick / Tela",
        value=(
            "`!kick` `!tela` `!kicktela` — usam data.capture + data.update + gm.kick\n"
            "`!kickhold` `!kicktelahold` `!charge` — loop mín 1s\n"
            "`!stop <uid|all>` `!clearserves`"
        ),
        inline=False
    )
    embed.add_field(name="🛡️ Whitelist", value="`!whis` `!unwhis` `!whislist`", inline=False)
    embed.add_field(name="👥 Staff", value="`!addstaff` `!removestaff` `!stafflist`", inline=False)
    embed.add_field(name="📡 Outros", value="`!route` `!raw`", inline=False)
    embed.set_footer(text="Loops: mínimo 1 aplicação/s | Kick = data.capture + data.update + gm.kick")
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)