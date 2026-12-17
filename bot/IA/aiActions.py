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


async def ask_gemini(contents: list[types.Content], music_state: str):
    return await get_gemini().aio.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            tools=[types.Tool(function_declarations=TOOLS)],
            system_instruction=f"{SYSTEM_INSTRUCTION}\n\nCurrent music state:\n{music_state}",
        ),
    )


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


async def execute_action(b: commands.Bot, name: str, args: dict, message: discord.Message) -> str:
    music_cog = b.get_cog("Music")
    if not music_cog:
        return "❌ Music cog is not loaded."

    guild = message.guild
    # discord.User (DMs) has no .voice attribute, only discord.Member does.
    voice_state = getattr(message.author, "voice", None)
    user_voice = voice_state.channel if voice_state else None

    if name == "play_music":
        return await music_cog.play_track(
            guild, user_voice, args.get("query", ""), home=message.channel, requester=message.author.id
        )

    simple = {
        "skip_music": music_cog.skip_track,
        "pause_music": music_cog.pause_track,
        "resume_music": music_cog.resume_track,
        "stop_music": music_cog.stop_track,
        "leave_music": music_cog.leave_channel,
        "now_playing": music_cog.now_playing,
        "shuffle_queue": music_cog.shuffle_queue,
        "clear_queue": music_cog.clear_queue,
    }
    if name in simple:
        return await simple[name](guild)

    if name == "show_queue":
        return await music_cog.show_queue(guild, _int(args.get("page"), 1))

    if name == "set_volume":
        return await music_cog.set_volume(guild, _int(args.get("level"), -1))

    if name == "set_loop":
        return await music_cog.set_loop(guild, str(args.get("mode", "")).lower() or None)

    if name == "remove_from_queue":
        return await music_cog.remove_track(guild, _int(args.get("position")))

    return "❌ Unknown action."
