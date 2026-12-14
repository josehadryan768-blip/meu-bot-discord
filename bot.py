import discord
from discord.ext import commands
import requests
import os
import json
import re
import time
import asyncio
from groq import Groq

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
WORKER_URL = os.getenv("WORKER_URL", "https://mini-worldmap.apiminiworld.workers.dev")

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
groq_client = Groq(api_key=GROQ_KEY) if GROQ_KEY else None

HOLDS = {}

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

def fmt_json(obj, limite=900):
    try:
        s = json.dumps(sanitizar(obj), indent=2, ensure_ascii=False)
    except Exception:
        s = "sucesso"
    return s if len(s) <= limite else s[:limite] + "\n... (cortado)"

def bloco_seguro(texto: str, lang: str = "json", max_blocos: int = 4):
    if not texto:
        return []
    blocos = [texto[i:i+1900] for i in range(0, len(texto), 1900)]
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

@bot.event
async def on_ready():
    print(f"✅ Bot online como {bot.user}")

# ===================== SALAS =====================
@bot.group(name="rooms", invoke_without_command=True)
async def rooms(ctx):
    embed = discord.Embed(title="🏠 Salas", color=discord.Color.blue())
    embed.add_field(name="!rooms all", value="Lista todas as salas abertas no momento", inline=False)
    embed.add_field(name="!rooms map <id>", value="Lista as salas de um mapa específico", inline=False)
    embed.add_field(name="!rooms maps", value="Lista todos os map_type (UID do mapa) + nomes", inline=False)
    embed.add_field(name="!rooms owners", value="Mostra todos os donos de sala abertas agora", inline=False)
    await ctx.send(embed=embed)

@rooms.command(name="all")
async def rooms_all(ctx):
    await ctx.send("🔍 Buscando todas as salas...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)

    lista = data.get("list") or []
    embed = discord.Embed(title=f"🏠 Salas abertas ({len(lista)})", color=discord.Color.green())

    if not lista:
        embed.description = "Nenhuma sala aberta agora."
    else:
        for s in lista[:12]:
            if not isinstance(s, dict):
                continue
            embed.add_field(
                name=str(ok(s.get("room_name")) or "Sem nome"),
                value=(
                    f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\n"
                    f"Jogadores: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**\n"
                    f"Mapa: `{ok(s.get('map_type'))}` | Ping: `{ok(s.get('ping'))}`"
                ),
                inline=False
            )
        if len(lista) > 12:
            embed.set_footer(text=f"Mostrando 12 de {len(lista)}")
    await ctx.send(embed=embed)

@rooms.command(name="map")
async def rooms_map(ctx, map_type: str):
    await ctx.send(f"🔍 Buscando salas do mapa `{map_type}`...")
    data, erro = get_worker("/mapa", {"map_type": map_type})
    if data is None:
        return await enviar_erro(ctx, erro)

    lista = data.get("roomlist") or []
    embed = discord.Embed(title=f"🗺️ Mapa {map_type} ({len(lista)})", color=discord.Color.green())

    if not lista:
        embed.description = "Nenhuma sala neste mapa agora."
    else:
        for s in lista[:12]:
            if not isinstance(s, dict):
                continue
            embed.add_field(
                name=str(ok(s.get("room_name")) or "Sem nome"),
                value=(
                    f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\n"
                    f"Jogadores: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**\n"
                    f"IP: `{ok(s.get('room_ip'))}`"
                ),
                inline=False
            )
    await ctx.send(embed=embed)

@rooms.command(name="maps")
async def rooms_maps(ctx):
    await ctx.send("🔍 Buscando mapas abertos agora...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)

    lista = data.get("list") or []
    mapas = {}

    for s in lista:
        if not isinstance(s, dict):
            continue
        map_type = str(s.get("map_type") or "").strip()
        if not map_type:
            continue

        nome = s.get("map_name") or s.get("room_name") or "Sem nome"

        if map_type not in mapas:
            mapas[map_type] = {
                "nome": nome,
                "salas": 1,
                "jogadores": int(s.get("cur_count") or 0)
            }
        else:
            mapas[map_type]["salas"] += 1
            mapas[map_type]["jogadores"] += int(s.get("cur_count") or 0)

    if not mapas:
        return await ctx.send("Nenhum mapa encontrado no momento.")

    ordenados = sorted(mapas.items(), key=lambda x: x[1]["salas"], reverse=True)

    embed = discord.Embed(
        title=f"🗺️ Mapas abertos agora ({len(ordenados)})",
        description="Use o **map_type** no comando:\n`!rooms map <map_type>`",
        color=discord.Color.green()
    )

    for map_type, info in ordenados[:25]:
        embed.add_field(
            name=f"{info['nome'][:40]}",
            value=(
                f"**map_type:** `{map_type}`\n"
                f"Salas: **{info['salas']}** | Jogadores: **{info['jogadores']}**"
            ),
            inline=True
        )

    if len(ordenados) > 25:
        embed.set_footer(text=f"Mostrando 25 de {len(ordenados)} mapas")

    await ctx.send(embed=embed)

    lista_ids = "\n".join([f"{mt} | {info['nome']}" for mt, info in ordenados[:40]])
    for b in bloco_seguro(lista_ids, "", 3):
        await ctx.send(b)

@rooms.command(name="owners")
async def rooms_owners(ctx):
    await ctx.send("🔍 Buscando donos de todas as salas...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)

    lista = data.get("list") or []
    donos = {}
    for s in lista:
        if not isinstance(s, dict):
            continue
        uin = str(s.get("uin") or "")
        if uin:
            donos[uin] = {
                "nick": s.get("uname") or "?",
                "sala": s.get("room_name") or "?",
                "jogadores": f"{s.get('cur_count', '?')}/{s.get('max_count', '?')}"
            }

    if not donos:
        return await ctx.send("Nenhum dono encontrado.")

    embed = discord.Embed(title=f"👑 Donos de sala ({len(donos)})", color=discord.Color.gold())
    for i, (uin, info) in enumerate(list(donos.items())[:20]):
        embed.add_field(
            name=f"{info['nick']}",
            value=f"UID: `{uin}`\nSala: {info['sala']}\nJogadores: {info['jogadores']}",
            inline=True
        )
    if len(donos) > 20:
        embed.set_footer(text=f"Mostrando 20 de {len(donos)}")
    await ctx.send(embed=embed)

    uids = "\n".join(donos.keys())
    for b in bloco_seguro(uids, "", 3):
        await ctx.send(b)

# ===================== PERFIL =====================
@bot.command(name="profile", help="Mostra o perfil completo de um jogador")
async def profile(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    nome = pegar_nome(uid)
    await ctx.send(f"🔍 Buscando perfil de **{nome}** (`{uid}`)...")

    data, erro = get_worker("/perfil", {"uin": uid})
    if data is None:
        return await enviar_erro(ctx, erro)

    g = data.get("gender")
    try:
        g = int(g) if g is not None else 0
    except:
        g = 0
    genero = {1: "Masculino", 2: "Feminino"}.get(g, "Outro")

    embed = discord.Embed(
        title=f"👤 {ok(data.get('nick'))}",
        description=str(ok(data.get("mood")) or "Sem status"),
        color=discord.Color.blue()
    )
    url_img = url_avatar(data.get("head_id"))
    if url_img:
        embed.set_thumbnail(url=url_img)

    embed.add_field(name="UID", value=f"`{ok(data.get('uin'))}`", inline=True)
    embed.add_field(name="Gênero", value=genero, inline=True)
    embed.add_field(name="País", value=str(ok(data.get("country"))), inline=True)
    embed.add_field(name="VIP", value=f"Nível {ok(data.get('vip_level'))}", inline=True)
    embed.add_field(name="Head ID", value=str(ok(data.get("head_id"))), inline=True)
    embed.add_field(name="Moldura", value=str(ok(data.get("head_frame_id"))), inline=True)
    embed.add_field(name="Criado em", value=str(ok(data.get("create_time"))), inline=True)
    embed.add_field(name="Popularidade", value=str(ok(data.get("popularity"))), inline=True)
    await ctx.send(embed=embed)

# ===================== GRUPOS =====================
@bot.command(name="groups", help="Lista os grupos da conta configurada no Worker")
async def groups(ctx):
    await ctx.send("🔍 Buscando grupos...")
    data, erro = get_worker("/grupos")
    if data is None:
        return await enviar_erro(ctx, erro)

    lista = data.get("data") or []
    embed = discord.Embed(title=f"👥 Grupos ({len(lista)})", color=discord.Color.purple())

    if not lista:
        embed.description = "Nenhum grupo encontrado."
    else:
        for g in lista[:8]:
            if not isinstance(g, dict):
                continue
            nome = ok(g.get("group_name") or g.get("name")) or "Sem nome"
            gid = ok(g.get("group_id") or g.get("id"))
            membros = ok(g.get("members_num") or len(g.get("members") or []))
            embed.add_field(name=str(nome), value=f"ID: `{gid}`\nMembros: {membros}", inline=False)
    await ctx.send(embed=embed)

# ===================== STATUS =====================
@bot.command(name="status", help="Mostra se o jogador está em sala e qual sala")
async def status(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    nome = pegar_nome(uid)
    await ctx.send(f"🎮 Consultando estado de **{nome}** (`{uid}`)...")

    data, erro = get_worker("/rpc/estado", {"uin": uid})
    if data is None:
        return await enviar_erro(ctx, erro)

    sala = sala_ou_none(data.get("sala"))
    if data.get("emJogo") and sala:
        embed = discord.Embed(title=f"🟢 {nome} está em jogo", color=discord.Color.green())
        embed.add_field(name="Sala", value=str(ok(sala.get("roomname"))), inline=True)
        embed.add_field(name="Jogadores", value=f"{ok(sala.get('curPlayerNum'))}/{ok(sala.get('maxPlayerNum'))}", inline=True)
        embed.add_field(name="Host?", value="Sim" if sala.get("isHost") else "Não", inline=True)
        await ctx.send(embed=embed)
    else:
        embed = discord.Embed(title=f"🔴 {nome} está fora de sala", color=discord.Color.red())
        embed.add_field(name="UID", value=uid, inline=True)
        await ctx.send(embed=embed)

# ===================== KICK =====================
@bot.command(name="kick", help="Expulsa o jogador da sala atual (1 vez)")
async def kick(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    nome = pegar_nome(uid)
    await ctx.send(f"👢 Enviando kick para **{nome}** (`{uid}`)...")

    data, erro = get_worker("/rpc/kick", {"alvo": uid}, timeout=45)
    if data is None:
        return await enviar_erro(ctx, erro)

    mudou = data.get("mudou")
    embed = discord.Embed(title=f"👢 Kick → {nome}", color=discord.Color.red())
    embed.add_field(name="UID", value=uid, inline=True)
    embed.add_field(name="Resultado", value="Saiu da sala" if mudou else "Já estava fora / sem mudança", inline=True)
    embed.add_field(name="Status", value="sucesso", inline=True)
    await ctx.send(embed=embed)

# ===================== TELA =====================
@bot.command(name="tela", help="Envia data.capture (tela preta) no jogador")
async def tela(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    nome = pegar_nome(uid)
    await ctx.send(f"⬛ Enviando tela preta para **{nome}** (`{uid}`)...")

    data, erro = get_worker("/rpc/rota", {"rota": "data.capture", "alvo": uid, "corpo": 0}, timeout=40)
    if data is None:
        return await enviar_erro(ctx, erro)

    embed = discord.Embed(title=f"⬛ Tela Preta → {nome}", color=discord.Color.dark_grey())
    embed.add_field(name="UID", value=uid, inline=True)
    embed.add_field(name="Status", value="sucesso", inline=True)
    await ctx.send(embed=embed)

@bot.command(name="kicktela", help="Envia tela preta + kick na sequência (1 vez)")
async def kicktela(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    nome = pegar_nome(uid)
    await ctx.send(f"⬛👢 Enviando tela preta + kick para **{nome}** (`{uid}`)...")

    get_worker("/rpc/rota", {"rota": "data.capture", "alvo": uid, "corpo": 0}, timeout=25)
    data, erro = get_worker("/rpc/kick", {"alvo": uid}, timeout=40)

    embed = discord.Embed(title=f"⬛👢 Tela Preta + Kick → {nome}", color=discord.Color.dark_red())
    embed.add_field(name="UID", value=uid, inline=True)
    if data is None:
        embed.add_field(name="Status", value=f"erro: {erro}", inline=True)
    else:
        embed.add_field(name="Status", value="sucesso", inline=True)
        embed.add_field(name="Saiu?", value="Sim" if data.get("mudou") else "Não", inline=True)
    await ctx.send(embed=embed)

# ===================== HOLDS =====================
async def _hold_task(ctx, uid: str, nome: str, duracao_s: int, intervalo_s: int, usar_tela: bool = False):
    inicio = time.monotonic()
    rodadas = 0
    envios = 0
    cancelado = False
    tipo = "KickTelaHold" if usar_tela else "KickHold"

    try:
        while True:
            if time.monotonic() - inicio >= duracao_s:
                break

            rodadas += 1
            em_sala, sala, erro = esta_em_sala(uid)

            if erro:
                await asyncio.sleep(intervalo_s)
                continue

            if usar_tela:
                get_worker("/rpc/rota", {"rota": "data.capture", "alvo": uid, "corpo": 0}, timeout=20)

            get_worker("/rpc/kick", {"alvo": uid}, timeout=35)
            envios += 1
            await asyncio.sleep(intervalo_s)

    except asyncio.CancelledError:
        cancelado = True
        raise
    finally:
        HOLDS.pop(uid, None)
        embed = discord.Embed(
            title=f"{'🛑 ' if cancelado else '✅ '}{tipo} finalizado → {nome}",
            color=discord.Color.dark_red() if cancelado else discord.Color.orange()
        )
        embed.add_field(name="UID", value=uid, inline=True)
        embed.add_field(name="Duração", value=fmt_duracao(duracao_s), inline=True)
        embed.add_field(name="Rodadas", value=str(rodadas), inline=True)
        embed.add_field(name="Envios", value=str(envios), inline=True)
        embed.add_field(name="Status", value="sucesso", inline=True)
        try:
            await ctx.send(embed=embed)
        except Exception:
            pass

@bot.command(name="kickhold", help="Fica dando kick no jogador até o tempo acabar")
async def kickhold(ctx, uid: str, duracao: str, intervalo: int = 3):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
        intervalo = max(2, min(int(intervalo), 20))
    except ValueError as e:
        return await enviar_erro(ctx, e)

    if uid in HOLDS:
        return await enviar_erro(ctx, f"Já existe hold ativo para `{uid}`. Use `!holdstop {uid}`")

    nome = pegar_nome(uid)
    await ctx.send(
        f"🔁 **KickHold** em **{nome}** (`{uid}`) por **{fmt_duracao(seg)}** (a cada {intervalo}s).\n"
        f"Não para até o tempo acabar.\n"
        f"Para cancelar: `!holdstop {uid}`"
    )
    task = asyncio.create_task(_hold_task(ctx, uid, nome, seg, intervalo, usar_tela=False))
    HOLDS[uid] = task

@bot.command(name="kicktelahold", help="Fica mandando tela preta + kick até o tempo acabar")
async def kicktelahold(ctx, uid: str, duracao: str, intervalo: int = 4):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
        intervalo = max(2, min(int(intervalo), 20))
    except ValueError as e:
        return await enviar_erro(ctx, e)

    if uid in HOLDS:
        return await enviar_erro(ctx, f"Já existe hold ativo para `{uid}`. Use `!holdstop {uid}`")

    nome = pegar_nome(uid)
    await ctx.send(
        f"⬛👢 **KickTelaHold** em **{nome}** (`{uid}`) por **{fmt_duracao(seg)}** (a cada {intervalo}s).\n"
        f"Para cancelar: `!holdstop {uid}`"
    )
    task = asyncio.create_task(_hold_task(ctx, uid, nome, seg, intervalo, usar_tela=True))
    HOLDS[uid] = task

@bot.command(name="holdstop", help="Para qualquer hold ativo no jogador")
async def holdstop(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    task = HOLDS.get(uid)
    if not task:
        return await enviar_erro(ctx, f"Nenhum hold ativo para `{uid}`")

    nome = pegar_nome(uid)
    task.cancel()
    HOLDS.pop(uid, None)

    embed = discord.Embed(title=f"🛑 Hold cancelado → {nome}", color=discord.Color.dark_red())
    embed.add_field(name="UID", value=uid, inline=True)
    embed.add_field(name="Status", value="sucesso", inline=True)
    await ctx.send(embed=embed)

# ===================== CLEARSERVES =====================
@bot.command(name="clearserves", help="Kicka todos os donos de salas abertas (incluindo cloud room)")
async def clearserves(ctx):
    await ctx.send("🔍 Buscando donos de salas (normais + cloud) e enviando kick...")

    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)

    lista = data.get("list") or []
    uids = set()
    nomes = {}

    for s in lista:
        if not isinstance(s, dict):
            continue
        uin = str(s.get("uin") or "")
        if uin:
            uids.add(uin)
            nomes[uin] = s.get("uname") or uin

    if not uids:
        return await ctx.send("Nenhum dono encontrado.")

    await ctx.send(f"👢 Encontrados **{len(uids)}** donos. Começando os kicks...")

    sucesso = 0
    falha = 0
    for uid in list(uids)[:50]:
        data, erro = get_worker("/rpc/kick", {"alvo": uid}, timeout=25)
        if data is None:
            falha += 1
        else:
            sucesso += 1
        await asyncio.sleep(0.55)

    embed = discord.Embed(title="🧹 ClearServes finalizado", color=discord.Color.red())
    embed.add_field(name="Total de donos", value=str(len(uids)), inline=True)
    embed.add_field(name="Kicks com sucesso", value=str(sucesso), inline=True)
    embed.add_field(name="Falhas", value=str(falha), inline=True)
    embed.add_field(name="Status", value="sucesso", inline=True)
    embed.set_footer(text="Inclui salas normais e cloud room")
    await ctx.send(embed=embed)

# ===================== ROTA =====================
@bot.command(name="route", help="Envia uma rota livre (ex: data.capture, gm.kick)")
async def route(ctx, rota: str, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    nome = pegar_nome(uid)
    await ctx.send(f"📡 Enviando `{rota}` para **{nome}** (`{uid}`)...")

    data, erro = get_worker("/rpc/rota", {"rota": rota, "alvo": uid, "corpo": 0}, timeout=40)
    if data is None:
        return await enviar_erro(ctx, erro)

    embed = discord.Embed(title=f"📡 Rota enviada → {nome}", color=discord.Color.blurple())
    embed.add_field(name="Rota", value=rota, inline=True)
    embed.add_field(name="UID", value=uid, inline=True)
    embed.add_field(name="Status", value="sucesso", inline=True)
    await ctx.send(embed=embed)

# ===================== RAW =====================
@bot.command(name="raw", help="Mostra o JSON sanitizado de qualquer rota do Worker")
async def raw(ctx, *, caminho: str):
    if not caminho.startswith("/"):
        caminho = "/" + caminho
    await ctx.send(f"📦 Consultando `{caminho}`...")
    try:
        r = requests.get(f"{WORKER_URL}{caminho}", timeout=30)
        texto = r.text or "(vazio)"
        try:
            texto = json.dumps(sanitizar(r.json()), indent=2, ensure_ascii=False)
        except ValueError:
            texto = "sucesso"
        for b in bloco_seguro(texto, "json", 4):
            await ctx.send(b)
    except Exception as e:
        await enviar_erro(ctx, str(e))

# ===================== IA =====================
@bot.command(name="code", help="Gera código com IA (Groq)")
async def code(ctx, *, prompt: str):
    if not groq_client:
        return await enviar_erro(ctx, "GROQ_API_KEY não configurada.")
    await ctx.send("🤖 Gerando...")
    try:
        completion = groq_client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": "You are an expert programmer. Reply only with code."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.5,
        )
        generated = completion.choices[0].message.content or "sucesso"
        for b in bloco_seguro(generated, "python", 4):
            await ctx.send(b)
    except Exception as e:
        await enviar_erro(ctx, f"Erro: {e}")

# ===================== HELP =====================
@bot.command(name="help")
async def help_cmd(ctx):
    embed = discord.Embed(title="📋 Comandos do Bot", color=discord.Color.gold())
    embed.add_field(
        name="🏠 Salas",
        value=(
            "`!rooms all` — lista todas as salas abertas\n"
            "`!rooms map <id>` — salas de um mapa\n"
            "`!rooms maps` — lista todos os map_type + nomes\n"
            "`!rooms owners` — lista os donos das salas"
        ),
        inline=False
    )
    embed.add_field(name="👤 Perfil", value="`!profile <uid>` — perfil completo do jogador", inline=False)
    embed.add_field(name="👥 Grupos", value="`!groups` — grupos da conta do Worker", inline=False)
    embed.add_field(name="🎮 Estado", value="`!status <uid>` — mostra se o jogador está em sala", inline=False)
    embed.add_field(
        name="👢 Kick / Tela",
        value=(
            "`!kick <uid>` — kick uma vez\n"
            "`!tela <uid>` — tela preta uma vez\n"
            "`!kicktela <uid>` — tela preta + kick\n"
            "`!kickhold <uid> <tempo> [intervalo]` — kick repetido\n"
            "`!kicktelahold <uid> <tempo> [intervalo]` — tela preta + kick repetido\n"
            "`!holdstop <uid>` — para o hold\n"
            "`!clearserves` — kicka todos os donos de sala (incluindo cloud)"
        ),
        inline=False
    )
    embed.add_field(name="📡 Outros", value="`!route <rota> <uid>`\n`!raw /todas`\n`!code <pedido>`", inline=False)
    embed.set_footer(text="Todos os comandos mostram o nome do jogador | Durações: 30s 5m 1h 2d")
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)