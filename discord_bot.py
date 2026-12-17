import os
import discord
from discord import app_commands
import httpx

BOT_TOKEN = os.getenv('BOT_TOKEN', '').strip()
BACKEND_URL = os.getenv('BACKEND_URL', 'http://127.0.0.1:8000').rstrip('/')
DISCORD_GUILD_ID = os.getenv('DISCORD_GUILD_ID', '').strip()
OWNER_DISCORD_ID = os.getenv('OWNER_DISCORD_ID', '').strip()
COLORS = ['red', 'blue', 'green', 'yellow', 'purple', 'white']

class NickBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        if DISCORD_GUILD_ID.isdigit():
            guild = discord.Object(id=int(DISCORD_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            print(f'Discord commands synced to guild {DISCORD_GUILD_ID}')
        else:
            await self.tree.sync()

    async def on_ready(self):
        print(f'Discord bot online: {self.user}')

bot = NickBot()

@bot.tree.command(name='setnick', description='Salva nome e cor do player no backend')
@app_commands.describe(nome='Novo nome do player', cor='Cor permitida do nome')
@app_commands.choices(cor=[app_commands.Choice(name=c, value=c) for c in COLORS])
async def setnick(interaction: discord.Interaction, nome: str, cor: app_commands.Choice[str]):
    if OWNER_DISCORD_ID != str(interaction.user.id):
        await interaction.response.send_message('Você não tem permissão para usar este comando.', ephemeral=True)
        return
    if len(nome.strip()) < 1 or len(nome.strip()) > 32:
        await interaction.response.send_message('O nome deve ter entre 1 e 32 caracteres.', ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True)
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f'{BACKEND_URL}/v1/user/setnick',
                headers={'x-user-id': f'discord-{interaction.user.id}'},
                json={'nickname': nome.strip(), 'color': cor.value},
            )
        if response.status_code >= 400:
            await interaction.followup.send(f'Backend recusou os dados: HTTP {response.status_code}', ephemeral=True)
            return
        await interaction.followup.send(f'Nome salvo: `{nome.strip()}` | cor: `{cor.value}`', ephemeral=True)
    except Exception as exc:
        print(f'setnick error: {exc}')
        await interaction.followup.send('Não consegui conectar ao backend.', ephemeral=True)

def run_bot():
    if not BOT_TOKEN:
        print('BOT_TOKEN não configurado; bot Discord desativado.')
        return
    bot.run(BOT_TOKEN)
