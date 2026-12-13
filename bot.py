import discord
from discord.ext import commands
import requests
import os
from groq import Groq

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
WORKER_URL = os.getenv("WORKER_URL", "https://mini-worldmap.apiminiworld.workers.dev")

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)
groq_client = Groq(api_key=GROQ_KEY)

@bot.event
async def on_ready():
    print(f'✅ Bot online como {bot.user}')

# ==================================================================
# MÓDULO 1: SALAS (Rotas HTTP)
# ==================================================================
@bot.group(name='salas', invoke_without_command=True)
async def salas(ctx):
    embed = discord.Embed(title="🏠 Comandos de Salas", description="Use `!salas <subcomando>`", color=discord.Color.blue())
    embed.add_field(name="!salas todas", value="Lista todas as salas abertas", inline=False)
    embed.add_field(name="!salas mapa <id>", value="Lista salas de um mapa específico", inline=False)
    await ctx.send(embed=embed)

@salas.command(name='todas')
async def salas_todas(ctx):
    await ctx.send("🔍 Buscando todas as salas...")
    try:
        res = requests.get(f"{WORKER_URL}/todas", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Erro: {data['erro']}")
            return
        lista = data.get("list", [])
        if not lista:
            await ctx.send("Nenhuma sala encontrada.")
            return
        embed = discord.Embed(title=f"🏠 Salas Abertas ({len(lista)})", color=discord.Color.green())
        for s in lista[:10]: # Limita a 10 para não floodar
            embed.add_field(name=s.get('room_name', 'Sem nome'), value=f"Dono: {s.get('uname')} | Jogadores: {s.get('cur_count')}/{s.get('max_count')}", inline=False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

@salas.command(name='mapa')
async def salas_mapa(ctx, map_type: str):
    await ctx.send(f"🔍 Buscando salas do mapa `{map_type}`...")
    try:
        res = requests.get(f"{WORKER_URL}/mapa?map_type={map_type}", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Erro: {data['erro']}")
            return
        lista = data.get("roomlist", [])
        if not lista:
            await ctx.send(data.get("aviso", "Nenhuma sala encontrada."))
            return
        embed = discord.Embed(title=f"🗺️ Salas do Mapa ({len(lista)})", color=discord.Color.green())
        for s in lista[:10]:
            embed.add_field(name=s.get('room_name', 'Sem nome'), value=f"Dono: {s.get('uname')} | Jogadores: {s.get('cur_count')}/{s.get('max_count')}", inline=False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

# ==================================================================
# MÓDULO 2: PERFIL (Rotas HTTP)
# ==================================================================
@bot.group(name='perfil', invoke_without_command=True)
async def perfil(ctx):
    await ctx.send("Use `!perfil ver <uid>` para consultar um jogador.")

@perfil.command(name='ver')
async def perfil_ver(ctx, uid: str):
    await ctx.send(f"🔍 Consultando perfil de `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/perfil?uin={uid}", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Erro: {data['erro']}")
            return
        
        embed = discord.Embed(title=f"👤 {data.get('nick', 'Desconhecido')}", description=f"**UID:** `{data.get('uin')}`\n**Status:** {data.get('mood', 'Sem status')}", color=discord.Color.blue())
        if data.get('avatar_url'):
            embed.set_thumbnail(url=data['avatar_url'])
        
        embed.add_field(name="Gênero", value="Masculino" if data.get('gender') == 1 else "Feminino" if data.get('gender') == 2 else "Outro", inline=True)
        embed.add_field(name="País", value=data.get('country', '?'), inline=True)
        embed.add_field(name="Level", value=str(data.get('level', '?')), inline=True)
        embed.add_field(name="VIP", value=f"Nível {data.get('vip_level', 0)}", inline=True)
        embed.add_field(name="Device", value=f"`{data.get('device_id', '?')}`", inline=True)
        
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

# ==================================================================
# MÓDULO 3: GRUPOS (Rotas HTTP)
# ==================================================================
@bot.command(name='grupos')
async def grupos(ctx):
    await ctx.send("🔍 Buscando seus grupos...")
    try:
        res = requests.get(f"{WORKER_URL}/grupos", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Erro: {data['erro']}")
            return
        lista = data.get("data", [])
        if not lista:
            await ctx.send("Nenhum grupo encontrado.")
            return
        embed = discord.Embed(title=f"👥 Seus Grupos ({len(lista)})", color=discord.Color.purple())
        for g in lista[:5]: # Limita a 5 para não floodar
            embed.add_field(name=g.get('group_name', 'Sem nome'), value=f"ID: {g.get('group_id')} | Membros: {g.get('members_num')}", inline=False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

# ==================================================================
# MÓDULO 4: RPC (Estado, Kick, Loop, Rota)
# ==================================================================
@bot.group(name='rpc', invoke_without_command=True)
async def rpc(ctx):
    embed = discord.Embed(title="⚡ Comandos RPC", description="Ações diretas no servidor do jogo", color=discord.Color.orange())
    embed.add_field(name="!rpc estado <uid>", value="Verifica em que sala o jogador está", inline=False)
    embed.add_field(name="!rpc kick <uid>", value="Expulsa o jogador da sala (1 vez)", inline=False)
    embed.add_field(name="!rpc loop <uid> <vezes>", value="Expulsa repetidamente", inline=False)
    embed.add_field(name="!rpc rota <rota> <uid>", value="Envia um comando manual", inline=False)
    await ctx.send(embed=embed)

@rpc.command(name='estado')
async def rpc_estado(ctx, uid: str):
    await ctx.send(f"🎮 Verificando estado de `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/estado?uin={uid}", timeout=20)
        data = res.json()
        if data.get("emJogo"):
            sala = data.get("sala", {})
            embed = discord.Embed(title="🟢 Em Jogo", color=discord.Color.green())
            embed.add_field(name="Sala", value=sala.get('roomname', '?'))
            embed.add_field(name="Jogadores", value=f"{sala.get('curPlayerNum')}/{sala.get('maxPlayerNum')}")
            embed.add_field(name="Host", value="Sim" if sala.get('isHost') else "Não")
            await ctx.send(embed=embed)
        else:
            await ctx.send("🔴 Fora de sala.")
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

@rpc.command(name='kick')
async def rpc_kick(ctx, uid: str):
    await ctx.send(f"👢 Expulsando `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/kick?alvo={uid}", timeout=25)
        data = res.json()
        embed = discord.Embed(title="👢 Resultado do Kick", color=discord.Color.red())
        embed.add_field(name="Antes", value="Em sala" if data.get('antes') else "Fora")
        embed.add_field(name="Depois", value="Em sala" if data.get('depois') else "Fora")
        embed.add_field(name="Mudou?", value="Sim" if data.get('mudou') else "Não")
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

@rpc.command(name='loop')
async def rpc_loop(ctx, uid: str, vezes: int = 5):
    await ctx.send(f"🔄 Iniciando kick loop em `{uid}` por {vezes} vezes...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/loop?alvo={uid}&vezes={vezes}&intervalo=1", timeout=60)
        data = res.json()
        embed = discord.Embed(title="🔄 Loop Concluído", color=discord.Color.orange())
        embed.add_field(name="Rodadas", value=str(len(data.get('rodadas', []))))
        embed.add_field(name="Saiu?", value="Sim" if data.get('saiu') else "Não")
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

@rpc.command(name='rota')
async def rpc_rota(ctx, rota: str, uid: str):
    await ctx.send(f"📡 Enviando rota `{rota}` para `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/rota?rota={rota}&alvo={uid}", timeout=25)
        data = res.json()
        await ctx.send(f"✅ Resposta:\n```json\n{data.get('resposta', data)}\n```")
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

# ==================================================================
# MÓDULO 5: IA (Groq)
# ==================================================================
@bot.command(name='codigo')
async def codigo(ctx, *, prompt: str):
    await ctx.send(f"🤖 Gerando código para: *{prompt}*...")
    try:
        completion = groq_client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {"role": "system", "content": "Você é um programador especialista. Responda apenas com o código, sem explicações."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.5,
        )
        codigo_gerado = completion.choices[0].message.content
        await ctx.send(f"```python\n{codigo_gerado}\n```")
    except Exception as e:
        await ctx.send(f"❌ Erro no Groq: {e}")

@bot.command(name='ajuda')
async def ajuda(ctx):
    embed = discord.Embed(title="📋 Comandos do Bot", color=discord.Color.gold())
    embed.add_field(name="🏠 Salas", value="`!salas todas`\n`!salas mapa <id>`", inline=False)
    embed.add_field(name="👤 Perfil", value="`!perfil ver <uid>`", inline=False)
    embed.add_field(name="👥 Grupos", value="`!grupos`", inline=False)
    embed.add_field(name="⚡ RPC", value="`!rpc estado <uid>`\n`!rpc kick <uid>`\n`!rpc loop <uid> <vezes>`\n`!rpc rota <rota> <uid>`", inline=False)
    embed.add_field(name="🤖 IA", value="`!codigo <pedido>`", inline=False)
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)