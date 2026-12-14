import os
import logging
import discord
import wavelink
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

from bot.IA.aiActions import ask_gemini, execute_action  # noqa: E402  (needs env loaded first)

TOKEN = os.getenv("DISCORD_TOKEN")
LAVALINK_HOST = os.getenv("LAVALINK_HOST", "localhost")
LAVALINK_PORT = int(os.getenv("LAVALINK_PORT", "2333"))
LAVALINK_PASSWORD = os.getenv("LAVALINK_PASSWORD")


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)


class MusicBot(commands.Bot):

    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True
        super().__init__(
            command_prefix="!",
            intents=intents,
        )

    async def setup_hook(self):
        node = wavelink.Node(
            uri=f"http://{LAVALINK_HOST}:{LAVALINK_PORT}",
            password=LAVALINK_PASSWORD,
        )

        await wavelink.Pool.connect(
            nodes=[node],
            client=self,
            cache_capacity=100,
        )

        await self.load_extension("bot.cogs.music")
        await self.load_extension("bot.cogs.welcome")
        await self.tree.sync()

        logging.info("Slash commands synchronized.")

    async def on_ready(self):
        logging.info(
            "Logged in as %s (%s)",
            self.user,
            self.user.id,
        )
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return
        await self.process_commands(message)

        if self.user not in message.mentions and not isinstance(message.channel, discord.DMChannel):
            return
        content = (
            message.content
            .replace(f"<@{self.user.id}>", "")
            .replace(f"<@!{self.user.id}>", "")
            .strip()
        )
        if not content:
            return

        async with message.channel.typing():
            try:
                response = await ask_gemini(content)
            except Exception:
                logging.exception("Gemini request failed")
                await message.channel.send("❌ Ma najjamtech nkalem Gemini tawa, 3awed ba3d chwaya.")
                return

            function_call = None
            text_reply = None
            if response.candidates and response.candidates[0].content:
                for p in response.candidates[0].content.parts or []:
                    if getattr(p, "function_call", None):
                        function_call = p.function_call
                    elif getattr(p, "text", None):
                        text_reply = p.text

            if function_call:
                try:
                    result = await execute_action(
                        self, function_call.name, dict(function_call.args or {}), message
                    )
                except Exception:
                    logging.exception("Action %s failed", function_call.name)
                    result = "❌ Something went wrong."
                await message.channel.send(result)
            elif text_reply:
                await message.channel.send(text_reply[:2000])
            else:
                await message.channel.send("Mmmmmmmm ma3endich fekra")


bot = MusicBot()


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is not set.")
    bot.run(TOKEN, log_handler=None)