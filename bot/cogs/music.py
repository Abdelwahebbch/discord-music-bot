import logging

import discord
import wavelink
from discord import app_commands
from discord.ext import commands

log = logging.getLogger(__name__)


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @staticmethod
    def _player(guild: discord.Guild | None) -> wavelink.Player | None:
        if guild and isinstance(guild.voice_client, wavelink.Player):
            return guild.voice_client
        return None

    async def get_player(
            self,
            guild: discord.Guild | None,
            voice_channel: discord.VoiceChannel | discord.StageChannel | None,
    ) -> tuple[wavelink.Player | None, str | None]:
        """
        Retrieves or creates a Wavelink player for a given guild and channel.
        Returns a tuple of (Player, error_message).
        """
        if not guild:
            return None, "❌ Commands must be used within a server."

        if not voice_channel:
            return None, "❌ You must join a voice channel first."

        player = self._player(guild)

        if player is None:
            try:
                player = await voice_channel.connect(cls=wavelink.Player, self_deaf=True)
            except Exception:
                log.exception("Failed to connect to voice channel %s", voice_channel.id)
                return None, "❌ Could not join your voice channel (is Lavalink running?)."
            # Automatically play the next queued track when the current one ends.
            player.autoplay = wavelink.AutoPlayMode.partial
        elif player.channel != voice_channel:
            return None, "❌ You must be in my current voice channel."

        return player, None

    async def play_track(
            self,
            guild: discord.Guild | None,
            voice_channel: discord.VoiceChannel | discord.StageChannel | None,
            query: str,
    ) -> str:
        if not query:
            return "❌ Tell me what to play."

        player, error = await self.get_player(guild, voice_channel)
        if error or not player:
            return error or "❌ Could not establish voice connection."

        try:
            tracks = await wavelink.Playable.search(query)
        except wavelink.LavalinkLoadException as e:
            log.warning("Lavalink failed to load %r: %s", query, e)
            return "❌ Lavalink couldn't load that track."
        if not tracks:
            return "❌ No results found."

        if isinstance(tracks, wavelink.Playlist):
            added = await player.queue.put_wait(tracks)
            message = f"📃 Added playlist **{tracks.name}** ({added} tracks) to the queue."
        else:
            track = tracks[0]
            await player.queue.put_wait(track)
            message = f"➕ Added to queue: **{track.title}**"

        if not player.playing:
            track = await player.play(player.queue.get())
            return f"▶️ Now playing: **{track.title}**"

        return message

    async def skip_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player or not player.playing:
            return "❌ I'm not playing anything."

        await player.skip(force=True)
        return "⏭️ Skipped."

    async def pause_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player:
            return "❌ I'm not playing anything."

        await player.pause(True)
        return "⏸️ Music paused."

    async def resume_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player:
            return "❌ I'm not playing anything."

        await player.pause(False)
        return "▶️ Music resumed."

    async def stop_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player:
            return "❌ I'm not playing anything."

        player.queue.clear()
        await player.stop()
        return "⏹️ Music stopped and queue cleared."

    async def leave_channel(self, guild: discord.Guild | None) -> str:
        if not guild or guild.voice_client is None:
            return "❌ I'm not in a voice channel."

        await guild.voice_client.disconnect(force=True)
        return "👋 Disconnected."

    # --- EVENTS ---

    @commands.Cog.listener()
    async def on_wavelink_node_ready(self, payload: wavelink.NodeReadyEventPayload):
        log.info("Lavalink node %s ready (resumed=%s)", payload.node.identifier, payload.resumed)

    # --- SLASH COMMANDS ---

    @staticmethod
    def _user_voice(interaction: discord.Interaction):
        voice_state = getattr(interaction.user, "voice", None)
        return voice_state.channel if voice_state else None

    @app_commands.command(name="play", description="Play a song or add it to the queue.")
    @app_commands.describe(query="Song name or URL")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer()
        response = await self.play_track(interaction.guild, self._user_voice(interaction), query)
        await interaction.followup.send(response)

    @app_commands.command(name="skip", description="Skip the current song.")
    async def skip(self, interaction: discord.Interaction):
        response = await self.skip_track(interaction.guild)
        await interaction.response.send_message(response)

    @app_commands.command(name="pause", description="Pause the current song.")
    async def pause(self, interaction: discord.Interaction):
        response = await self.pause_track(interaction.guild)
        await interaction.response.send_message(response)

    @app_commands.command(name="resume", description="Resume the current song.")
    async def resume(self, interaction: discord.Interaction):
        response = await self.resume_track(interaction.guild)
        await interaction.response.send_message(response)

    @app_commands.command(name="stop", description="Stop the music and clear the queue.")
    async def stop(self, interaction: discord.Interaction):
        response = await self.stop_track(interaction.guild)
        await interaction.response.send_message(response)

    @app_commands.command(name="leave", description="Leave the voice channel.")
    async def leave(self, interaction: discord.Interaction):
        response = await self.leave_channel(interaction.guild)
        await interaction.response.send_message(response)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.exception("Slash command error", exc_info=error)
        msg = "❌ Something went wrong."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
