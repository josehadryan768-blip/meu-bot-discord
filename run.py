import staypresent
import os

# Mantém o bot acordado no Railway
PUBLIC_URL = os.getenv("RAILWAY_PUBLIC_DOMAIN", "")
if PUBLIC_URL:
    staypresent.cron(f"https://{PUBLIC_URL}", interval=240)

# Inicia o bot
staypresent.run("bot.py")