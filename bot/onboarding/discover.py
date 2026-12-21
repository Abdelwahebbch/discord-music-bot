"""Channel recommendations from the member's interests (`/discover`)."""
import discord

from bot.onboarding.common import colour_of, get_store, guarded, reply, resolve_member
from bot.onboarding.safety import visible_channel
from bot.onboarding.store import GuildConfig, Store

MAX_SHOWN = 20


async def member_interest_ids(store: Store, member: discord.Member) -> list[int]:
    """Interests the member holds the role for, plus the ones saved while waiting for verification."""
    interests = await store.list_interests(member.guild.id)
    role_ids = {r.id for r in member.roles}
    held = [i.id for i in interests if i.role_id in role_ids]
    saved = await store.get_member_interests(member.guild.id, member.id)
    return held + [i for i in saved if i not in held]


async def recommended_channels(
        store: Store, member: discord.Member
) -> tuple[list[tuple[discord.abc.GuildChannel, str | None]], bool]:
    """(channels with their description, whether these are the general fallback ones).

    Merges the channels of every interest, drops duplicates, and keeps only channels that still
    exist and that this member can see.
    """
    interest_ids = await member_interest_ids(store, member)
    pairs = await store.recommendations(member.guild.id, interest_ids)
    fallback = False
    if not pairs:
        pairs = await store.general_channels(member.guild.id)
        fallback = True

    seen: set[int] = set()
    result = []
    for channel_id, description in pairs:
        if channel_id in seen:
            continue
        seen.add(channel_id)
        channel = visible_channel(member, channel_id)
        if channel is not None:
            result.append((channel, description))
    return result, fallback


def discover_embed(cfg: GuildConfig | None, member: discord.Member,
                   items: list[tuple[discord.abc.GuildChannel, str | None]], fallback: bool) -> discord.Embed:
    embed = discord.Embed(title="🧭 Channels for you", colour=colour_of(cfg))
    if not items:
        embed.description = "No channels to recommend yet. Look around the channel list, or ask a moderator!"
        return embed
    lines = [f"{c.mention}" + (f" · {discord.utils.escape_markdown(d)}" if d else "") for c, d in items[:MAX_SHOWN]]
    if len(items) > MAX_SHOWN:
        lines.append(f"…and {len(items) - MAX_SHOWN} more.")
    embed.description = "\n".join(lines)
    embed.set_footer(text="Popular places to start." if fallback else "Picked from your interests. Change them with /interests.")
    return embed


async def show_discover(interaction: discord.Interaction, member: discord.Member) -> None:
    store = get_store(interaction.client)
    cfg = await store.get_config(member.guild.id)
    items, fallback = await recommended_channels(store, member)
    await reply(interaction, embed=discover_embed(cfg, member, items, fallback))


class DiscoverButton(discord.ui.DynamicItem[discord.ui.Button], template=r"onb:discover:(?P<guild>[0-9]+)"):
    def __init__(self, guild_id: int):
        super().__init__(discord.ui.Button(
            label="Discover channels", emoji="🧭", style=discord.ButtonStyle.secondary,
            custom_id=f"onb:discover:{guild_id}",
        ))
        self.guild_id = guild_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(int(match["guild"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        member = await resolve_member(interaction, self.guild_id)
        if member is None:
            await reply(interaction, "❌ You're no longer a member of that server.")
            return
        await show_discover(interaction, member)
