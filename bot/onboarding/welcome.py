"""Welcome and goodbye messages."""
import logging

import discord

from bot.onboarding.card import generate_welcome_card
from bot.onboarding.common import colour_of, record, render
from bot.onboarding.store import GuildConfig, Store

log = logging.getLogger(__name__)

CARD_NAME = "welcome_card.png"


def welcome_embed(cfg: GuildConfig, member: discord.Member, *, with_card: bool) -> discord.Embed:
    guild = member.guild
    embed = discord.Embed(
        title=render(cfg.welcome_title, member, guild)[:256],
        description=render(cfg.welcome_message, member, guild)[:4000],
        colour=colour_of(cfg),
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    if with_card:
        embed.set_image(url=f"attachment://{CARD_NAME}")
    embed.set_footer(text=f"{guild.name} · {guild.member_count} members")
    return embed


async def welcome_view(store: Store, cfg: GuildConfig, guild: discord.Guild) -> discord.ui.View:
    from bot.onboarding.discover import DiscoverButton
    from bot.onboarding.interests import InterestsButton
    from bot.onboarding.tour import TourButton, tour_available
    from bot.onboarding.verification import VerifyButton

    view = discord.ui.View(timeout=None)
    if cfg.verification_enabled:
        view.add_item(VerifyButton(guild.id))
    if tour_available(cfg, await store.list_steps(guild.id)):
        view.add_item(TourButton(guild.id, "start"))
    if await store.list_interests(guild.id):
        view.add_item(InterestsButton(guild.id))
    view.add_item(DiscoverButton(guild.id))
    return view


async def _card(cfg: GuildConfig, member: discord.Member) -> discord.File | None:
    if not cfg.welcome_card:
        return None
    try:
        return await generate_welcome_card(member)
    except Exception:
        log.exception("Could not draw the welcome card")
        return None


async def build_welcome(store: Store, cfg: GuildConfig, member: discord.Member) -> dict:
    """The message parts, ready for send(): a new card file every time (a file can only be sent once)."""
    card = await _card(cfg, member)
    kwargs = {
        "embed": welcome_embed(cfg, member, with_card=card is not None),
        "view": await welcome_view(store, cfg, member.guild),
    }
    if card is not None:
        kwargs["file"] = card
    return kwargs


async def send_welcome(store: Store, cfg: GuildConfig, member: discord.Member) -> list[str]:
    """Send the welcome where configured. Returns where it went (for logs and tests)."""
    guild = member.guild
    delivered = []
    want_dm = cfg.welcome_mode in ("dm", "both")
    want_channel = cfg.welcome_mode in ("channel", "both")

    if want_dm:
        try:
            await member.send(**await build_welcome(store, cfg, member))
            delivered.append("dm")
        except discord.HTTPException as e:
            # Closed DMs: fall back to the welcome channel so the member still gets the buttons.
            await record(store, guild, cfg, member, "welcome_dm_failed", str(e))
            want_channel = True

    if want_channel:
        channel = guild.get_channel(cfg.welcome_channel_id) if cfg.welcome_channel_id else None
        if channel is None:
            await record(store, guild, cfg, member, "welcome_not_sent", "no welcome channel is set", notify=True)
        else:
            try:
                await channel.send(
                    content=member.mention,
                    allowed_mentions=discord.AllowedMentions(users=[member], everyone=False, roles=False),
                    **await build_welcome(store, cfg, member),
                )
                delivered.append("channel")
            except discord.HTTPException as e:
                await record(store, guild, cfg, member, "welcome_not_sent", f"#{channel}: {e}", notify=True)

    if delivered:
        await record(store, guild, cfg, member, "welcomed", "+".join(delivered))
    return delivered


async def send_goodbye(store: Store, cfg: GuildConfig, member: discord.Member) -> bool:
    if not cfg.goodbye_channel_id or not cfg.goodbye_message:
        return False
    channel = member.guild.get_channel(cfg.goodbye_channel_id)
    if channel is None:
        return False
    try:
        await channel.send(render(cfg.goodbye_message, member, member.guild)[:2000],
                           allowed_mentions=discord.AllowedMentions.none())
        return True
    except discord.HTTPException:
        log.warning("Could not send the goodbye message in guild %s", member.guild.id)
        return False
