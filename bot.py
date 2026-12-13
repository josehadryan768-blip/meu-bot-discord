import discord
from discord.ext import commands
import requests
import os
from groq import Groq

# --- CONFIGURAÇÕES (lidas do Railway) ---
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

# --- COMANDO: CONSULTAR PERFIL ---
@bot.command(name='perfil')
async def perfil(ctx, uid: str):
    await ctx.send(f"🔍 Consultando UID `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/perfil?uin={uid}", timeout=15)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Erro: {data['erro']}")
            return
        embed = discord.Embed(
            title=f"{data.get('nick')} (UID: {data.get('uin')})",
            description=data.get('mood', 'Sem status'),
            color=discord.Color.green()
        )
        embed.add_field(name="País", value=data.get('country', '?'))
        embed.add_field(name="Level", value=str(data.get('level', '?')))
        if data.get('avatar_url'):
            embed.set_thumbnail(url=data['avatar_url'])
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Falha na consulta: {e}")

# --- COMANDO: ESCREVER CÓDIGO COM GROQ ---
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

# --- COMANDO: CONSULTAR ESTADO NA SALA ---
@bot.command(name='estado')
async def estado(ctx, uid: str):
    await ctx.send(f"🎮 Verificando estado de `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/estado?uin={uid}", timeout=15)
        data = res.json()
        if data.get("emJogo"):
            sala = data.get("sala", {})
            embed = discord.Embed(title="🟢 Em Jogo", color=discord.Color.green())
            embed.add_field(name="Sala", value=sala.get('roomname', '?'))
            embed.add_field(name="Jogadores", value=f"{sala.get('curPlayerNum')}/{sala.get('maxPlayerNum')}")
            await ctx.send(embed=embed)
        else:
            await ctx.send("🔴 Fora de sala.")
    except Exception as e:
        await ctx.send(f"❌ Erro: {e}")

# --- COMANDO: AJUDA ---
@bot.command(name='ajuda')
async def ajuda(ctx):
    embed = discord.Embed(title="📋 Comandos do Bot", color=discord.Color.blue())
    embed.add_field(name="!perfil <uid>", value="Consulta o perfil de um jogador", inline=False)
    embed.add_field(name="!estado <uid>", value="Verifica em que sala o jogador está", inline=False)
    embed.add_field(name="!codigo <pedido>", value="Gera código Python usando Groq", inline=False)
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)