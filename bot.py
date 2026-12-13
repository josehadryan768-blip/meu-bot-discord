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

# ================== SISTEMA DE DONO ==================
# UIDs de jogo autorizados (você coloca os seus aqui)
DONOS_JOGO = set()

# Vínculo Discord <-> UID de jogo: {discord_user_id: uid_jogo}
VINCULOS = {}

# kickholds ativos: uid -> task
KICKHOLDS = {}

def eh_dono(ctx) -> bool:
    """Retorna True se o autor do comando está vinculado a um UID autorizado."""
    uid_jogo = VINCULOS.get(ctx.author.id)
    return uid_jogo is not None and uid_jogo in DONOS_JOGO

@bot.check
async def check_dono(ctx):
    """Check global: roda antes de todo comando. Recusa se não for dono."""
    # !help fica livre para todos
    if ctx.command and ctx.command.name == "help":
        return True
    # !escolhidos é o comando de registro; se a lista estiver vazia, deixa passar
    # para o primeiro dono se registrar.
    if ctx.command and ctx.command.name == "escolhidos":
        if not DONOS_JOGO:
            return True
        return eh_dono(ctx)
    if not eh_dono(ctx):
        embed = discord.Embed(
            title="🚫 Sem permissão",
            description="Você não está na lista de donos. Use `!escolhidos <uid_do_jogo>` se for o dono.",
            color=discord.Color.red()
        )
        await ctx.send(embed=embed)
        return False
    return True

# ---------------- utilidades ----------------
def normalizar_uid(uid: str) -> str:
    uid = str(uid).strip()
    if not re.fullmatch(r"\d{6,12}", uid):
        raise ValueError(f"UID inválido: `{uid}` (precisa ser só dígitos, 6–12)")
    if len(uid) == 9 and not uid.startswith("1"):
        return "1" + uid
    return uid

def parse_duracao(s: str) -> int:
    if s is None or s == "":
        return 0
    s = str(s).strip().lower()
    m = re.fullmatch(r"(\d+)\s*([smhd]?)", s)
    if not m:
        raise ValueError(f"Duração inválida: `{s}` (use 30s, 20m, 1h, 20d)")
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
    return "sucesso" if v is None else v

def okDeep(obj):
    if obj is None:
        return "sucesso"
    if isinstance(obj, list):
        return [okDeep(x) for x in obj]
    if isinstance(obj, dict):
        return {k: okDeep(v) for k, v in obj.items()}
    return obj

def get_worker(path: str, params: dict = None, timeout: int = 30):
    try:
        r = requests.get(f"{WORKER_URL}{path}", params=params or {}, timeout=timeout)
        try:
            data = r.json()
        except ValueError:
            return None, f"HTTP {r.status_code} — resposta não é JSON"
        if isinstance(data, dict) and data.get("erro"):
            return data, data["erro"]
        return data, None
    except requests.exceptions.Timeout:
        return None, f"Timeout após {timeout}s"
    except Exception as e:
        return None, f"Falha de rede: {type(e).__name__}"

def fmt_json(obj, limite=1000):
    try:
        s = json.dumps(okDeep(obj), indent=2, ensure_ascii=False)
    except Exception:
        s = str(obj)
    return s if len(s) <= limite else s[:limite] + "\n... (cortado)"

def bloco_seguro(texto: str, lang: str = "json", max_blocos: int = 5):
    if not texto:
        return []
    blocos = [texto[i:i+1900] for i in range(0, len(texto), 1900)]
    out = [f"```{lang}\n{b}\n```" for b in blocos[:max_blocos]]
    if len(blocos) > max_blocos:
        out.append(f"⚠️ Resposta longa ({len(texto)} chars). Mostrando {max_blocos} blocos.")
    return out

async def enviar_erro(ctx, msg):
    e = discord.Embed(title="❌ Erro", description=str(msg)[:2000], color=discord.Color.red())
    await ctx.send(embed=e)

def sala_ou_none(x):
    if isinstance(x, dict) and x.get("roomname"):
        return x
    return None

def url_avatar(head_id):
    if head_id is None or head_id == "sucesso":
        return None
    return f"http://ak-hwavatar.miniworldgame.com/avatar/{head_id}.png"

def esta_em_sala(uid: str):
    data, erro = get_worker("/rpc/estado", {"uin": uid})
    if data is None:
        return False, None, erro
    sala = sala_ou_none(data.get("sala"))
    return bool(data.get("emJogo") and sala), sala, None

# ---------------- eventos ----------------
@bot.event
async def on_ready():
    print(f'✅ Bot online como {bot.user}')

# ==================================================================
# DONO — registro
# ==================================================================
@bot.command(name='escolhidos', help='Registra/lista/remove donos do bot. Uso: !escolhidos [uid] | !escolhidos remover <uid> | !escolhidos lista')
async def escolhidos(ctx, acao: str = None, uid: str = None):
    # Sem argumento: se lista vazia, só avisa; se não, mostra a lista (só dono vê)
    if acao is None:
        if not DONOS_JOGO:
            embed = discord.Embed(
                title="👑 Nenhum dono registrado ainda",
                description="Use `!escolhidos <uid_do_jogo>` para registrar o primeiro dono.",
                color=discord.Color.gold()
            )
            return await ctx.send(embed=embed)
        if not eh_dono(ctx):
            return await enviar_erro(ctx, "Você não é dono. Não posso mostrar a lista.")
        embed = discord.Embed(title="👑 Donos registrados", color=discord.Color.gold())
        for u in sorted(DONOS_JOGO):
            embed.add_field(name=f"UID `{u}`", value="autorizado", inline=True)
        embed.set_footer(text=f"Total: {len(DONOS_JOGO)}")
        return await ctx.send(embed=embed)

    # !escolhidos remover <uid>
    if acao.lower() == "remover":
        if not eh_dono(ctx):
            return await enviar_erro(ctx, "Só donos podem remover donos.")
        if not uid:
            return await enviar_erro(ctx, "Uso: `!escolhidos remover <uid>`")
        try:
            uid = normalizar_uid(uid)
        except ValueError as e:
            return await enviar_erro(ctx, e)
        if uid not in DONOS_JOGO:
            return await enviar_erro(ctx, f"`{uid}` não está na lista de donos.")
        DONOS_JOGO.discard(uid)
        # remove vínculos que apontem para esse uid
        for did, u in list(VINCULOS.items()):
            if u == uid:
                VINCULOS.pop(did, None)
        embed = discord.Embed(title="🗑️ Dono removido", color=discord.Color.dark_red())
        embed.add_field(name="UID", value=f"`{uid}`", inline=True)
        return await ctx.send(embed=embed)

    # !escolhidos lista
    if acao.lower() == "lista":
        if not eh_dono(ctx):
            return await enviar_erro(ctx, "Só donos podem ver a lista.")
        embed = discord.Embed(title="👑 Donos registrados", color=discord.Color.gold())
        for u in sorted(DONOS_JOGO):
            embed.add_field(name=f"UID `{u}`", value="autorizado", inline=True)
        embed.set_footer(text=f"Total: {len(DONOS_JOGO)}")
        return await ctx.send(embed=embed)

    # !escolhidos <uid> — registro
    # Se lista vazia, qualquer um pode registrar o primeiro (bootstrap).
    # Se não vazia, só dono pode adicionar.
    if DONOS_JOGO and not eh_dono(ctx):
        return await enviar_erro(ctx, "Só donos podem adicionar novos donos.")

    # o argumento pode ser "escolhidos <uid>" -> acao é o uid
    candidato = acao
    try:
        candidato = normalizar_uid(candidato)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    DONOS_JOGO.add(candidato)
    VINCULOS[ctx.author.id] = candidato
    embed = discord.Embed(title="👑 Dono registrado", color=discord.Color.gold())
    embed.add_field(name="UID de jogo", value=f"`{candidato}`", inline=True)
    embed.add_field(name="Discord", value=ctx.author.mention, inline=True)
    embed.set_footer(text="Agora só quem está vinculado a um UID da lista pode usar os comandos.")
    await ctx.send(embed=embed)

# ==================================================================
# SALAS
# ==================================================================
@bot.group(name='rooms', invoke_without_command=True, help='Comandos de salas: all, map <id>')
async def rooms(ctx):
    embed = discord.Embed(title="🏠 Comandos de Salas", color=discord.Color.blue())
    embed.add_field(name="!rooms all", value="Lista todas as salas abertas (/todas)", inline=False)
    embed.add_field(name="!rooms map <id>", value="Lista salas de um mapa (/mapa)", inline=False)
    await ctx.send(embed=embed)

@rooms.command(name='all', help='Lista todas as salas abertas (worker /todas).')
async def rooms_all(ctx):
    await ctx.send("🔍 Buscando todas as salas...")
    data, erro = get_worker("/todas")
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("list") or []
    embed = discord.Embed(
        title=f"🏠 Salas abertas ({ok(data.get('count'))})",
        color=discord.Color.green()
    )
    if not lista:
        embed.description = "Nenhuma sala aberta agora."
    else:
        for s in lista[:10]:
            if not isinstance(s, dict):
                continue
            thumb = s.get('thumbnail') or s.get('cover')
            embed.add_field(
                name=str(ok(s.get('room_name')) or 'Sem nome'),
                value=(
                    f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\n"
                    f"Jogadores: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**\n"
                    f"Mapa: `{ok(s.get('map_type'))}` | IP: `{ok(s.get('room_ip'))}`\n"
                    f"Thumbnail: {'sim' if thumb else 'sucesso'}"
                ),
                inline=False
            )
        if len(lista) > 10:
            embed.set_footer(text=f"Mostrando 10 de {len(lista)}. Use !raw /todas.")
    await ctx.send(embed=embed)

@rooms.command(name='map', help='Lista salas de um mapa (worker /mapa?map_type=).')
async def rooms_map(ctx, map_type: str):
    await ctx.send(f"🔍 Buscando salas do mapa `{map_type}`...")
    data, erro = get_worker("/mapa", {"map_type": map_type})
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("roomlist") or []
    embed = discord.Embed(
        title=f"🗺️ Salas do mapa {map_type} ({ok(data.get('count'))})",
        color=discord.Color.green()
    )
    if not lista:
        embed.description = str(ok(data.get("aviso")) or "Nenhuma sala encontrada.")
    else:
        for s in lista[:10]:
            if not isinstance(s, dict):
                continue
            thumb = s.get('thumbnail') or s.get('cover')
            embed.add_field(
                name=str(ok(s.get('room_name')) or 'Sem nome'),
                value=(
                    f"Dono: **{ok(s.get('uname'))}** (`{ok(s.get('uin'))}`)\n"
                    f"Jogadores: **{ok(s.get('cur_count'))}/{ok(s.get('max_count'))}**\n"
                    f"IP: `{ok(s.get('room_ip'))}` | Porta: `{ok(s.get('room_port'))}`\n"
                    f"Thumbnail: {'sim' if thumb else 'sucesso'}"
                ),
                inline=False
            )
    await ctx.send(embed=embed)

# ==================================================================
# PERFIL
# ==================================================================
@bot.command(name='profile', help='Perfil de um jogador (worker /perfil?uin=). Mostra TODAS as infos.')
async def profile(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    await ctx.send(f"🔍 Buscando perfil de `{uid}`...")
    data, erro = get_worker("/perfil", {"uin": uid})
    if data is None:
        return await enviar_erro(ctx, erro)

    g = data.get('gender')
    try:
        g = int(g) if g is not None else 0
    except (ValueError, TypeError):
        g = 0
    genero = {1: "Masculino", 2: "Feminino"}.get(g, "Outro")

    embed = discord.Embed(
        title=f"👤 {ok(data.get('nick'))}",
        description=str(ok(data.get("mood")) or "Sem status"),
        color=discord.Color.blue()
    )
    url_img = url_avatar(data.get('head_id'))
    if url_img:
        embed.set_thumbnail(url=url_img)

    embed.add_field(name="UID", value=f"`{ok(data.get('uin'))}`", inline=True)
    embed.add_field(name="Gênero", value=genero, inline=True)
    embed.add_field(name="País", value=str(ok(data.get('country'))), inline=True)
    embed.add_field(name="Idioma", value=str(ok(data.get('lang'))), inline=True)
    embed.add_field(name="Mostrar país", value=str(ok(data.get('show_country'))), inline=True)
    embed.add_field(name="VIP", value=f"Nível {ok(data.get('vip_level'))}", inline=True)
    embed.add_field(name="Popularidade", value=str(ok(data.get('popularity'))), inline=True)
    embed.add_field(name="Permissão", value=str(ok(data.get('permission'))), inline=True)
    embed.add_field(name="Modelo", value=str(ok(data.get('model'))), inline=True)
    embed.add_field(name="Skin ID", value=str(ok(data.get('skin_id'))), inline=True)
    embed.add_field(name="Head ID", value=str(ok(data.get('head_id'))), inline=True)
    embed.add_field(name="Head Frame", value=str(ok(data.get('head_frame_id'))), inline=True)
    embed.add_field(name="Mood Icon", value=str(ok(data.get('mood_icon'))), inline=True)
    embed.add_field(name="Device ID", value=f"`{ok(data.get('device_id'))}`", inline=False)
    embed.add_field(name="Criado em", value=str(ok(data.get('create_time'))), inline=True)
    embed.add_field(name="Custom Skin", value=str(ok(data.get('custom_skin_time'))), inline=True)
    embed.set_footer(text=f"ret={ok(data.get('ret'))}")
    await ctx.send(embed=embed)

    for b in bloco_seguro(fmt_json(data, 8000), "json", 4):
        await ctx.send(b)

# ==================================================================
# GRUPOS
# ==================================================================
@bot.command(name='groups', help='Grupos da conta configurada (worker /grupos).')
async def groups(ctx):
    await ctx.send("🔍 Buscando grupos...")
    data, erro = get_worker("/grupos")
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("data") or []
    embed = discord.Embed(
        title=f"👥 Grupos ({ok(data.get('count'))})",
        color=discord.Color.purple()
    )
    if not lista:
        embed.description = "Nenhum grupo encontrado."
    else:
        for g in lista[:5]:
            if not isinstance(g, dict):
                continue
            nome = ok(g.get('group_name') or g.get('name')) or 'Sem nome'
            gid = ok(g.get('group_id') or g.get('id'))
            membros = ok(g.get('members_num') or g.get('member_count'))
            dono = ok(g.get('owner_uin') or g.get('owner'))
            embed.add_field(
                name=str(nome),
                value=f"ID: `{gid}`\nMembros: {membros}\nDono: `{dono}`",
                inline=False
            )
    setting = data.get("setting") or {}
    if setting:
        embed.add_field(name="Setting", value=f"```json\n{fmt_json(setting, 900)}\n```", inline=False)
    embed.set_footer(text=f"ret={ok(data.get('ret'))}")
    await ctx.send(embed=embed)

# ==================================================================
# ESTADO
# ==================================================================
@bot.command(name='status', help='Em qual sala o jogador está (worker /rpc/estado). Tenta mostrar thumbnail.')
async def status(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    await ctx.send(f"🎮 Consultando estado de `{uid}`...")
    data, erro = get_worker("/rpc/estado", {"uin": uid})
    if data is None:
        return await enviar_erro(ctx, erro)

    sala = sala_ou_none(data.get("sala"))
    if data.get("emJogo") and sala:
        embed = discord.Embed(title="🟢 Em jogo", color=discord.Color.green())
        thumb = sala.get('thumbnail') or data.get('thumbnail')
        if thumb and thumb != "sucesso":
            embed.set_image(url=thumb)
            rodape = "thumbnail: carregada"
        else:
            rodape = "thumbnail: worker não devolveu"
        embed.add_field(name="Nick", value=str(ok(data.get('nick'))), inline=True)
        embed.add_field(name="Sala", value=str(ok(sala.get('roomname'))), inline=True)
        embed.add_field(name="Room ID", value=str(ok(sala.get('roomID'))), inline=True)
        embed.add_field(name="Jogadores", value=f"{ok(sala.get('curPlayerNum'))}/{ok(sala.get('maxPlayerNum'))}", inline=True)
        embed.add_field(name="Host?", value="Sim" if sala.get('isHost') else "Não", inline=True)
        embed.add_field(name="Host Type", value=str(ok(sala.get('hostType'))), inline=True)
        embed.add_field(name="Room Type", value=str(ok(sala.get('roomtype'))), inline=True)
        embed.add_field(name="Room Label", value=str(ok(sala.get('roomlabel'))), inline=True)
        embed.add_field(name="Team Mode", value=str(ok(sala.get('teamMode'))), inline=True)
        embed.set_footer(text=f"code={ok(data.get('code'))} | {rodape}")
        await ctx.send(embed=embed)
        for b in bloco_seguro(fmt_json(data.get('statusinfo'), 4000), "json", 3):
            await ctx.send(b)
    else:
        embed = discord.Embed(title="🔴 Fora de sala", color=discord.Color.red())
        embed.add_field(name="Nick", value=str(ok(data.get('nick'))), inline=True)
        embed.add_field(name="emJogo", value=str(ok(data.get('emJogo'))), inline=True)
        embed.set_footer(text=f"code={ok(data.get('code'))}")
        await ctx.send(embed=embed)

# ==================================================================
# KICK
# ==================================================================
@bot.command(name='kick', help='Expulsa o jogador agora (worker /rpc/kick). Uso: !kick <uid>')
async def kick(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    await ctx.send(f"👢 Enviando kick para `{uid}`...")
    data, erro = get_worker("/rpc/kick", {"alvo": uid}, timeout=45)
    if data is None:
        return await enviar_erro(ctx, erro)

    antes = sala_ou_none(data.get('antes'))
    depois = sala_ou_none(data.get('depois'))
    embed = discord.Embed(title="👢 Resultado do Kick", color=discord.Color.red())
    embed.add_field(name="Enviado", value=f"```json\n{fmt_json(data.get('enviado'), 500)}\n```", inline=False)
    embed.add_field(name="Mudou?", value="Sim" if data.get('mudou') else "Não", inline=True)
    embed.add_field(name="Antes", value=f"Em sala: {ok(antes.get('roomname'))}" if antes else "Fora", inline=True)
    embed.add_field(name="Depois", value=f"Em sala: {ok(depois.get('roomname'))}" if depois else "Fora", inline=True)
    embed.add_field(name="Resposta crua", value=f"```json\n{fmt_json(data.get('resposta'), 900)}\n```", inline=False)
    await ctx.send(embed=embed)

# ==================================================================
# KICKHOLD (background, não para quando sai, kicka de novo se entrar)
# ==================================================================
async def _kickhold_task(ctx, uid: str, duracao_s: int, intervalo_s: int):
    inicio = time.monotonic()
    rodadas = 0
    kicks_enviados = 0
    kicks_em_sala = 0
    ultima_sala = None
    erro_count = 0
    cancelado = False

    try:
        while True:
            if time.monotonic() - inicio >= duracao_s:
                break

            rodadas += 1
            em_sala, sala, erro = esta_em_sala(uid)

            if erro:
                erro_count += 1
                if erro_count >= 5:
                    await ctx.send(f"⚠️ 5 erros seguidos consultando estado de `{uid}`, parando. Último: {erro}")
                    break
                await asyncio.sleep(intervalo_s)
                continue
            erro_count = 0

            if em_sala:
                nome_sala = sala.get('roomname') if sala else "?"
                if ultima_sala is not None and nome_sala != ultima_sala:
                    await ctx.send(f"🔄 `{uid}` entrou em outra sala: **{ok(nome_sala)}** — kickando de novo.")
                ultima_sala = nome_sala

                data, erro_kick = get_worker("/rpc/kick", {"alvo": uid}, timeout=45)
                kicks_enviados += 1
                if data is None:
                    erro_count += 1
                    if erro_count >= 5:
                        await ctx.send(f"⚠️ 5 erros seguidos no kick de `{uid}`, parando. Último: {erro_kick}")
                        break
                else:
                    kicks_em_sala += 1
                    depois = sala_ou_none(data.get('depois'))
                    if not depois:
                        ultima_sala = None

            await asyncio.sleep(intervalo_s)

    except asyncio.CancelledError:
        cancelado = True
        raise

    finally:
        KICKHOLDS.pop(uid, None)
        embed = discord.Embed(
            title="🔁 Kickhold cancelado" if cancelado else "🔁 Kickhold finalizado",
            color=discord.Color.dark_red() if cancelado else discord.Color.orange()
        )
        embed.add_field(name="Alvo", value=str(uid), inline=True)
        embed.add_field(name="Duração limite", value=fmt_duracao(duracao_s), inline=True)
        embed.add_field(name="Rodadas", value=str(rodadas), inline=True)
        embed.add_field(name="Kicks enviados", value=str(kicks_enviados), inline=True)
        embed.add_field(name="Kicks com alvo em sala", value=str(kicks_em_sala), inline=True)
        try:
            await ctx.send(embed=embed)
        except Exception:
            pass

@bot.command(name='kickhold', help='Reenvia kick até o tempo acabar, mesmo se o alvo sair. Uso: !kickhold <uid> <duração> [intervalo]')
async def kickhold(ctx, uid: str, duracao: str, intervalo: int = 5):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
        intervalo = max(1, min(intervalo, 60))
    except ValueError as e:
        return await enviar_erro(ctx, e)

    if uid in KICKHOLDS:
        return await enviar_erro(ctx, f"Já existe um kickhold ativo para `{uid}`. Use `!kickholdstop {uid}` antes.")

    em_sala, sala, erro = esta_em_sala(uid)
    if erro:
        await ctx.send(f"⚠️ Não consegui consultar estado inicial: {erro}")
    sala_inicial = sala.get('roomname') if sala else "fora"

    await ctx.send(
        f"🔁 Kickhold em `{uid}` por até **{fmt_duracao(seg)}** (intervalo {intervalo}s).\n"
        f"Vou kickar sempre que ele estiver em sala — se sair e entrar em outra, kicko de novo.\n"
        f"Sala inicial: **{ok(sala_inicial)}**\n"
        f"Para cancelar: `!kickholdstop {uid}`"
    )

    task = asyncio.create_task(_kickhold_task(ctx, uid, seg, intervalo))
    KICKHOLDS[uid] = task

@bot.command(name='kickloop', help='Alias de !kickhold. Uso: !kickloop <uid> <duração> [intervalo]')
async def kickloop(ctx, uid: str, duracao: str = "1m", intervalo: int = 5):
    await kickhold(ctx, uid, duracao, intervalo)

@bot.command(name='kickholdstop', help='Cancela um kickhold ativo. Uso: !kickholdstop <uid>')
async def kickholdstop(ctx, uid: str):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)

    task = KICKHOLDS.get(uid)
    if not task:
        return await enviar_erro(ctx, f"Nenhum kickhold ativo para `{uid}`.")

    task.cancel()
    KICKHOLDS.pop(uid, None)

    embed = discord.Embed(title="🛑 Kickhold cancelado", color=discord.Color.dark_red())
    embed.add_field(name="Alvo", value=str(uid), inline=True)
    await ctx.send(embed=embed)

# ==================================================================
# ROTA CRUA
# ==================================================================
@bot.command(name='route', help='Envia rota crua (worker /rpc/rota). Uso: !route <rota> <uid> [corpo]')
async def route(ctx, route_name: str, uid: str, corpo: int = 0):
    try:
        uid = normalizar_uid(uid)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    await ctx.send(f"📡 Enviando rota `{route_name}` para `{uid}` (corpo={corpo})...")
    data, erro = get_worker("/rpc/rota", {"rota": route_name, "alvo": uid, "corpo": corpo}, timeout=45)
    if data is None:
        return await enviar_erro(ctx, erro)
    embed = discord.Embed(title="📡 Resposta da rota", color=discord.Color.blurple())
    embed.add_field(name="Enviado", value=f"```json\n{fmt_json(data.get('enviado'), 500)}\n```", inline=False)
    embed.add_field(name="Resposta", value=f"```json\n{fmt_json(data.get('resposta'), 1500)}\n```", inline=False)
    await ctx.send(embed=embed)

# ==================================================================
# RAW
# ==================================================================
@bot.command(name='raw', help='JSON cru de uma rota do worker. Uso: !raw /todas')
async def raw(ctx, *, caminho: str):
    if not caminho.startswith("/"):
        caminho = "/" + caminho
    await ctx.send(f"📦 GET `{WORKER_URL}{caminho}` ...")
    try:
        r = requests.get(f"{WORKER_URL}{caminho}", timeout=35)
    except Exception as e:
        return await enviar_erro(ctx, f"Falha de rede: {type(e).__name__}")
    if r.status_code >= 400:
        await ctx.send(f"⚠️ HTTP {r.status_code}")
    texto = r.text or "(vazio)"
    try:
        texto = json.dumps(okDeep(r.json()), indent=2, ensure_ascii=False)
    except ValueError:
        pass
    for b in bloco_seguro(texto, "json", 5):
        await ctx.send(b)

# ==================================================================
# IA
# ==================================================================
@bot.command(name='code', help='Gera código com IA (Groq). Uso: !code <pedido>')
async def code(ctx, *, prompt: str):
    if not groq_client:
        return await enviar_erro(ctx, "GROQ_API_KEY não configurada.")
    await ctx.send(f"🤖 Gerando código para: *{prompt}*...")
    try:
        completion = groq_client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": "You are an expert programmer. Reply only with code, no explanations."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.5,
        )
        generated = completion.choices[0].message.content or "(vazio)"
        for b in bloco_seguro(generated, "python", 5):
            await ctx.send(b)
    except Exception as e:
        await enviar_erro(ctx, f"Groq: {e}")

# ==================================================================
# AJUDA
# ==================================================================
@bot.command(name='help', help='Mostra todos os comandos.')
async def help_cmd(ctx):
    embed = discord.Embed(title="📋 Comandos do Bot", color=discord.Color.gold())
    embed.add_field(name="👑 Dono", value="`!escolhidos <uid>` — registra dono\n`!escolhidos lista` — lista donos\n`!escolhidos remover <uid>` — remove dono", inline=False)
    embed.add_field(name="🏠 Salas", value="`!rooms all` — todas as salas (/todas)\n`!rooms map <id>` — salas de um mapa (/mapa)", inline=False)
    embed.add_field(name="👤 Perfil", value="`!profile <uid>` — todas as infos + avatar (/perfil)", inline=False)
    embed.add_field(name="👥 Grupos", value="`!groups` — grupos (/grupos)", inline=False)
    embed.add_field(name="🎮 Estado", value="`!status <uid>` — sala atual + thumbnail se houver (/rpc/estado)", inline=False)
    embed.add_field(
        name="👢 Kick",
        value=(
            "`!kick <uid>` — kick único (/rpc/kick)\n"
            "`!kickhold <uid> <duração> [intervalo]` — reenvia até o tempo acabar, mesmo se sair\n"
            "`!kickloop <uid> [duração] [intervalo]` — alias de kickhold\n"
            "`!kickholdstop <uid>` — cancela kickhold ativo"
        ),
        inline=False
    )
    embed.add_field(name="📡 Rota crua", value="`!route <rota> <uid> [corpo]` (/rpc/rota)", inline=False)
    embed.add_field(name="📦 Raw", value="`!raw /todas` — JSON cru de qualquer rota", inline=False)
    embed.add_field(name="🤖 IA", value="`!code <pedido>` (Groq)", inline=False)
    embed.set_footer(text="Só donos usam os comandos. null vira 'sucesso'. Sempre adicione '1' antes do UID.")
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)