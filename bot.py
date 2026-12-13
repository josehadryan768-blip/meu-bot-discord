import discord
from discord.ext import commands
import requests
import os
import re
from groq import Groq

# --- CONFIGURAÇÕES ---
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
GROQ_KEY = os.getenv("GROQ_API_KEY")
WORKER_URL = os.getenv("WORKER_URL", "https://mini-worldmap.apiminiworld.workers.dev")

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)
groq_client = Groq(api_key=GROQ_KEY)

# --- UTILITÁRIO PARA NORMALIZAR O UID ---
def normalizar_uid(uid: str) -> str:
    """Adiciona o '1' na frente se o UID tiver 9 dígitos."""
    uid = str(uid).strip()
    if len(uid) == 9 and not uid.startswith("1"):
        return "1" + uid
    return uid

@bot.event
async def on_ready():
    print(f'✅ Bot online como {bot.user}')

# ==================================================================
# MÓDULO 1: SALAS (ROTAS HTTP)
# ==================================================================
@bot.group(name='rooms', invoke_without_command=True)
async def rooms(ctx):
    embed = discord.Embed(title="🏠 Room Commands", description="Use `!rooms <subcommand>`", color=discord.Color.blue())
    embed.add_field(name="!rooms all", value="List all open rooms", inline=False)
    embed.add_field(name="!rooms map <id>", value="List rooms in a specific map", inline=False)
    await ctx.send(embed=embed)

@rooms.command(name='all')
async def rooms_all(ctx):
    await ctx.send("🔍 Fetching all rooms...")
    try:
        res = requests.get(f"{WORKER_URL}/todas", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Error: {data['erro']}")
            return
        lista = data.get("list", [])
        if not lista:
            await ctx.send("No rooms found.")
            return
        
        embed = discord.Embed(title=f"🏠 Open Rooms ({len(lista)})", color=discord.Color.green())
        for s in lista[:10]: # Limita a 10 para não floodar
            extra = {}
            try:
                if s.get('extra_data'):
                    import json
                    extra = json.loads(s['extra_data'])
            except:
                pass
            
            info = f"👑 Owner: {s.get('uname', '?')} (UID: {s.get('uin', '?')})\n"
            info += f"👥 Players: {s.get('cur_count', 0)}/{s.get('max_count', 0)}\n"
            info += f"🌐 IP: {s.get('room_ip', '?')}:{s.get('room_port', '?')}\n"
            info += f"🗺️ Map: {s.get('map_name', '?')} (ID: {s.get('map_id', '?')})\n"
            info += f"🎮 Type: {s.get('map_type', '?')} | Label: {s.get('game_label', '?')}\n"
            info += f"🛡️ Proxy: {'Yes' if s.get('use_proxy') == 1 else 'No'} | Ping: {s.get('ping', '?')}ms\n"
            if extra.get('autoTag'):
                info += f"🏷️ Tag: {extra['autoTag']}\n"
            
            embed.add_field(name=f"🎮 {s.get('room_name', 'No name')}", value=info, inline=False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

@rooms.command(name='map')
async def rooms_map(ctx, map_type: str):
    await ctx.send(f"🔍 Fetching rooms for map `{map_type}`...")
    try:
        res = requests.get(f"{WORKER_URL}/mapa?map_type={map_type}", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Error: {data['erro']}")
            return
        lista = data.get("roomlist", [])
        if not lista:
            await ctx.send(data.get("aviso", "No rooms found."))
            return
        
        embed = discord.Embed(title=f"🗺️ Rooms in Map ({len(lista)})", color=discord.Color.green())
        for s in lista[:10]:
            info = f"👑 Owner: {s.get('uname', '?')} (UID: {s.get('uin', '?')})\n"
            info += f"👥 Players: {s.get('cur_count', 0)}/{s.get('max_count', 0)}\n"
            info += f"🌐 IP: {s.get('room_ip', '?')}:{s.get('room_port', '?')}\n"
            info += f"🛡️ Proxy: {'Yes' if s.get('use_proxy') == 1 else 'No'} | Ping: {s.get('ping', '?')}ms"
            
            embed.add_field(name=f"🎮 {s.get('room_name', 'No name')}", value=info, inline=False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

# ==================================================================
# MÓDULO 2: PERFIL (ROTAS HTTP)
# ==================================================================
@bot.command(name='profile')
async def profile(ctx, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"🔍 Fetching profile for `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/perfil?uin={uid}", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Error: {data['erro']}")
            return
        
        # --- TODAS AS INFORMAÇÕES DISPONÍVEIS ---
        embed = discord.Embed(
            title=f"👤 {data.get('nick', 'Unknown')}",
            description=f"**UID:** `{data.get('uin')}`\n**Status:** {data.get('mood', 'No status')}",
            color=discord.Color.blue()
        )
        if data.get('avatar_url'):
            embed.set_thumbnail(url=data['avatar_url'])
        
        # Informações Básicas
        embed.add_field(name="Gender", value="Male" if data.get('gender') == 1 else "Female" if data.get('gender') == 2 else "Other", inline=True)
        embed.add_field(name="Country", value=data.get('country', '?'), inline=True)
        embed.add_field(name="Level", value=str(data.get('level', '?')), inline=True)
        embed.add_field(name="VIP Level", value=str(data.get('vip_level', 0)), inline=True)
        embed.add_field(name="Popularity", value=str(data.get('popularity', '?')), inline=True)
        embed.add_field(name="Show Country", value="Yes" if data.get('show_country') == 1 else "No", inline=True)
        
        # Informações Técnicas
        embed.add_field(name="Head ID", value=str(data.get('head_id', '?')), inline=True)
        embed.add_field(name="Head Frame", value=str(data.get('head_frame_id', '?')), inline=True)
        embed.add_field(name="Model", value=str(data.get('model', '?')), inline=True)
        embed.add_field(name="Skin ID", value=str(data.get('skin_id', '?')), inline=True)
        embed.add_field(name="Device ID", value=f"`{data.get('device_id', '?')}`", inline=True)
        embed.add_field(name="Permission", value=str(data.get('permission', '?')), inline=True)
        
        # Datas
        embed.add_field(name="Account Created", value=str(data.get('create_time', '?')), inline=True)
        embed.add_field(name="Last Skin Change", value=str(data.get('custom_skin_time', '?')), inline=True)
        
        embed.set_footer(text=f"Ret: {data.get('ret', 0)} | Lang: {data.get('lang', '?')}")
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

# ==================================================================
# MÓDULO 3: GRUPOS (ROTAS HTTP)
# ==================================================================
@bot.command(name='groups')
async def groups(ctx):
    await ctx.send("🔍 Fetching your groups...")
    try:
        res = requests.get(f"{WORKER_URL}/grupos", timeout=20)
        data = res.json()
        if data.get("erro"):
            await ctx.send(f"❌ Error: {data['erro']}")
            return
        lista = data.get("data", [])
        if not lista:
            await ctx.send("No groups found.")
            return
        
        embed = discord.Embed(title=f"👥 Your Groups ({len(lista)})", color=discord.Color.purple())
        for g in lista[:5]: # Limita a 5
            info = f"🆔 ID: {g.get('group_id')}\n"
            info += f"👑 Creator: {g.get('creator')}\n"
            info += f"👥 Members: {g.get('members_num')} (Online: {g.get('online_members')})\n"
            info += f"📅 Created: {g.get('create_time')}\n"
            if g.get('members'):
                membros = [str(m.get('uin')) for m in g['members'][:5]]
                info += f"📋 First members: {', '.join(membros)}"
            
            embed.add_field(name=f"👥 {g.get('group_name', 'No name')}", value=info, inline=False)
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

# ==================================================================
# MÓDULO 4: ESTADO E AÇÕES DIRETAS
# ==================================================================
@bot.command(name='status')
async def status(ctx, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"🎮 Checking status for `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/estado?uin={uid}", timeout=20)
        data = res.json()
        
        if data.get("emJogo"):
            sala = data.get("sala", {})
            embed = discord.Embed(title="🟢 In Game", color=discord.Color.green())
            embed.add_field(name="Room", value=sala.get('roomname', '?'))
            embed.add_field(name="Room ID", value=str(sala.get('roomID', '?')))
            embed.add_field(name="Players", value=f"{sala.get('curPlayerNum', 0)}/{sala.get('maxPlayerNum', 0)}")
            embed.add_field(name="Host", value="Yes" if sala.get('isHost') else "No")
            embed.add_field(name="Host Type", value=str(sala.get('hostType', '?')))
            embed.add_field(name="Room Type", value=str(sala.get('roomtype', '?')))
            embed.add_field(name="Room Label", value=str(sala.get('roomlabel', '?')))
            embed.add_field(name="Team Mode", value="Yes" if sala.get('teamMode') else "No")
            embed.set_footer(text=f"Nick: {data.get('nick', '?')} | Code: {data.get('code', '?')}")
            await ctx.send(embed=embed)
        else:
            embed = discord.Embed(title="🔴 Not in a room", description=f"**UID:** `{uid}`", color=discord.Color.red())
            embed.set_footer(text=f"Nick: {data.get('nick', '?')} | Code: {data.get('code', '?')}")
            await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

@bot.command(name='kick')
async def kick(ctx, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"👢 Kicking `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/kick?alvo={uid}", timeout=25)
        data = res.json()
        embed = discord.Embed(title="👢 Kick Result", color=discord.Color.red())
        
        antes = data.get('antes')
        depois = data.get('depois')
        
        embed.add_field(name="Before", value=f"In room: {antes.get('roomname')}" if antes else "Out of room")
        embed.add_field(name="After", value=f"In room: {depois.get('roomname')}" if depois else "Out of room")
        embed.add_field(name="Changed?", value="✅ Yes" if data.get('mudou') else "❌ No")
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

@bot.command(name='kickloop')
async def kickloop(ctx, uid: str, duration: str):
    uid = normalizar_uid(uid)
    duration = duration.lower().replace(" ", "")
    match = re.match(r'^(\d+)([smhd])$', duration)
    
    if not match:
        await ctx.send("❌ Invalid format! Use `!kickloop <uid> <time>`\nExamples: `20s`, `20m`, `20h`, `20d`.")
        return

    valor = int(match.group(1))
    unidade = match.group(2)
    multiplicadores = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}
    
    segundos_totais = valor * multiplicadores[unidade]
    intervalo = 1
    vezes = segundos_totais // intervalo

    if vezes > 30:
        await ctx.send(f"⚠️ Requested time ({duration}) is too long. The Worker limits to 30 rounds (30s). Adjusting to 30 rounds.")
        vezes = 30

    await ctx.send(f"🔄 Starting kick loop on `{uid}` for **{duration}** ({vezes} rounds of 1s)...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/loop?alvo={uid}&vezes={vezes}&intervalo={intervalo}", timeout=60)
        data = res.json()
        
        if data.get("erro"):
            await ctx.send(f"❌ Worker Error: {data['erro']}")
            return
            
        embed = discord.Embed(title="🔄 Loop Finished", color=discord.Color.orange())
        embed.add_field(name="Requested Time", value=duration)
        embed.add_field(name="Rounds Executed", value=str(len(data.get('rodadas', []))))
        embed.add_field(name="Left Room?", value="✅ Yes" if data.get('saiu') else "❌ No")
        await ctx.send(embed=embed)
    except Exception as e:
        await ctx.send(f"❌ Connection Error: {e}")

@bot.command(name='route')
async def route(ctx, route_name: str, uid: str):
    uid = normalizar_uid(uid)
    await ctx.send(f"📡 Sending route `{route_name}` to `{uid}`...")
    try:
        res = requests.get(f"{WORKER_URL}/rpc/rota?rota={route_name}&alvo={uid}", timeout=25)
        data = res.json()
        await ctx.send(f"✅ Response:\n```json\n{data.get('resposta', data)}\n```")
    except Exception as e:
        await ctx.send(f"❌ Error: {e}")

# ==================================================================
# MÓDULO 5: IA (GROQ)
# ==================================================================
@bot.command(name='code')
async def code(ctx, *, prompt: str):
    await ctx.send(f"🤖 Generating code for: *{prompt}*...")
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
        await ctx.send(f"```python\n{generated}\n```")
    except Exception as e:
        await ctx.send(f"❌ Groq Error: {e}")

# ==================================================================
# AJUDA
# ==================================================================
@bot.command(name='help')
async def help_cmd(ctx):
    embed = discord.Embed(title="📋 Bot Commands", color=discord.Color.gold())
    embed.add_field(name="🏠 Rooms", value="`!rooms all`\n`!rooms map <id>`", inline=False)
    embed.add_field(name="👤 Profile", value="`!profile <uid>`", inline=False)
    embed.add_field(name="👥 Groups", value="`!groups`", inline=False)
    embed.add_field(name="🎮 Status", value="`!status <uid>`", inline=False)
    embed.add_field(name="👢 Kick", value="`!kick <uid>`\n`!kickloop <uid> <time>` (ex: 20m, 20d)", inline=False)
    embed.add_field(name="📡 Route", value="`!route <route> <uid>`", inline=False)
    embed.add_field(name="🤖 AI", value="`!code <prompt>`", inline=False)
    embed.set_footer(text="⚠️ Always add a '1' before any UID (e.g., 1338660860).")
    await ctx.send(embed=embed)

bot.run(DISCORD_TOKEN)