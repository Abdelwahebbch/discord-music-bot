import asyncio
import logging
from typing import Literal

import discord
import wavelink
from discord import app_commands
from discord.ext import commands, tasks

from bot.music.player import (
    LOOP_LABELS,
    LOOP_MODES,
    NEXT_LOOP_MODE,
    MusicPlayer,
    format_duration,
    progress_bar,
    track_line,
)

log = logging.getLogger(__name__)

ALONE_TIMEOUT = 60  # seconds alone in the voice channel before leaving
QUEUE_PAGE_SIZE = 10
MAX_VOLUME = 150
WATCHDOG_SECONDS = 20

LOOP_REPLIES = {
    wavelink.QueueMode.normal: "➡️ Loop is off.",
    wavelink.QueueMode.loop: "🔂 Looping this song.",
    wavelink.QueueMode.loop_all: "🔁 Looping the whole queue.",
}
NOTHING_PLAYING = "❌ I'm not playing anything."
RESTARTED = "⚠️ The music server restarted. I'm reconnecting, try again in a few seconds."


class Music(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._failed_checks = 0
        self._recover_lock = asyncio.Lock()

    async def cog_load(self) -> None:
        self.watchdog.start()

    async def cog_unload(self) -> None:
        self.watchdog.cancel()

    @staticmethod
    def _player(guild: discord.Guild | None) -> MusicPlayer | None:
        if guild and isinstance(guild.voice_client, MusicPlayer):
            return guild.voice_client
        return None

    async def get_player(
            self,
            guild: discord.Guild | None,
            voice_channel: discord.VoiceChannel | discord.StageChannel | None,
            home: discord.abc.Messageable | None = None,
    ) -> tuple[MusicPlayer | None, str | None]:
        """
        Retrieves or creates the player for a given guild and channel.
        Returns a tuple of (Player, error_message).
        """
        if not guild:
            return None, "❌ Commands must be used within a server."

        if not voice_channel:
            return None, "❌ You must join a voice channel first."

        player = self._player(guild)

        if player is None:
            try:
                player = await voice_channel.connect(cls=MusicPlayer, self_deaf=True)
            except Exception:
                log.exception("Failed to connect to voice channel %s", voice_channel.id)
                asyncio.create_task(self.recover_node())
                return None, "❌ Could not join your voice channel (is Lavalink running?)."
            # Automatically play the next queued track when the current one ends.
            player.autoplay = wavelink.AutoPlayMode.partial
        elif player.channel != voice_channel:
            return None, "❌ You must be in my current voice channel."

        if home is not None:
            # The 'Now playing' message and notices go where the music was last asked for.
            player.home = home
        return player, None

    # --- ACTIONS (used by the slash commands, the buttons and the AI) ---

    async def play_track(
            self,
            guild: discord.Guild | None,
            voice_channel: discord.VoiceChannel | discord.StageChannel | None,
            query: str,
            *,
            home: discord.abc.Messageable | None = None,
            requester: int | None = None,
    ) -> str:
        if not query:
            return "❌ Tell me what to play."

        player, error = await self.get_player(guild, voice_channel, home)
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
            if requester:
                for track in tracks:
                    track.extras = {"requester": requester}
            added = await player.queue.put_wait(tracks)
            name = discord.utils.escape_markdown(tracks.name)
            message = f"📃 Added playlist **{name}** ({added} tracks) to the queue."
        else:
            track = tracks[0]
            if requester:
                track.extras = {"requester": requester}
            await player.queue.put_wait(track)
            message = f"➕ Added to queue (#{player.queue.count}): {track_line(track)}"

        if not player.playing:
            try:
                track = await player.play(player.queue.get())
            except wavelink.LavalinkException as e:
                if e.status != 404:
                    raise
                asyncio.create_task(self.recover_node())
                return RESTARTED
            return f"▶️ Starting: {track_line(track)}"

        await player.refresh_controller()
        return message

    async def skip_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player or not player.playing:
            return NOTHING_PLAYING

        skipped = await player.skip(force=True)
        return f"⏭️ Skipped {track_line(skipped, link=False)}." if skipped else "⏭️ Skipped."

    async def pause_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player or not player.playing:
            return NOTHING_PLAYING

        await player.pause(True)
        await player.refresh_controller()
        return "⏸️ Music paused."

    async def resume_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player or not player.playing:
            return NOTHING_PLAYING

        await player.pause(False)
        await player.refresh_controller()
        return "▶️ Music resumed."

    async def stop_track(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player:
            return NOTHING_PLAYING

        player.queue.clear()
        await player.stop()
        await player.close_controller()
        return "⏹️ Music stopped and queue cleared."

    async def leave_channel(self, guild: discord.Guild | None) -> str:
        if not guild or guild.voice_client is None:
            return "❌ I'm not in a voice channel."

        await guild.voice_client.disconnect(force=True)
        return "👋 Disconnected."

    async def show_queue(self, guild: discord.Guild | None, page: int = 1) -> str:
        player = self._player(guild)
        if not player or (not player.current and not player.queue):
            return "📭 The queue is empty."

        lines = []
        if player.current:
            lines.append(f"**Now:** {track_line(player.current)}")

        total = player.queue.count
        if not total:
            lines.append("Nothing after this song.")
            return "\n".join(lines)

        pages = -(-total // QUEUE_PAGE_SIZE)
        page = min(max(1, page), pages)
        start = (page - 1) * QUEUE_PAGE_SIZE
        for index in range(start, min(total, start + QUEUE_PAGE_SIZE)):
            lines.append(f"`{index + 1}.` {track_line(player.queue.peek(index), link=False)}")

        remaining = sum(t.length for t in player.queue if not t.is_stream)
        lines.append(
            f"Page {page}/{pages} · {total} songs · {format_duration(remaining)} · "
            f"Loop: {LOOP_LABELS[player.queue.mode]}"
        )
        return "\n".join(lines)[:2000]

    async def now_playing(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player or not player.current:
            return NOTHING_PLAYING

        track = player.current
        if track.is_stream:
            bar = "🔴 LIVE"
        else:
            position = player.position
            bar = (
                f"`{format_duration(position)}` {progress_bar(position, track.length)} "
                f"`{format_duration(track.length)}`"
            )
        state = "⏸️ Paused" if player.paused else "▶️ Playing"
        return (
            f"{state}: {track_line(track)}\n{bar}\n"
            f"Loop: {LOOP_LABELS[player.queue.mode]} · Volume: {player.volume}% · {player.queue.count} in queue"
        )

    async def set_volume(self, guild: discord.Guild | None, level: int) -> str:
        player = self._player(guild)
        if not player:
            return NOTHING_PLAYING
        if not 0 <= level <= MAX_VOLUME:
            return f"❌ The volume goes from 0 to {MAX_VOLUME}."

        await player.set_volume(level)
        await player.refresh_controller()
        return f"🔊 Volume set to {level}%."

    async def set_loop(self, guild: discord.Guild | None, mode: str | None = None) -> str:
        """mode is 'off', 'song' or 'queue'; None moves to the next one."""
        player = self._player(guild)
        if not player:
            return NOTHING_PLAYING
        if mode is not None and mode not in LOOP_MODES:
            return "❌ The loop can be off, song or queue."

        player.queue.mode = LOOP_MODES[mode] if mode else NEXT_LOOP_MODE[player.queue.mode]
        await player.refresh_controller()
        return LOOP_REPLIES[player.queue.mode]

    async def shuffle_queue(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player or player.queue.count < 2:
            return "❌ There must be at least 2 songs in the queue to shuffle."

        player.queue.shuffle()
        await player.refresh_controller()
        return f"🔀 Shuffled {player.queue.count} songs."

    async def remove_track(self, guild: discord.Guild | None, position: int) -> str:
        player = self._player(guild)
        if not player or not player.queue:
            return "📭 The queue is empty."
        if not 1 <= position <= player.queue.count:
            return f"❌ Choose a number from 1 to {player.queue.count} (see /queue)."

        track = player.queue.peek(position - 1)
        player.queue.delete(position - 1)
        await player.refresh_controller()
        return f"🗑️ Removed {track_line(track, link=False)}."

    async def clear_queue(self, guild: discord.Guild | None) -> str:
        player = self._player(guild)
        if not player or not player.queue:
            return "📭 The queue is already empty."

        count = player.queue.count
        player.queue.clear()
        await player.refresh_controller()
        return f"🧹 Removed {count} songs from the queue. The current song keeps playing."

    def state_summary(self, guild: discord.Guild | None) -> str:
        """Plain-text player state, given to the AI so it understands 'this song', 'him'..."""
        player = self._player(guild)
        if not player or not player.current:
            return "Nothing is playing."

        track = player.current
        lines = [f'{"Paused" if player.paused else "Now playing"}: "{track.title}" by {track.author}.']
        upcoming = [
            f'{i + 1}. "{player.queue.peek(i).title}" by {player.queue.peek(i).author}'
            for i in range(min(5, player.queue.count))
        ]
        if upcoming:
            more = f" (+{player.queue.count - 5} more)" if player.queue.count > 5 else ""
            lines.append("Up next: " + "; ".join(upcoming) + more)
        else:
            lines.append("The queue is empty.")
        lines.append(f"Loop: {LOOP_LABELS[player.queue.mode]}. Volume: {player.volume}%.")
        return "\n".join(lines)

    # --- RELIABILITY ---

    @tasks.loop(seconds=WATCHDOG_SECONDS)
    async def watchdog(self) -> None:
        """Reconnect when Lavalink restarted but wavelink kept the old session (every call then answers 404)."""
        try:
            node = wavelink.Pool.get_node()
        except wavelink.InvalidNodeException:
            return
        if node.status is not wavelink.NodeStatus.CONNECTED or not node.session_id:
            self._failed_checks = 0
            return

        try:
            await node.fetch_players()
        except wavelink.LavalinkException as e:
            if e.status != 404:
                return
            self._failed_checks += 1
        except Exception:
            return  # Lavalink is unreachable (restarting): wait for it.
        else:
            self._failed_checks = 0
            return

        if self._failed_checks >= 2:
            await self.recover_node(verify=False)

    @watchdog.before_loop
    async def before_watchdog(self) -> None:
        await self.bot.wait_until_ready()

    @watchdog.error
    async def watchdog_error(self, error: BaseException) -> None:
        log.error("Lavalink watchdog failed", exc_info=error)
        await asyncio.sleep(WATCHDOG_SECONDS)
        self.watchdog.restart()

    async def recover_node(self, *, verify: bool = True) -> None:
        if self._recover_lock.locked():
            return
        async with self._recover_lock:
            try:
                node = wavelink.Pool.get_node()
            except wavelink.InvalidNodeException:
                return

            if verify:
                try:
                    await node.fetch_players()
                    return  # The session is fine.
                except wavelink.LavalinkException as e:
                    if e.status != 404:
                        return
                except Exception:
                    return

            self._failed_checks = 0
            players = [p for p in node.players.values() if isinstance(p, MusicPlayer)]
            log.warning("Lavalink session %s is no longer valid: reconnecting.", node.session_id)
            await node.close()
            await wavelink.Pool.reconnect()
            log.info("Reconnected to Lavalink (session %s).", node.session_id)
            for player in players:
                await player.say("⚠️ The music server restarted, so the music stopped. Use /play to start again.")

    # --- EVENTS ---

    @commands.Cog.listener()
    async def on_wavelink_node_ready(self, payload: wavelink.NodeReadyEventPayload):
        log.info("Lavalink node %s ready (resumed=%s)", payload.node.identifier, payload.resumed)

    @commands.Cog.listener()
    async def on_wavelink_track_start(self, payload: wavelink.TrackStartEventPayload):
        if isinstance(payload.player, MusicPlayer):
            await payload.player.show_controller()

    @commands.Cog.listener()
    async def on_wavelink_track_end(self, payload: wavelink.TrackEndEventPayload):
        player = payload.player
        if not isinstance(player, MusicPlayer) or payload.reason == "replaced":
            return
        # Give auto play a moment to start the next track.
        await asyncio.sleep(1.5)
        if player.connected and player.current is None:
            await player.close_controller()

    @commands.Cog.listener()
    async def on_wavelink_track_exception(self, payload: wavelink.TrackExceptionEventPayload):
        player = payload.player
        if not isinstance(player, MusicPlayer):
            return
        reason = str((payload.exception or {}).get("message") or "unknown error").splitlines()[0][:200]
        title = discord.utils.escape_markdown(payload.track.title) if payload.track else "this song"
        await player.say(f"❌ Couldn't play **{title}**: {reason}")

    @commands.Cog.listener()
    async def on_wavelink_track_stuck(self, payload: wavelink.TrackStuckEventPayload):
        player = payload.player
        if not isinstance(player, MusicPlayer):
            return
        title = discord.utils.escape_markdown(payload.track.title) if payload.track else "The song"
        await player.say(f"⚠️ **{title}** got stuck, skipping it.")
        try:
            await player.skip(force=True)
        except wavelink.LavalinkException:
            log.warning("Could not skip a stuck track", exc_info=True)

    @commands.Cog.listener()
    async def on_wavelink_inactive_player(self, player: wavelink.Player):
        # Fired by wavelink after 5 minutes without music, or after 3 songs with nobody listening.
        if not isinstance(player, MusicPlayer) or not player.connected:
            return
        if player.humans_in_channel():
            await player.say("👋 Nothing played for 5 minutes, so I left.")
        else:
            await player.say("👋 Nobody was listening, so I left.")
        await player.disconnect()

    @commands.Cog.listener()
    async def on_voice_state_update(
            self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState
    ):
        if before.channel == after.channel:
            return
        player = self._player(member.guild)
        if player is None or player.channel is None or player.channel not in (before.channel, after.channel):
            return

        if player.humans_in_channel():
            player.cancel_alone_timer()
        elif player.alone_task is None:
            player.alone_task = asyncio.create_task(self._leave_if_still_alone(player))

    async def _leave_if_still_alone(self, player: MusicPlayer) -> None:
        try:
            await asyncio.sleep(ALONE_TIMEOUT)
        except asyncio.CancelledError:
            return
        player.alone_task = None
        if player.connected and not player.humans_in_channel():
            await player.say("👋 Everyone left the voice channel, so I left too.")
            await player.disconnect()

    # --- SLASH COMMANDS ---

    @staticmethod
    def _user_voice(interaction: discord.Interaction):
        voice_state = getattr(interaction.user, "voice", None)
        return voice_state.channel if voice_state else None

    @app_commands.command(name="play", description="Play a song or add it to the queue.")
    @app_commands.describe(query="Song name or URL")
    async def play(self, interaction: discord.Interaction, query: str):
        await interaction.response.defer()
        response = await self.play_track(
            interaction.guild,
            self._user_voice(interaction),
            query,
            home=interaction.channel,
            requester=interaction.user.id,
        )
        await interaction.followup.send(response)

    @app_commands.command(name="skip", description="Skip the current song.")
    async def skip(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.skip_track(interaction.guild))

    @app_commands.command(name="pause", description="Pause the current song.")
    async def pause(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.pause_track(interaction.guild))

    @app_commands.command(name="resume", description="Resume the current song.")
    async def resume(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.resume_track(interaction.guild))

    @app_commands.command(name="stop", description="Stop the music and clear the queue.")
    async def stop(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.stop_track(interaction.guild))

    @app_commands.command(name="leave", description="Leave the voice channel.")
    async def leave(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.leave_channel(interaction.guild))

    @app_commands.command(name="queue", description="Show the songs waiting to be played.")
    @app_commands.describe(page="Page number (10 songs per page)")
    async def queue(self, interaction: discord.Interaction, page: app_commands.Range[int, 1, 1000] = 1):
        await interaction.response.send_message(await self.show_queue(interaction.guild, page))

    @app_commands.command(name="nowplaying", description="Show the current song and its progress.")
    async def nowplaying(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.now_playing(interaction.guild))

    @app_commands.command(name="volume", description="Change the volume.")
    @app_commands.describe(level=f"From 0 to {MAX_VOLUME} (100 is normal)")
    async def volume(self, interaction: discord.Interaction, level: app_commands.Range[int, 0, MAX_VOLUME]):
        await interaction.response.send_message(await self.set_volume(interaction.guild, level))

    @app_commands.command(name="loop", description="Loop the current song or the whole queue.")
    @app_commands.describe(mode="off, song or queue (leave empty to switch to the next mode)")
    async def loop(self, interaction: discord.Interaction, mode: Literal["off", "song", "queue"] | None = None):
        await interaction.response.send_message(await self.set_loop(interaction.guild, mode))

    @app_commands.command(name="shuffle", description="Shuffle the queue.")
    async def shuffle(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.shuffle_queue(interaction.guild))

    @app_commands.command(name="remove", description="Remove a song from the queue.")
    @app_commands.describe(position="The song's number in /queue")
    async def remove(self, interaction: discord.Interaction, position: app_commands.Range[int, 1, 10000]):
        await interaction.response.send_message(await self.remove_track(interaction.guild, position))

    @app_commands.command(name="clear", description="Remove every song from the queue (the current one keeps playing).")
    async def clear(self, interaction: discord.Interaction):
        await interaction.response.send_message(await self.clear_queue(interaction.guild))

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.exception("Slash command error", exc_info=error)
        msg = "❌ Something went wrong."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Music(bot))
