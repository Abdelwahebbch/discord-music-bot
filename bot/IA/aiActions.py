import os

import discord
from discord.ext import commands
from google import genai
from google.genai import types

from bot.IA.Tools import TOOLS, SYSTEM_INSTRUCTION

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

_gemini: genai.Client | None = None


def get_gemini() -> genai.Client:
    # Created lazily so the API key is read after load_dotenv() has run.
    global _gemini
    if _gemini is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set.")
        _gemini = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(api_version="v1beta"),
        )
    return _gemini


async def ask_gemini(prompt: str):
    return await get_gemini().aio.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(function_declarations=TOOLS)],
            system_instruction=SYSTEM_INSTRUCTION,
        ),
    )


async def execute_action(b: commands.Bot, name: str, args: dict, message: discord.Message) -> str:
    music_cog = b.get_cog("Music")
    if not music_cog:
        return "❌ Music cog is not loaded."

    guild = message.guild
    # discord.User (DMs) has no .voice attribute, only discord.Member does.
    voice_state = getattr(message.author, "voice", None)
    user_voice = voice_state.channel if voice_state else None

    if name == "play_music":
        query = args.get("query", "")
        return await music_cog.play_track(guild, user_voice, query)

    if name == "skip_music":
        return await music_cog.skip_track(guild)

    if name == "pause_music":
        return await music_cog.pause_track(guild)

    if name == "resume_music":
        return await music_cog.resume_track(guild)

    if name == "stop_music":
        return await music_cog.stop_track(guild)

    if name == "leave_music":
        return await music_cog.leave_channel(guild)

    return "❌ Unknown action."
