import logging
import os

import discord
from discord import app_commands
from discord.ext import commands

from bot.onboarding import discover, interests, tour, verification, welcome
from bot.onboarding.admin import OnboardingAdmin
from bot.onboarding.common import STORE_ATTR, record, reply
from bot.onboarding.safety import safe_role
from bot.onboarding.store import GuildConfig, Store

log = logging.getLogger(__name__)

# Buttons and menus that keep working after a restart (their custom id carries the server id).
DYNAMIC_ITEMS = (
    discover.DiscoverButton,
    interests.InterestsButton,
    interests.InterestSelect,
    tour.TourButton,
    verification.VerifyButton,
)


async def add_join_role(store: Store, cfg: GuildConfig, member: discord.Member) -> None:
    """Give the server's join role; a refusal is reported to the moderators and doesn't stop the welcome."""
    role, problem = safe_role(member.guild, cfg.join_role_id)
    if problem:
        await record(store, member.guild, cfg, member, "join_role_failed", problem, notify=True)
        return
    if member.get_role(role.id):
        return
    try:
        await member.add_roles(role, reason="Onboarding: join role")
    except discord.HTTPException as e:
        await record(store, member.guild, cfg, member, "join_role_failed", str(e), notify=True)
        return
    await record(store, member.guild, cfg, member, "join_role_added")


class Onboarding(commands.Cog):
    """Welcome, interests, tour, channel recommendations and verification for new members."""

    def __init__(self, bot: commands.Bot, db_path: str):
        self.bot = bot
        self.store = Store(db_path)
        self.admin = OnboardingAdmin()

    async def cog_load(self) -> None:
        await self.store.open()
        setattr(self.bot, STORE_ATTR, self.store)
        self.bot.add_dynamic_items(*DYNAMIC_ITEMS)
        self.bot.tree.add_command(self.admin)

    async def cog_unload(self) -> None:
        self.bot.tree.remove_command(self.admin.name)
        self.bot.remove_dynamic_items(*DYNAMIC_ITEMS)
        await self.store.close()

    # --- events ---

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if member.bot:
            return
        try:
            cfg = await self.store.get_config(member.guild.id)
            if cfg is None or not cfg.enabled:
                return
            if not await self.store.claim_welcome(member.guild.id, member.id):
                return  # already handled (duplicate event)
            if cfg.join_role_id:
                await add_join_role(self.store, cfg, member)
            if cfg.verification_enabled:
                await verification.add_newcomer_role(self.store, cfg, member)
            await welcome.send_welcome(self.store, cfg, member)
        except Exception:
            log.exception("Onboarding failed for a new member of guild %s", member.guild.id)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        if member.bot:
            return
        try:
            cfg = await self.store.get_config(member.guild.id)
            if cfg is None:
                return
            state = await self.store.forget_member(member.guild.id, member.id)
            if cfg.verification_enabled and state is not None and not state.verified_at:
                await record(self.store, member.guild, cfg, member, "left_unverified", notify=True)
            if cfg.enabled:
                await welcome.send_goodbye(self.store, cfg, member)
        except Exception:
            log.exception("Onboarding cleanup failed for a member who left guild %s", member.guild.id)

    # --- member commands ---

    async def _member(self, interaction: discord.Interaction) -> discord.Member | None:
        if isinstance(interaction.user, discord.Member):
            return interaction.user
        await reply(interaction, "Use this command in a server.")
        return None

    @app_commands.command(name="interests", description="Choose your interests and get the matching roles")
    @app_commands.guild_only()
    async def interests_cmd(self, interaction: discord.Interaction):
        if member := await self._member(interaction):
            await interests.open_picker(interaction, member)

    @app_commands.command(name="discover", description="See channels picked for your interests")
    @app_commands.guild_only()
    async def discover_cmd(self, interaction: discord.Interaction):
        if member := await self._member(interaction):
            await discover.show_discover(interaction, member)

    @app_commands.command(name="tour", description="Take the server tour")
    @app_commands.guild_only()
    async def tour_cmd(self, interaction: discord.Interaction):
        if member := await self._member(interaction):
            await tour.open_tour(interaction, member)

    @app_commands.command(name="verify", description="Verify yourself to get access to the server")
    @app_commands.guild_only()
    async def verify_cmd(self, interaction: discord.Interaction):
        if member := await self._member(interaction):
            await verification.start(interaction, member)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.exception("Onboarding command failed", exc_info=error)
        try:
            await reply(interaction, "❌ Something went wrong. Please try again in a moment.")
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Onboarding(bot, os.getenv("ONBOARDING_DB_PATH", "data/onboarding.db")))
