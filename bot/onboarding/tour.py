"""The guided server tour (`/tour`): one step per page, with Previous / Next / Skip / Finish."""
import discord

from bot.onboarding.common import colour_of, get_store, guarded, record, render, reply, resolve_member
from bot.onboarding.safety import visible_channel
from bot.onboarding.store import GuildConfig, TourStep

ACTIONS = ("start", "prev", "next", "skip", "finish")


def tour_available(cfg: GuildConfig | None, steps: list[TourStep]) -> bool:
    return bool(cfg and cfg.tour_mode != "off" and steps)


def tour_required(cfg: GuildConfig | None, steps: list[TourStep]) -> bool:
    return bool(cfg and cfg.tour_mode == "required" and steps)


def progress(index: int, total: int) -> str:
    return "●" * (index + 1) + "○" * (total - index - 1)


def tour_page(cfg: GuildConfig, steps: list[TourStep], member: discord.Member, index: int) -> tuple[discord.Embed, discord.ui.View]:
    index = max(0, min(index, len(steps) - 1))
    step = steps[index]
    guild = member.guild
    embed = discord.Embed(
        title=f"{step.title}",
        description=render(step.body, member, guild)[:4000],
        colour=colour_of(cfg),
    )
    channel = visible_channel(member, step.channel_id)  # never point to a channel the member can't open
    if channel is not None:
        embed.add_field(name="Go there", value=channel.mention)
    embed.set_author(name=f"Server tour · Step {index + 1} of {len(steps)}")
    embed.set_footer(text=progress(index, len(steps)))

    view = discord.ui.View(timeout=None)
    view.add_item(TourButton(guild.id, "prev", index, disabled=index == 0))
    last = index == len(steps) - 1
    view.add_item(TourButton(guild.id, "finish" if last else "next", index))
    if cfg.tour_mode != "required":
        view.add_item(TourButton(guild.id, "skip", index))
    return embed, view


def finished_view(cfg: GuildConfig, guild_id: int, has_interests: bool) -> discord.ui.View | None:
    from bot.onboarding.discover import DiscoverButton
    from bot.onboarding.interests import InterestsButton
    from bot.onboarding.verification import VerifyButton

    view = discord.ui.View(timeout=None)
    if has_interests:
        view.add_item(InterestsButton(guild_id))
    view.add_item(DiscoverButton(guild_id))
    if cfg.verification_enabled:
        view.add_item(VerifyButton(guild_id))
    return view


async def open_tour(interaction: discord.Interaction, member: discord.Member) -> None:
    store = get_store(interaction.client)
    cfg = await store.get_config(member.guild.id)
    steps = await store.list_steps(member.guild.id)
    if not tour_available(cfg, steps):
        await reply(interaction, "This server doesn't have a tour yet.")
        return
    state = await store.ensure_member(member.guild.id, member.id)
    start = 0 if state.tour_done_at else min(state.tour_step, len(steps) - 1)  # resume where they stopped
    embed, view = tour_page(cfg, steps, member, start)
    await reply(interaction, embed=embed, view=view)
    if state.tour_step == 0 and not state.tour_done_at:
        await record(store, member.guild, cfg, member, "tour_started")


class TourButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"onb:tour:(?P<guild>[0-9]+):(?P<action>start|prev|next|skip|finish):(?P<step>[0-9]+)",
):
    LOOKS = {
        "start": ("Server tour", "🗺️", discord.ButtonStyle.secondary),
        "prev": ("Previous", "◀️", discord.ButtonStyle.secondary),
        "next": ("Next", "▶️", discord.ButtonStyle.primary),
        "skip": ("Skip tour", "⏭️", discord.ButtonStyle.secondary),
        "finish": ("Finish", "✅", discord.ButtonStyle.success),
    }

    def __init__(self, guild_id: int, action: str, step: int = 0, *, disabled: bool = False):
        label, emoji, style = self.LOOKS[action]
        super().__init__(discord.ui.Button(
            label=label, emoji=emoji, style=style, disabled=disabled,
            custom_id=f"onb:tour:{guild_id}:{action}:{step}",
        ))
        self.guild_id, self.action, self.step = guild_id, action, step

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["guild"]), match["action"], int(match["step"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        member = await resolve_member(interaction, self.guild_id)
        if member is None:
            await reply(interaction, "❌ You're no longer a member of that server.")
            return
        if self.action == "start":
            await open_tour(interaction, member)
            return

        store = get_store(interaction.client)
        guild = member.guild
        cfg = await store.get_config(guild.id)
        steps = await store.list_steps(guild.id)
        if not tour_available(cfg, steps):
            await interaction.response.edit_message(content="The tour is no longer available.", embed=None, view=None)
            return

        if self.action == "skip":
            if cfg.tour_mode == "required":
                await reply(interaction, "This tour is required to get full access, so it can't be skipped.")
                return
            await store.set_tour_step(guild.id, member.id, self.step)
            await record(store, guild, cfg, member, "tour_skipped", f"at step {self.step + 1}")
            await interaction.response.edit_message(
                content="Tour skipped. You can start it again any time with /tour.", embed=None, view=None
            )
            return

        if self.action == "finish":
            # Only counts when the member really is on the last step of the current tour.
            if self.step != len(steps) - 1:
                embed, view = tour_page(cfg, steps, member, self.step)
                await interaction.response.edit_message(content="The tour changed; here is where you are.",
                                                        embed=embed, view=view)
                return
            await store.set_tour_step(guild.id, member.id, self.step, done=True)
            await record(store, guild, cfg, member, "tour_finished")
            interests = await store.list_interests(guild.id)
            embed = discord.Embed(title="🎉 Tour finished!", colour=colour_of(cfg),
                                  description="You know your way around now. What's next?")
            await interaction.response.edit_message(embed=embed, view=finished_view(cfg, guild.id, bool(interests)))
            return

        target = self.step + (1 if self.action == "next" else -1)
        target = max(0, min(target, len(steps) - 1))
        await store.set_tour_step(guild.id, member.id, target)
        embed, view = tour_page(cfg, steps, member, target)
        await interaction.response.edit_message(embed=embed, view=view)
