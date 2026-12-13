import discord
from discord.ext import commands
import requests
import os
import json
import re
from groq import Groq

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
WORKER_URL = os.getenv("WORKER_URL", "https://mini-worldmap.apiminiworld.workers.dev")

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
groq_client = Groq(api_key=GROQ_KEY) if GROQ_KEY else None

# ---------------- utilidades ----------------
def normalizar_uid(uid: str) -> str:
    uid = str(uid).strip()
    if not re.fullmatch(r"\d{6,12}", uid):
        raise ValueError(f"UID inválido: `{uid}` (precisa ser só dígitos, 6–12)")
    if len(uid) == 9 and not uid.startswith("1"):
        return "1" + uid
    return uid

def parse_duracao(s: str) -> int:
    """Converte '20m', '20d', '1h', '30s' em segundos. Sem sufixo = segundos."""
    if s is None or s == "":
        return 0
    s = str(s).strip().lower()
    m = re.fullmatch(r"(\d+)\s*([smhd]?)", s)
    if not m:
        raise ValueError(f"Duração inválida: `{s}` (use 30s, 20m, 1h, 20d)")
    n = int(m.group(1))
    unidade = m.group(2) or "s"
    fator = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unidade]
    return n * fator

def fmt_duracao(seg: int) -> str:
    if seg <= 0:
        return "0s"
    partes = []
    for nome, f in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if seg >= f:
            q, seg = divmod(seg, f)
            partes.append(f"{q}{nome}")
    return " ".join(partes) or "0s"

def get_worker(path: str, params: dict = None, timeout: int = 30):
    try:
        r = requests.get(f"{WORKER_URL}{path}", params=params or {}, timeout=timeout)
        try:
            data = r.json()
        except ValueError:
            return None, f"HTTP {r.status_code} — resposta não é JSON: {r.text[:200]}"
        if isinstance(data, dict) and data.get("erro"):
            return data, data["erro"]
        return data, None
    except requests.exceptions.Timeout:
        return None, f"Timeout após {timeout}s (a ação pode ter sido enviada mesmo assim)"
    except Exception as e:
        return None, str(e)

def fmt_json(obj, limite=1000):
    try:
        s = json.dumps(obj, indent=2, ensure_ascii=False)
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

def url_avatar(head_id, uin=None):
    """Tenta montar URL de avatar. O worker não devolve URL pronta; usamos CDN padrão."""
    if head_id is None:
        return None
    hid = str(head_id)
    # padrão mais comum: ak-hwavatar.miniworldgame.com/avatar/<head_id>.png
    return f"http://ak-hwavatar.miniworldgame.com/avatar/{hid}.png"

# ---------------- eventos ----------------
@bot.event
async def on_ready():
    print(f'✅ Bot online como {bot.user}')

# ==================================================================
# MÓDULO 1: SALAS
# ==================================================================
@bot.group(name='rooms', invoke_without_command=True, help='Comandos de salas: all, map <id>')
async def rooms(ctx):
    embed = discord.Embed(
        title="🏠 Comandos de Salas",
        description="Use `!rooms all` ou `!rooms map <map_type>`",
        color=discord.Color.blue()
    )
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
        title=f"🏠 Salas abertas ({data.get('count', len(lista))})",
        color=discord.Color.green()
    )
    if not lista:
        embed.description = "Nenhuma sala aberta agora."
    else:
        for s in lista[:10]:
            if not isinstance(s, dict):
                continue
            embed.add_field(
                name=str(s.get('room_name') or 'Sem nome'),
                value=(
                    f"Dono: **{s.get('uname', '?')}** (`{s.get('uin', '?')}`)\n"
                    f"Jogadores: **{s.get('cur_count', '?')}/{s.get('max_count', '?')}**\n"
                    f"Mapa: `{s.get('map_type', '?')}` | IP: `{s.get('room_ip', '?')}`"
                ),
                inline=False
            )
        if len(lista) > 10:
            embed.set_footer(text=f"Mostrando 10 de {len(lista)}. Use !raw /todas para ver tudo.")
    await ctx.send(embed=embed)

@rooms.command(name='map', help='Lista salas de um mapa (worker /mapa?map_type=).')
async def rooms_map(ctx, map_type: str):
    await ctx.send(f"🔍 Buscando salas do mapa `{map_type}`...")
    data, erro = get_worker("/mapa", {"map_type": map_type})
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("roomlist") or []
    embed = discord.Embed(
        title=f"🗺️ Salas do mapa {map_type} ({data.get('count', len(lista))})",
        color=discord.Color.green()
    )
    if not lista:
        embed.description = str(data.get("aviso") or "Nenhuma sala encontrada.")
    else:
        for s in lista[:10]:
            if not isinstance(s, dict):
                continue
            embed.add_field(
                name=str(s.get('room_name') or 'Sem nome'),
                value=(
                    f"Dono: **{s.get('uname', '?')}** (`{s.get('uin', '?')}`)\n"
                    f"Jogadores: **{s.get('cur_count', '?')}/{s.get('max_count', '?')}**\n"
                    f"IP: `{s.get('room_ip', '?')}` | Porta: `{s.get('room_port', '?')}`"
                ),
                inline=False
            )
    await ctx.send(embed=embed)

# ==================================================================
# MÓDULO 2: PERFIL (todas as infos + tentativa de imagem)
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
        title=f"👤 {data.get('nick', 'Desconhecido')}",
        description=str(data.get("mood") or "Sem status"),
        color=discord.Color.blue()
    )

    # tenta imagem
    url_img = url_avatar(data.get('head_id'), data.get('uin'))
    if url_img:
        embed.set_thumbnail(url=url_img)

    # campos principais
    embed.add_field(name="UID", value=f"`{data.get('uin')}`", inline=True)
    embed.add_field(name="Gênero", value=genero, inline=True)
    embed.add_field(name="País", value=str(data.get('country', '?')), inline=True)
    embed.add_field(name="Idioma", value=str(data.get('lang', '?')), inline=True)
    embed.add_field(name="Mostrar país", value=str(data.get('show_country', '?')), inline=True)
    embed.add_field(name="VIP", value=f"Nível {data.get('vip_level', 0)}", inline=True)
    embed.add_field(name="Popularidade", value=str(data.get('popularity', '?')), inline=True)
    embed.add_field(name="Permissão", value=str(data.get('permission', '?')), inline=True)
    embed.add_field(name="Modelo", value=str(data.get('model', '?')), inline=True)
    embed.add_field(name="Skin ID", value=str(data.get('skin_id', '?')), inline=True)
    embed.add_field(name="Head ID", value=str(data.get('head_id', '?')), inline=True)
    embed.add_field(name="Head Frame", value=str(data.get('head_frame_id', '?')), inline=True)
    embed.add_field(name="Mood Icon", value=str(data.get('mood_icon', '?')), inline=True)
    embed.add_field(name="Device ID", value=f"`{data.get('device_id', '?')}`", inline=False)
    embed.add_field(name="Criado em", value=str(data.get('create_time', '?')), inline=True)
    embed.add_field(name="Custom Skin", value=str(data.get('custom_skin_time', '?')), inline=True)
    embed.set_footer(text=f"ret={data.get('ret', '?')} | avatar: {url_img or 'sem URL'}")

    await ctx.send(embed=embed)

    # JSON cru completo (não perde nada)
    for b in bloco_seguro(fmt_json(data, 8000), "json", 4):
        await ctx.send(b)

# ==================================================================
# MÓDULO 3: GRUPOS
# ==================================================================
@bot.command(name='groups', help='Grupos da conta configurada (worker /grupos).')
async def groups(ctx):
    await ctx.send("🔍 Buscando grupos...")
    data, erro = get_worker("/grupos")
    if data is None:
        return await enviar_erro(ctx, erro)
    lista = data.get("data") or []
    embed = discord.Embed(
        title=f"👥 Grupos ({data.get('count', len(lista))})",
        color=discord.Color.purple()
    )
    if not lista:
        embed.description = "Nenhum grupo encontrado."
    else:
        for g in lista[:5]:
            if not isinstance(g, dict):
                continue
            nome = g.get('group_name') or g.get('name') or 'Sem nome'
            gid = g.get('group_id') or g.get('id') or '?'
            membros = g.get('members_num') or g.get('member_count') or '?'
            dono = g.get('owner_uin') or g.get('owner') or '?'
            embed.add_field(
                name=str(nome),
                value=f"ID: `{gid}`\nMembros: {membros}\nDono: `{dono}`",
                inline=False
            )
    setting = data.get("setting") or {}
    if setting:
        embed.add_field(name="Setting", value=f"```json\n{fmt_json(setting, 900)}\n```", inline=False)
    embed.set_footer(text=f"ret={data.get('ret', '?')}")
    await ctx.send(embed=embed)

# ==================================================================
# MÓDULO 4: ESTADO E AÇÕES (com duração de kick)
# ==================================================================
@bot.command(name='status', help='Em qual sala o jogador está (worker /rpc/estado).')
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
        embed.add_field(name="Nick", value=str(data.get('nick') or '?'), inline=True)
        embed.add_field(name="Sala", value=str(sala.get('roomname', '?')), inline=True)
        embed.add_field(name="Room ID", value=str(sala.get('roomID', '?')), inline=True)
        embed.add_field(name="Jogadores", value=f"{sala.get('curPlayerNum', '?')}/{sala.get('maxPlayerNum', '?')}", inline=True)
        embed.add_field(name="Host?", value="Sim" if sala.get('isHost') else "Não", inline=True)
        embed.add_field(name="Host Type", value=str(sala.get('hostType', '?')), inline=True)
        embed.add_field(name="Room Type", value=str(sala.get('roomtype', '?')), inline=True)
        embed.add_field(name="Room Label", value=str(sala.get('roomlabel', '?')), inline=True)
        embed.add_field(name="Team Mode", value=str(sala.get('teamMode', '?')), inline=True)
        embed.set_footer(text=f"code={data.get('code', '?')}")
        await ctx.send(embed=embed)
        for b in bloco_seguro(fmt_json(data.get('statusinfo'), 4000), "json", 3):
            await ctx.send(b)
    else:
        embed = discord.Embed(title="🔴 Fora de sala", color=discord.Color.red())
        embed.add_field(name="Nick", value=str(data.get('nick') or '?'), inline=True)
        embed.add_field(name="emJogo", value=str(data.get('emJogo', '?')), inline=True)
        embed.set_footer(text=f"code={data.get('code', '?')}")
        await ctx.send(embed=embed)

@bot.command(name='kick', help='Kicka um jogador. Uso: !kick <uid> [duração: 20m, 1h, 20d]')
async def kick(ctx, uid: str, duracao: str = "0"):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    await ctx.send(f"👢 Enviando kick para `{uid}` (duração: {fmt_duracao(seg)})...")
    data, erro = get_worker("/rpc/kick", {"alvo": uid, "corpo": seg}, timeout=45)
    if data is None:
        return await enviar_erro(ctx, erro)

    antes = sala_ou_none(data.get('antes'))
    depois = sala_ou_none(data.get('depois'))

    embed = discord.Embed(title="👢 Resultado do Kick", color=discord.Color.red())
    embed.add_field(name="Enviado", value=f"```json\n{fmt_json(data.get('enviado'), 500)}\n```", inline=False)
    embed.add_field(name="Duração", value=fmt_duracao(seg), inline=True)
    embed.add_field(name="Mudou?", value="Sim" if data.get('mudou') else "Não", inline=True)
    embed.add_field(name="Antes", value=f"Em sala: {antes.get('roomname')}" if antes else "Fora (ou parse falhou)", inline=True)
    embed.add_field(name="Depois", value=f"Em sala: {depois.get('roomname')}" if depois else "Fora", inline=True)
    embed.add_field(name="Resposta crua", value=f"```json\n{fmt_json(data.get('resposta'), 900)}\n```", inline=False)
    await ctx.send(embed=embed)

@bot.command(name='kickloop', help='Repete kick N vezes. Uso: !kickloop <uid> [vezes] [duração]')
async def kickloop(ctx, uid: str, times: int = 5, duracao: str = "0"):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    times = max(1, min(times, 30))
    await ctx.send(f"🔄 Loop de kick em `{uid}` por {times}x (duração: {fmt_duracao(seg)})...")
    # o worker /rpc/loop não aceita 'corpo' hoje; usamos /rpc/rota em loop aqui
    # para respeitar a duração, chamamos /rpc/rota repetidamente do bot
    rodadas = []
    saiu = False
    saiu_em = None
    sala_ini = None
    try:
        ini = get_worker("/rpc/estado", {"uin": uid})
        if ini[0]:
            sala_ini = sala_ou_none(ini[0].get("sala"))
        for i in range(1, times + 1):
            r, er = get_worker("/rpc/rota", {"rota": "gm.kick", "alvo": uid, "corpo": seg}, timeout=45)
            if r is None:
                rodadas.append({"n": i, "erro": er})
                break
            rodadas.append({"n": i, "resposta": r.get("resposta"), "enviado": r.get("enviado")})
            est = get_worker("/rpc/estado", {"uin": uid})
            atual = sala_ou_none(est[0].get("sala")) if est[0] else None
            if sala_ini and not atual and saiu_em is None:
                saiu_em = i
                saiu = True
                break
            if i < times:
                import time
                time.sleep(1)
    except Exception as e:
        return await enviar_erro(ctx, str(e))

    embed = discord.Embed(title="🔄 Loop finalizado", color=discord.Color.orange())
    embed.add_field(name="Alvo", value=str(uid), inline=True)
    embed.add_field(name="Duração", value=fmt_duracao(seg), inline=True)
    embed.add_field(name="Rodadas", value=str(len(rodadas)), inline=True)
    embed.add_field(name="Saiu?", value="Sim" if saiu else "Não", inline=True)
    embed.add_field(name="Saiu em", value=str(saiu_em if saiu_em is not None else '?'), inline=True)
    embed.add_field(name="Sala inicial", value=str(sala_ini.get('roomname')) if sala_ini else "Fora", inline=True)

    if rodadas:
        resumo = "\n".join(
            f"#{r.get('n')}: {'erro ' + str(r.get('erro')) if r.get('erro') else 'ok'}"
            for r in rodadas[:15]
        )
        embed.add_field(name="Rodadas (resumo)", value=f"```{resumo}```", inline=False)

    await ctx.send(embed=embed)
    for b in bloco_seguro(fmt_json({"rodadas": rodadas, "saiu": saiu, "saiuEm": saiu_em}, 8000), "json", 4):
        await ctx.send(b)

@bot.command(name='route', help='Envia uma rota crua. Uso: !route <rota> <uid> [duração]')
async def route(ctx, route_name: str, uid: str, duracao: str = "0"):
    try:
        uid = normalizar_uid(uid)
        seg = parse_duracao(duracao)
    except ValueError as e:
        return await enviar_erro(ctx, e)
    await ctx.send(f"📡 Enviando rota `{route_name}` para `{uid}` (corpo: {fmt_duracao(seg)})...")
    data, erro = get_worker("/rpc/rota", {"rota": route_name, "alvo": uid, "corpo": seg}, timeout=45)
    if data is None:
        return await enviar_erro(ctx, erro)
    embed = discord.Embed(title="📡 Resposta da rota", color=discord.Color.blurple())
    embed.add_field(name="Enviado", value=f"```json\n{fmt_json(data.get('enviado'), 500)}\n```", inline=False)
    embed.add_field(name="Resposta", value=f"```json\n{fmt_json(data.get('resposta'), 1500)}\n```", inline=False)
    await ctx.send(embed=embed)

# ==================================================================
# MÓDULO 5: RAW
# ==================================================================
@bot.command(name='raw', help='Mostra o JSON cru de uma rota do worker. Uso: !raw /todas ou !raw /perfil?uin=123')
async def raw(ctx, *, caminho: str):
    if not caminho.startswith("/"):
        caminho = "/" + caminho
    await ctx.send(f"📦 GET `{WORKER_URL}{caminho}` ...")
    try:
        r = requests.get(f"{WORKER_URL}{caminho}", timeout=35)
    except Exception as e:
        return await enviar_erro(ctx, str(e))
    if r.status_code >= 400:
        await ctx.send(f"⚠️ HTTP {r.status_code}")
    texto = r.text or "(vazio)"
    for b in bloco_seguro(texto, "json", 5):
        await ctx.send(b)

# ==================================================================
# MÓDULO 6: IA (GROQ)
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
    embed.add_field(name="🏠 Salas", value="`!rooms all` (/todas)\n`!rooms map <id>` (/mapa)", inline=False)
    embed.add_field(name="👤 Perfil", value="`!profile <uid>` (/perfil) — mostra tudo + tenta avatar", inline=False)
    embed.add_field(name="👥 Grupos", value="`!groups` (/grupos)", inline=False)
    embed.add_field(name="🎮 Estado", value="`!status <uid>` (/rpc/estado)", inline=False)
    embed.add_field(
        name="👢 Ações",
        value="`!kick <uid> [20m|1h|20d]` (/rpc/kick com duração)\n`!kickloop <uid> [vezes] [20m|1h|20d]`",
        inline=False
    )
    embed.add_field(name="📡 Rota crua", value="`!route <rota> <uid> [duração]` (/rpc/rota)", inline=False)
    embed.add_field(name="📦 Raw", value="`!raw /todas` — JSON cru de qualquer rota", inline=False)
    embed.add_field(name="🤖 IA", value="`!code <pedido>` (Groq)", inline=False)
    embed.set_footer(text="Durações: 30s, 20m, 1h, 20d. Sem sufixo = segundos. Sempre adicione '1' antes do UID.")
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)