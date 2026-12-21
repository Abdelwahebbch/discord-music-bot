"""Checks done before the bot changes a role or shows a channel."""
import discord

# A role with any of these is never handed out by onboarding.
DANGEROUS_PERMISSIONS = (
    "administrator",
    "manage_guild",
    "manage_roles",
    "manage_channels",
    "manage_webhooks",
    "manage_messages",
    "manage_nicknames",
    "manage_threads",
    "manage_events",
    "manage_expressions",
    "ban_members",
    "kick_members",
    "moderate_members",
    "mention_everyone",
    "view_audit_log",
)


def role_problem(guild: discord.Guild, role: discord.Role | None) -> str | None:
    """Why the bot must not give or take this role, or None when it is safe."""
    if role is None:
        return "the role no longer exists"
    if role.is_default():
        return "@everyone can't be assigned"
    if role.managed:
        return f"{role.name} is managed by an integration"
    risky = [name.replace("_", " ") for name in DANGEROUS_PERMISSIONS if getattr(role.permissions, name, False)]
    if risky:
        return f"{role.name} has moderator permissions ({', '.join(risky[:3])})"
    me = guild.me
    if me is None or not me.guild_permissions.manage_roles:
        return "I need the Manage Roles permission"
    if role >= me.top_role:
        return f"{role.name} is above or equal to my highest role; move my role higher"
    return None


def safe_role(guild: discord.Guild, role_id: int | None) -> tuple[discord.Role | None, str | None]:
    role = guild.get_role(role_id) if role_id else None
    problem = role_problem(guild, role)
    return (None, problem) if problem else (role, None)


def visible_channel(member: discord.Member, channel_id: int | None) -> discord.abc.GuildChannel | None:
    """The channel, if it still exists and this member can see it."""
    if not channel_id:
        return None
    channel = member.guild.get_channel(channel_id)
    if channel is None or not channel.permissions_for(member).view_channel:
        return None
    return channel


def channels_visible_to_newcomers(
        guild: discord.Guild, newcomer_role: discord.Role, allowed_ids: set[int]
) -> list[discord.abc.GuildChannel]:
    """Channels a member with only the newcomer role could still open, outside the onboarding channels.

    Hiding channels in the bot is not security: Discord's channel permissions must deny them.
    """
    leaks = []
    for channel in guild.channels:
        if isinstance(channel, discord.CategoryChannel) or channel.id in allowed_ids:
            continue
        if channel.permissions_for(newcomer_role).view_channel:
            leaks.append(channel)
    return leaks
