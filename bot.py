import discord
from discord.ext import commands
import requests
import os
import json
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
    """Adiciona o '1' na frente se o UID tiver 9 dígitos."""
    uid = uid.strip()
    if len(uid) == 9 and not uid.startswith("1"):
        return "1" + uid
    return uid

def get_worker(path: str, params: dict = None, timeout: int = 25):
    """GET no worker. Devolve (dados, erro)."""
    try:
        r = requests.get(f"{WORKER_URL}{path}", params=params or {}, timeout=timeout)
        data = r.json()
        if isinstance(data, dict) and data.get("erro"):
            return data, data["erro"]
        return data, None
    except Exception as e:
        return None, str(e)

def fmt_json(obj, limite=1000):
    """Formata JSON bonito e corta se passar do limite."""
    try:
        s = json.dumps(obj, indent=2, ensure_ascii=False)
    except Exception:
        s = str(obj)
    return s if len(s) <= limite else s[:limite] + "\n... (cortado)"

async def enviar_erro(ctx, msg):
    e = discord.Embed(title="❌ Erro", description=str(msg)[:2000], color=discord.Color.red())
    await ctx.send(embed=e)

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
    embed.add_field(name="!rooms all", value="Lista todas as salas abertas (rota /todas)", inline=False)
    embed.add_field(name="!rooms map <id>", value="Lista salas de um mapa (rota /mapa)", inline=False)
    await ctx.send(embed=embed)

@rooms.command(name='all', help='Lista todas as salas abertas (worker /todas).')
async def rooms_all(ctx):
    await ctx.send("🔍 Buscando todas as salas...")
    data, erro = get_worker("/todas")
    if erro:
        return await enviar_erro(ctx, erro)
    lista = data.get("list", [])
    embed = discord.Embed(
        title=f"🏠 Salas abertas ({data.get('count', len(lista))})",
        color=discord.Color.green()
    )
    if not lista:
        embed.description = "Nenhuma sala aberta agora."
    else:
        for s in lista[:10]:
            embed.add_field(
                name=s.get('room_name', 'Sem nome'),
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
    if erro and not data.get("roomlist"):
        return await enviar_erro(ctx, erro)
    lista = data.get("roomlist", [])
    embed = discord.Embed(
        title=f"🗺️ Salas do mapa {map_type} ({data.get('count', len(lista))})",
        color=discord.Color.green()
    )
    if not lista:
        embed.description = data.get("aviso", "Nenhuma sala encontrada.")
    else:
        for s in lista[:10]:
            embed.add_field(
                name=s.get('room_name', 'Sem nome'),
                value=(
                    f"Dono: **{s.get('uname', '?')}** (`{s.get('uin', '?')}`)\n"
                    f"Jogadores: **{s.get('cur_count', '?')}/{s.get('max_count', '?')}**\n"
                    f"IP: `{s.get('room_ip', '?')}` | Porta: `{s.get('room_port', '?')}`"
                ),
                inline=False
            )
    await ctx.send(embed=embed)

# ==================================================================
# MÓDULO 2: PERFIL
# ==================================================================
@bot.command(name='profile', help='Perfil de um jogador (worker /perfil?uin=).')
async def profile(ctx, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"🔍 Buscando perfil de `{uid}`...")
    data, erro = get_worker("/perfil", {"uin": uid})
    if erro:
        return await enviar_erro(ctx, erro)
    genero = {1: "Masculino", 2: "Feminino"}.get(data.get('gender'), "Outro")
    embed = discord.Embed(
        title=f"👤 {data.get('nick', 'Desconhecido')}",
        description=data.get("mood", "Sem status"),
        color=discord.Color.blue()
    )
    embed.add_field(name="UID", value=f"`{data.get('uin')}`", inline=True)
    embed.add_field(name="Gênero", value=genero, inline=True)
    embed.add_field(name="País", value=data.get('country', '?'), inline=True)
    embed.add_field(name="VIP", value=f"Nível {data.get('vip_level', 0)}", inline=True)
    embed.add_field(name="Popularidade", value=str(data.get('popularity', '?')), inline=True)
    embed.add_field(name="Permissão", value=str(data.get('permission', '?')), inline=True)
    embed.add_field(name="Modelo", value=str(data.get('model', '?')), inline=True)
    embed.add_field(name="Skin ID", value=str(data.get('skin_id', '?')), inline=True)
    embed.add_field(name="Head ID", value=str(data.get('head_id', '?')), inline=True)
    embed.add_field(name="Head Frame", value=str(data.get('head_frame_id', '?')), inline=True)
    embed.add_field(name="Device ID", value=f"`{data.get('device_id', '?')}`", inline=False)
    embed.add_field(name="Criado em", value=str(data.get('create_time', '?')), inline=True)
    embed.set_footer(text=f"ret={data.get('ret', '?')}")
    await ctx.send(embed=embed)

# ==================================================================
# MÓDULO 3: GRUPOS
# ==================================================================
@bot.command(name='groups', help='Grupos da conta configurada (worker /grupos).')
async def groups(ctx):
    await ctx.send("🔍 Buscando grupos...")
    data, erro = get_worker("/grupos")
    if erro:
        return await enviar_erro(ctx, erro)
    lista = data.get("data", [])
    embed = discord.Embed(
        title=f"👥 Grupos ({data.get('count', len(lista))})",
        color=discord.Color.purple()
    )
    if not lista:
        embed.description = "Nenhum grupo encontrado."
    else:
        for g in lista[:5]:
            embed.add_field(
                name=g.get('group_name', 'Sem nome'),
                value=(
                    f"ID: `{g.get('group_id', '?')}`\n"
                    f"Membros: {g.get('members_num', '?')}\n"
                    f"Dono: `{g.get('owner_uin', '?')}`"
                ),
                inline=False
            )
    # mostra setting cru também
    setting = data.get("setting") or {}
    if setting:
        embed.add_field(name="Setting", value=f"```json\n{fmt_json(setting, 900)}\n```", inline=False)
    embed.set_footer(text=f"ret={data.get('ret', '?')}")
    await ctx.send(embed=embed)

# ==================================================================
# MÓDULO 4: ESTADO E AÇÕES
# ==================================================================
@bot.command(name='status', help='Em qual sala o jogador está (worker /rpc/estado).')
async def status(ctx, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"🎮 Consultando estado de `{uid}`...")
    data, erro = get_worker("/rpc/estado", {"uin": uid})
    if erro:
        return await enviar_erro(ctx, erro)
    if data.get("emJogo"):
        sala = data.get("sala") or {}
        embed = discord.Embed(title="🟢 Em jogo", color=discord.Color.green())
        embed.add_field(name="Nick", value=str(data.get('nick', '?')), inline=True)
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
        # statusinfo cru
        await ctx.send(f"**statusinfo cru:**\n```json\n{fmt_json(data.get('statusinfo'), 1500)}\n```")
    else:
        embed = discord.Embed(title="🔴 Fora de sala", color=discord.Color.red())
        embed.add_field(name="Nick", value=str(data.get('nick', '?')), inline=True)
        embed.set_footer(text=f"code={data.get('code', '?')}")
        await ctx.send(embed=embed)

@bot.command(name='kick', help='Kicka um jogador (worker /rpc/kick?alvo=). Mostra antes/depois.')
async def kick(ctx, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"👢 Enviando kick para `{uid}`...")
    data, erro = get_worker("/rpc/kick", {"alvo": uid}, timeout=35)
    if erro:
        return await enviar_erro(ctx, erro)

    embed = discord.Embed(title="👢 Resultado do Kick", color=discord.Color.red())
    embed.add_field(name="Enviado", value=f"```json\n{fmt_json(data.get('enviado'), 500)}\n```", inline=False)
    embed.add_field(name="Mudou?", value="Sim" if data.get('mudou') else "Não", inline=True)

    antes = data.get('antes')
    depois = data.get('depois')
    embed.add_field(name="Antes", value="Em sala" if antes else "Fora", inline=True)
    embed.add_field(name="Depois", value="Em sala" if depois else "Fora", inline=True)

    if antes:
        embed.add_field(name="Sala (antes)", value=str(antes.get('roomname', '?')), inline=True)
    if depois:
        embed.add_field(name="Sala (depois)", value=str(depois.get('roomname', '?')), inline=True)

    embed.add_field(name="Resposta crua", value=f"```json\n{fmt_json(data.get('resposta'), 900)}\n```", inline=False)
    await ctx.send(embed=embed)

@bot.command(name='kickloop', help='Repete kick N vezes (worker /rpc/loop). Uso: !kickloop <uid> [vezes]')
async def kickloop(ctx, uid: str, times: int = 5):
    uid = normalizar_uid(uid)
    await ctx.send(f"🔄 Iniciando loop de kick em `{uid}` por {times}x...")
    data, erro = get_worker("/rpc/loop", {"alvo": uid, "vezes": times, "intervalo": 1}, timeout=90)
    if erro:
        return await enviar_erro(ctx, erro)

    embed = discord.Embed(title="🔄 Loop finalizado", color=discord.Color.orange())
    embed.add_field(name="Rota", value=str(data.get('rota', '?')), inline=True)
    embed.add_field(name="Alvo", value=str(data.get('alvo', '?')), inline=True)
    embed.add_field(name="Rodadas", value=str(len(data.get('rodadas', []))), inline=True)
    embed.add_field(name="Saiu?", value="Sim" if data.get('saiu') else "Não", inline=True)
    embed.add_field(name="Saiu em", value=str(data.get('saiuEm', '?')), inline=True)
    embed.add_field(name="Sala inicial", value=str((data.get('salaInicial') or {}).get('roomname', '?')), inline=True)

    # resumo das rodadas
    rodadas = data.get('rodadas', [])
    if rodadas:
        resumo = "\n".join(
            f"#{r.get('n')}: sala={'sim' if r.get('sala') else 'não'}"
            for r in rodadas[:15]
        )
        embed.add_field(name="Rodadas (resumo)", value=f"```{resumo}```", inline=False)

    embed.add_field(name="JSON cru", value=f"```json\n{fmt_json(data, 1500)}\n```", inline=False)
    await ctx.send(embed=embed)

@bot.command(name='route', help='Envia uma rota crua (worker /rpc/rota). Uso: !route <rota> <uid>')
async def route(ctx, route_name: str, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"📡 Enviando rota `{route_name}` para `{uid}`...")
    data, erro = get_worker("/rpc/rota", {"rota": route_name, "alvo": uid}, timeout=35)
    if erro:
        return await enviar_erro(ctx, erro)
    embed = discord.Embed(title="📡 Resposta da rota", color=discord.Color.blurple())
    embed.add_field(name="Enviado", value=f"```json\n{fmt_json(data.get('enviado'), 500)}\n```", inline=False)
    embed.add_field(name="Resposta", value=f"```json\n{fmt_json(data.get('resposta'), 1500)}\n```", inline=False)
    await ctx.send(embed=embed)

# ==================================================================
# MÓDULO 5: RAW (ver tudo que o worker devolve)
# ==================================================================
@bot.command(name='raw', help='Mostra o JSON cru de uma rota do worker. Uso: !raw /todas ou !raw /perfil?uin=123')
async def raw(ctx, *, caminho: str):
    if not caminho.startswith("/"):
        caminho = "/" + caminho
    await ctx.send(f"📦 GET `{WORKER_URL}{caminho}` ...")
    try:
        r = requests.get(f"{WORKER_URL}{caminho}", timeout=30)
        texto = r.text
    except Exception as e:
        return await enviar_erro(ctx, str(e))
    # Discord tem limite de 2000 chars por mensagem; manda em blocos
    blocos = [texto[i:i+1900] for i in range(0, len(texto), 1900)] or [""]
    for i, b in enumerate(blocos[:5]):
        await ctx.send(f"```json\n{b}\n```")
    if len(blocos) > 5:
        await ctx.send(f"⚠️ Resposta muito longa ({len(texto)} chars). Mostrando os primeiros 5 blocos.")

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
        generated = completion.choices[0].message.content
        # manda em blocos por causa do limite
        blocos = [generated[i:i+1900] for i in range(0, len(generated), 1900)] or [""]
        for b in blocos[:5]:
            await ctx.send(f"```python\n{b}\n```")
    except Exception as e:
        await enviar_erro(ctx, f"Groq: {e}")

# ==================================================================
# AJUDA
# ==================================================================
@bot.command(name='help', help='Mostra todos os comandos.')
async def help_cmd(ctx):
    embed = discord.Embed(title="📋 Comandos do Bot", color=discord.Color.gold())
    embed.add_field(
        name="🏠 Salas",
        value="`!rooms all` — todas as salas (/todas)\n`!rooms map <id>` — salas de um mapa (/mapa)",
        inline=False
    )
    embed.add_field(name="👤 Perfil", value="`!profile <uid>` — perfil (/perfil)", inline=False)
    embed.add_field(name="👥 Grupos", value="`!groups` — grupos (/grupos)", inline=False)
    embed.add_field(name="🎮 Estado", value="`!status <uid>` — em qual sala está (/rpc/estado)", inline=False)
    embed.add_field(
        name="👢 Ações",
        value="`!kick <uid>` — kick único (/rpc/kick)\n`!kickloop <uid> [vezes]` — kick repetido (/rpc/loop)",
        inline=False
    )
    embed.add_field(name="📡 Rota crua", value="`!route <rota> <uid>` — envia rota (/rpc/rota)", inline=False)
    embed.add_field(name="📦 Raw", value="`!raw /todas` — JSON cru de qualquer rota do worker", inline=False)
    embed.add_field(name="🤖 IA", value="`!code <pedido>` — gera código (Groq)", inline=False)
    embed.set_footer(text="⚠️ Sempre adicione um '1' antes do UID (ex.: 1338660860).")
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)