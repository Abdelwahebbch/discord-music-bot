import functools
import logging

import discord

from bot.onboarding.store import GuildConfig, Store

log = logging.getLogger("bot.onboarding")

STORE_ATTR = "onboarding_store"


def get_store(client: discord.Client) -> Store:
    return getattr(client, STORE_ATTR)


def colour_of(cfg: GuildConfig | None) -> discord.Colour:
    return discord.Colour(cfg.welcome_color) if cfg else discord.Colour.blurple()


def render(template: str, member: discord.Member | discord.User, guild: discord.Guild) -> str:
    """Fill {user}, {username}, {server} and {member_count}. Plain replacement: no other braces are read."""
    values = {
        "{user}": member.mention,
        "{username}": discord.utils.escape_markdown(member.display_name),
        "{server}": discord.utils.escape_markdown(guild.name),
        "{member_count}": str(guild.member_count or 0),
    }
    for key, value in values.items():
        template = template.replace(key, value)
    return template


async def resolve_member(interaction: discord.Interaction, guild_id: int) -> discord.Member | None:
    """The person who clicked, as a member of that server (buttons also work from DMs)."""
    guild = interaction.client.get_guild(guild_id)
    if guild is None:
        return None
    member = guild.get_member(interaction.user.id)
    if member is None:
        try:
            member = await guild.fetch_member(interaction.user.id)
        except discord.HTTPException:
            return None
    return member


async def reply(
        interaction: discord.Interaction,
        content: str | None = None,
        *,
        embed: discord.Embed | None = None,
        view: discord.ui.View | None = None,
        file: discord.File | None = None,
) -> None:
    """Answer privately, whether or not the interaction was already acknowledged."""
    kwargs = {"ephemeral": True}
    if content is not None:
        kwargs["content"] = content
    if embed is not None:
        kwargs["embed"] = embed
    if view is not None:
        kwargs["view"] = view
    if file is not None:
        kwargs["file"] = file
    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
    else:
        await interaction.response.send_message(**kwargs)


def guarded(func):
    """Turn any failure in a button, menu or form into a short private message instead of 'interaction failed'."""

    @functools.wraps(func)
    async def wrapper(self, interaction: discord.Interaction, *args, **kwargs):
        try:
            return await func(self, interaction, *args, **kwargs)
        except discord.NotFound:
            log.info("Interaction expired before the bot answered (%s)", func.__qualname__)
        except Exception:
            log.exception("Onboarding interaction failed (%s)", func.__qualname__)
            try:
                await reply(interaction, "❌ Something went wrong. Please try again in a moment.")
            except discord.HTTPException:
                pass

    return wrapper


async def record(
        store: Store,
        guild: discord.Guild,
        cfg: GuildConfig | None,
        user: discord.abc.User | None,
        event: str,
        detail: str | None = None,
        *,
        notify: bool = False,
) -> None:
    """Keep an onboarding event, and tell the moderators' log channel when it matters."""
    log.info("onboarding guild=%s user=%s event=%s detail=%s", guild.id, getattr(user, "id", None), event, detail)
    try:
        await store.log_event(guild.id, getattr(user, "id", None), event, detail)
    except Exception:
        log.exception("Could not store onboarding event %s", event)
    if not notify or cfg is None or not cfg.log_channel_id:
        return
    channel = guild.get_channel(cfg.log_channel_id)
    if channel is None:
        return
    who = f"{user.mention} ({user})" if user else "—"
    embed = discord.Embed(title=f"Onboarding: {event.replace('_', ' ')}", description=detail or None,
                          colour=discord.Colour.dark_grey())
    embed.add_field(name="Member", value=who)
    try:
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.warning("Could not post to the onboarding log channel of guild %s", guild.id)
