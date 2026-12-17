import logging

import discord
from discord import app_commands
from discord.ext import commands
from google.genai import types

from bot.IA.aiActions import ask_gemini, execute_action
from bot.IA.memory import ConversationMemory

log = logging.getLogger(__name__)


class Assistant(commands.Cog):
    """Answers when the bot is mentioned (or in DMs), with Gemini, and remembers each channel's conversation."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.memory = ConversationMemory()

    def _music_state(self, guild: discord.Guild | None) -> str:
        music_cog = self.bot.get_cog("Music")
        return music_cog.state_summary(guild) if music_cog else "Music is not available."

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or self.bot.user is None:
            return
        if self.bot.user not in message.mentions and not isinstance(message.channel, discord.DMChannel):
            return
        content = (
            message.content
            .replace(f"<@{self.bot.user.id}>", "")
            .replace(f"<@!{self.bot.user.id}>", "")
            .strip()
        )
        if not content:
            return

        channel_id = message.channel.id
        question = types.Content(role="user", parts=[types.Part(text=f"{message.author.display_name}: {content}")])

        async with message.channel.typing():
            try:
                response = await ask_gemini(
                    self.memory.history(channel_id) + [question], self._music_state(message.guild)
                )
            except Exception:
                log.exception("Gemini request failed")
                await message.channel.send("❌ Ma najjamtech nkalem Gemini tawa, 3awed ba3d chwaya.")
                return

            answer = response.candidates[0].content if response.candidates else None
            parts = (answer.parts or []) if answer else []
            calls = [p.function_call for p in parts if getattr(p, "function_call", None)]
            text_reply = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))

            if not calls:
                reply = text_reply[:2000] if text_reply else "Mmmmmmmm ma3endich fekra"
                await message.channel.send(reply)
                if text_reply:
                    self.memory.add(channel_id, [question, answer])
                return

            results = []
            for call in calls:
                try:
                    result = await execute_action(self.bot, call.name, dict(call.args or {}), message)
                except Exception:
                    log.exception("Action %s failed", call.name)
                    result = "❌ Something went wrong."
                results.append(result)

            reply = "\n".join(([text_reply] if text_reply else []) + results)[:2000]
            await message.channel.send(reply)

            # Keep the call, what it did and what the bot said, so follow-up questions make sense.
            outcome = types.Content(role="user", parts=[
                types.Part(function_response=types.FunctionResponse(
                    id=call.id, name=call.name, response={"result": result},
                ))
                for call, result in zip(calls, results)
            ])
            said = types.Content(role="model", parts=[types.Part(text=reply)])
            self.memory.add(channel_id, [question, answer, outcome, said])

    @app_commands.command(name="forget", description="Make the bot forget the conversation in this channel.")
    async def forget(self, interaction: discord.Interaction):
        forgotten = self.memory.forget(interaction.channel_id)
        await interaction.response.send_message("🧽 Done, I forgot our conversation here." if forgotten else "🧽 I had nothing to forget here.")


async def setup(bot: commands.Bot):
    await bot.add_cog(Assistant(bot))
