"""Interest selection and the matching roles (`/interests`)."""
import logging

import discord

from bot.onboarding.common import colour_of, get_store, guarded, record, reply, resolve_member
from bot.onboarding.safety import role_problem
from bot.onboarding.store import GuildConfig, Interest, Store

log = logging.getLogger(__name__)


def verification_pending(cfg: GuildConfig, member: discord.Member) -> bool:
    """True while the member still has to verify: interest roles could open protected channels, so they wait."""
    if not cfg.verification_enabled:
        return False
    if cfg.newcomer_role_id and member.get_role(cfg.newcomer_role_id):
        return True
    return bool(cfg.verified_role_id) and member.get_role(cfg.verified_role_id) is None


async def sync_interest_roles(
        member: discord.Member, interests: list[Interest], wanted_ids: set[int]
) -> tuple[list[discord.Role], list[discord.Role], list[tuple[Interest, str]]]:
    """Give the roles of the wanted interests and take away the other interest roles.

    Only roles configured as interests are touched, each one checked first. Roles already in the
    right state are left alone. Discord errors are raised to the caller.
    """
    guild = member.guild
    current = {r.id for r in member.roles}
    to_add, to_remove, problems = [], [], []
    for interest in interests:
        want = interest.id in wanted_ids
        has = interest.role_id in current
        if want == has:
            continue
        role = guild.get_role(interest.role_id)
        problem = role_problem(guild, role)
        if problem:
            problems.append((interest, problem))
            continue
        (to_add if want else to_remove).append(role)
    if to_add:
        await member.add_roles(*to_add, reason="Onboarding: interests chosen by the member")
    if to_remove:
        await member.remove_roles(*to_remove, reason="Onboarding: interests chosen by the member")
    return to_add, to_remove, problems


async def apply_interests(store: Store, member: discord.Member, chosen: list[str]) -> str:
    """Save the member's choice and update their roles. Returns the message to show them."""
    guild = member.guild
    cfg = await store.ensure_config(guild.id)
    interests = await store.list_interests(guild.id)
    by_id = {str(i.id): i for i in interests}
    picked = [by_id[v] for v in chosen if v in by_id]  # values sent by the client are never trusted
    picked_ids = {i.id for i in picked}
    names = ", ".join(i.label for i in picked) or "none"

    if verification_pending(cfg, member):
        await store.set_member_interests(guild.id, member.id, [i.id for i in picked])
        await record(store, guild, cfg, member, "interests_saved", names)
        return f"📝 Saved your interests ({names}). Their roles will be added once you are verified."

    try:
        added, removed, problems = await sync_interest_roles(member, interests, picked_ids)
    except discord.HTTPException as e:
        await record(store, guild, cfg, member, "interests_failed", str(e), notify=True)
        return "❌ I couldn't update your roles right now. Nothing was changed; please try again later."

    blocked = {interest.id for interest, _ in problems}
    await store.set_member_interests(guild.id, member.id, [i.id for i in picked if i.id not in blocked])
    await record(store, guild, cfg, member, "interests_updated", names)
    if problems:
        detail = "; ".join(f"{interest.label}: {problem}" for interest, problem in problems)
        await record(store, guild, cfg, member, "interest_role_problem", detail, notify=True)

    parts = [f"✅ Your interests: **{names}**."]
    if added:
        parts.append("Added: " + ", ".join(r.mention for r in added))
    if removed:
        parts.append("Removed: " + ", ".join(r.mention for r in removed))
    if problems:
        parts.append("⚠️ Some roles couldn't be changed; the moderators were told.")
    return "\n".join(parts)


async def picker(store: Store, member: discord.Member) -> tuple[discord.Embed, discord.ui.View] | None:
    interests = await store.list_interests(member.guild.id)
    if not interests:
        return None
    cfg = await store.get_config(member.guild.id)
    role_ids = {r.id for r in member.roles}
    saved = set(await store.get_member_interests(member.guild.id, member.id))
    current = {i.id for i in interests if i.role_id in role_ids} | saved

    embed = discord.Embed(
        title="🎯 What are you into?",
        description="Pick as many as you like. You'll get the matching roles and channel suggestions. "
                    "You can change this any time with /interests.",
        colour=colour_of(cfg),
    )
    view = discord.ui.View(timeout=None)
    view.add_item(InterestSelect(member.guild.id, interests, current))
    return embed, view


async def open_picker(interaction: discord.Interaction, member: discord.Member) -> None:
    store = get_store(interaction.client)
    built = await picker(store, member)
    if built is None:
        await reply(interaction, "This server hasn't set up any interests yet.")
        return
    embed, view = built
    await reply(interaction, embed=embed, view=view)


class InterestsButton(discord.ui.DynamicItem[discord.ui.Button], template=r"onb:interests:(?P<guild>[0-9]+)"):
    def __init__(self, guild_id: int):
        super().__init__(discord.ui.Button(
            label="Choose interests", emoji="🎯", style=discord.ButtonStyle.primary,
            custom_id=f"onb:interests:{guild_id}",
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
        await open_picker(interaction, member)


class InterestSelect(discord.ui.DynamicItem[discord.ui.Select], template=r"onb:pick:(?P<guild>[0-9]+)"):
    def __init__(self, guild_id: int, interests: list[Interest] | None = None, current: set[int] | None = None):
        interests = interests or []
        current = current or set()
        options = [
            discord.SelectOption(
                label=i.label[:100], value=str(i.id), emoji=i.emoji or None,
                description=(i.description or None) and i.description[:100], default=i.id in current,
            )
            for i in interests
        ] or [discord.SelectOption(label="…", value="0")]
        super().__init__(discord.ui.Select(
            custom_id=f"onb:pick:{guild_id}", placeholder="Choose your interests",
            min_values=0, max_values=len(options), options=options,
        ))
        self.guild_id = guild_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Select, match):
        return cls(int(match["guild"]))

    @guarded
    async def callback(self, interaction: discord.Interaction):
        member = await resolve_member(interaction, self.guild_id)
        if member is None:
            await reply(interaction, "❌ You're no longer a member of that server.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        store = get_store(interaction.client)
        chosen = [str(v) for v in (interaction.data or {}).get("values", [])]
        message = await apply_interests(store, member, chosen)

        from bot.onboarding.discover import discover_embed, recommended_channels

        cfg = await store.get_config(member.guild.id)
        fresh = member.guild.get_member(member.id) or member
        items, fallback = await recommended_channels(store, fresh)
        await interaction.followup.send(message, embed=discover_embed(cfg, fresh, items, fallback), ephemeral=True)
