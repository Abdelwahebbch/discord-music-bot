import asyncio
import logging

import discord
import wavelink

log = logging.getLogger(__name__)

LOOP_LABELS = {
    wavelink.QueueMode.normal: "off",
    wavelink.QueueMode.loop: "song",
    wavelink.QueueMode.loop_all: "queue",
}
LOOP_MODES = {label: mode for mode, label in LOOP_LABELS.items()}
NEXT_LOOP_MODE = {
    wavelink.QueueMode.normal: wavelink.QueueMode.loop,
    wavelink.QueueMode.loop: wavelink.QueueMode.loop_all,
    wavelink.QueueMode.loop_all: wavelink.QueueMode.normal,
}


def format_duration(ms: int) -> str:
    seconds = max(0, int(ms) // 1000)
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def progress_bar(position: int, length: int, width: int = 16) -> str:
    if length <= 0:
        return "🔴 LIVE"
    filled = min(width, max(0, int(width * position / length)))
    return "▬" * filled + "🔘" + "▬" * (width - filled)


def track_line(track: wavelink.Playable, *, link: bool = True) -> str:
    # Brackets would break the [title](url) link syntax.
    title = discord.utils.escape_markdown(track.title.replace("[", "(").replace("]", ")"))
    author = discord.utils.escape_markdown(track.author)
    duration = "live" if track.is_stream else format_duration(track.length)
    shown = f"[{title}](<{track.uri}>)" if link and track.uri else f"**{title}**"
    return f"{shown} · {author} ({duration})"


def requester_of(track: wavelink.Playable) -> int | None:
    return getattr(track.extras, "requester", None)


class MusicPlayer(wavelink.Player):
    """A wavelink player that remembers its text channel and its 'Now playing' message."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.home: discord.abc.Messageable | None = None
        self.controller: discord.Message | None = None
        self.controller_track: str | None = None
        self.alone_task: asyncio.Task | None = None

    def humans_in_channel(self) -> int:
        channel = self.channel
        return len([m for m in channel.members if not m.bot]) if channel else 0

    def cancel_alone_timer(self) -> None:
        if self.alone_task and not self.alone_task.done():
            self.alone_task.cancel()
        self.alone_task = None

    async def say(self, content: str) -> None:
        if self.home is None:
            return
        try:
            await self.home.send(content)
        except discord.HTTPException:
            log.warning("Could not send a message to the music channel", exc_info=True)

    async def show_controller(self) -> None:
        """Post the 'Now playing' message for the current track, or update it on a repeat."""
        track = self.current
        if self.home is None or track is None:
            return

        view = ControllerView(self)
        embed = now_playing_embed(self)
        if self.controller and self.controller_track == track.identifier:
            try:
                await self.controller.edit(embed=embed, view=view)
                return
            except discord.HTTPException:
                pass

        await self.close_controller(delete=True)
        try:
            self.controller = await self.home.send(embed=embed, view=view)
            self.controller_track = track.identifier
        except discord.HTTPException:
            log.warning("Could not send the 'Now playing' message", exc_info=True)

    async def refresh_controller(self) -> None:
        """Update the buttons and details after a change (pause, loop, volume...)."""
        if self.controller is None:
            return
        if self.current is None:
            await self.close_controller()
            return
        try:
            await self.controller.edit(embed=now_playing_embed(self), view=ControllerView(self))
        except discord.HTTPException:
            self.controller = None

    async def close_controller(self, *, delete: bool = False) -> None:
        message, self.controller, self.controller_track = self.controller, None, None
        if message is None:
            return
        try:
            if delete:
                await message.delete()
            else:
                await message.edit(view=None)
        except discord.HTTPException:
            pass

    async def disconnect(self, **kwargs) -> None:
        self.cancel_alone_timer()
        await self.close_controller()
        await super().disconnect(**kwargs)


def now_playing_embed(player: MusicPlayer) -> discord.Embed:
    track = player.current
    embed = discord.Embed(
        title="⏸️ Paused" if player.paused else "🎶 Now playing",
        description=track_line(track) if track else "Nothing.",
        colour=discord.Colour.blurple(),
    )
    if track is None:
        return embed
    if track.artwork:
        embed.set_thumbnail(url=track.artwork)

    requester = requester_of(track)
    if requester:
        embed.add_field(name="Asked by", value=f"<@{requester}>")
    embed.add_field(name="Loop", value=LOOP_LABELS[player.queue.mode])
    embed.add_field(name="Volume", value=f"{player.volume}%")

    if player.queue:
        upcoming = player.queue.peek(0)
        more = f" (+{player.queue.count - 1} more)" if player.queue.count > 1 else ""
        embed.add_field(name="Up next", value=track_line(upcoming, link=False) + more, inline=False)
    return embed


class ControllerView(discord.ui.View):
    """Buttons under the 'Now playing' message."""

    def __init__(self, player: MusicPlayer):
        super().__init__(timeout=None)
        self.player = player
        self.pause_button.emoji = "▶️" if player.paused else "⏸️"
        self.pause_button.label = "Resume" if player.paused else "Pause"
        self.loop_button.label = f"Loop: {LOOP_LABELS[player.queue.mode]}"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self.player.connected or self.player.guild is None:
            await interaction.response.send_message("❌ I'm not playing anything.", ephemeral=True)
            return False
        voice = getattr(interaction.user, "voice", None)
        if voice is None or voice.channel != self.player.channel:
            await interaction.response.send_message("❌ Join my voice channel to use these buttons.", ephemeral=True)
            return False
        return True

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        log.exception("Player button failed", exc_info=error)
        if not interaction.response.is_done():
            await interaction.response.send_message("❌ Something went wrong.", ephemeral=True)

    async def _redraw(self, interaction: discord.Interaction) -> None:
        if self.player.current is None:
            await interaction.response.edit_message(view=None)
            return
        await interaction.response.edit_message(embed=now_playing_embed(self.player), view=ControllerView(self.player))

    @discord.ui.button(emoji="⏸️", label="Pause", style=discord.ButtonStyle.secondary)
    async def pause_button(self, interaction: discord.Interaction, _button: discord.ui.Button):
        await self.player.pause(not self.player.paused)
        await self._redraw(interaction)

    @discord.ui.button(emoji="⏭️", label="Skip", style=discord.ButtonStyle.secondary)
    async def skip_button(self, interaction: discord.Interaction, _button: discord.ui.Button):
        # The next track posts its own message; this one goes away.
        await interaction.response.defer()
        await self.player.skip(force=True)

    @discord.ui.button(emoji="⏹️", label="Stop", style=discord.ButtonStyle.danger)
    async def stop_button(self, interaction: discord.Interaction, _button: discord.ui.Button):
        self.player.queue.clear()
        await self.player.stop()
        self.player.controller = None
        await interaction.response.edit_message(
            content=f"⏹️ Stopped by {interaction.user.mention}.", embed=None, view=None
        )

    @discord.ui.button(emoji="🔁", label="Loop: off", style=discord.ButtonStyle.secondary)
    async def loop_button(self, interaction: discord.Interaction, _button: discord.ui.Button):
        self.player.queue.mode = NEXT_LOOP_MODE[self.player.queue.mode]
        await self._redraw(interaction)

    @discord.ui.button(emoji="🔀", label="Shuffle", style=discord.ButtonStyle.secondary)
    async def shuffle_button(self, interaction: discord.Interaction, _button: discord.ui.Button):
        self.player.queue.shuffle()
        await self._redraw(interaction)
