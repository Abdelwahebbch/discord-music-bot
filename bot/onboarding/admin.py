"""`/onboarding ...`: settings for server admins (Manage Server permission)."""
import dataclasses
import logging
from typing import Literal

import discord
from discord import app_commands

from bot.onboarding.common import colour_of, get_store, guarded, record, reply
from bot.onboarding.safety import channels_visible_to_newcomers, role_problem
from bot.onboarding.store import GuildConfig, Store

log = logging.getLogger(__name__)

MODES = Literal["channel", "dm", "both"]
TOUR_MODES = Literal["off", "optional", "required"]
LIST_ADD_REMOVE = Literal["list", "add", "remove"]


def parse_colour(text: str) -> int | None:
    text = text.strip().lstrip("#")
    try:
        value = int(text, 16)
    except ValueError:
        return None
    return value if len(text) == 6 and 0 <= value <= 0xFFFFFF else None


def valid_emoji(text: str | None) -> bool:
    if not text:
        return True
    emoji = discord.PartialEmoji.from_str(text.strip())
    if emoji.id:
        return True  # custom emoji like <:name:id>
    return len(text.strip()) <= 8 and not text.strip().isascii()


def channel_problem(channel: discord.abc.GuildChannel | None, *, files: bool = False) -> str | None:
    if channel is None:
        return "the channel no longer exists"
    perms = channel.permissions_for(channel.guild.me)
    missing = [name for name, ok in (
        ("View Channel", perms.view_channel), ("Send Messages", perms.send_messages),
        ("Embed Links", perms.embed_links), ("Attach Files", perms.attach_files or not files),
    ) if not ok]
    return f"I'm missing {', '.join(missing)} in {channel.mention}" if missing else None


def validate(guild: discord.Guild, cfg: GuildConfig) -> list[str]:
    """Problems that must be fixed before these settings are saved."""
    errors = []
    if cfg.enabled and cfg.welcome_mode in ("channel", "both"):
        if not cfg.welcome_channel_id:
            errors.append("Choose a welcome channel (or set the mode to dm).")
        else:
            problem = channel_problem(guild.get_channel(cfg.welcome_channel_id), files=cfg.welcome_card)
            if problem:
                errors.append(f"Welcome channel: {problem}.")
    if cfg.log_channel_id:
        problem = channel_problem(guild.get_channel(cfg.log_channel_id))
        if problem:
            errors.append(f"Log channel: {problem}.")
    if cfg.join_role_id:
        problem = role_problem(guild, guild.get_role(cfg.join_role_id))
        if problem:
            errors.append(f"Join role: {problem}.")
        if cfg.verification_enabled and cfg.join_role_id == cfg.newcomer_role_id:
            errors.append("The join role and the newcomer role must be different "
                          "(the newcomer role is removed after verification, the join role stays).")
        if cfg.verification_enabled and cfg.join_role_id == cfg.verified_role_id:
            errors.append("The join role and the verified role must be different, "
                          "or everyone would be verified as soon as they join.")
    if cfg.verification_enabled:
        if not cfg.newcomer_role_id:
            errors.append("Verification needs a newcomer role.")
        else:
            problem = role_problem(guild, guild.get_role(cfg.newcomer_role_id))
            if problem:
                errors.append(f"Newcomer role: {problem}.")
        if cfg.verified_role_id:
            problem = role_problem(guild, guild.get_role(cfg.verified_role_id))
            if problem:
                errors.append(f"Verified role: {problem}.")
            if cfg.verified_role_id == cfg.newcomer_role_id:
                errors.append("The newcomer and verified roles must be different.")
        if not cfg.verification_channel_id:
            errors.append("Verification needs a channel for the 'Verify me' button.")
        else:
            problem = channel_problem(guild.get_channel(cfg.verification_channel_id))
            if problem:
                errors.append(f"Verification channel: {problem}.")
    return errors


async def warnings(store: Store, guild: discord.Guild, cfg: GuildConfig) -> list[str]:
    """Things that work but deserve attention (shown by setup, configure and status)."""
    notes = []
    if not cfg.enabled:
        notes.append("Onboarding is off: new members are not welcomed.")
    join_role = guild.get_role(cfg.join_role_id) if cfg.join_role_id else None
    if cfg.join_role_id:
        problem = role_problem(guild, join_role)
        if problem:
            notes.append(f"Join role: {problem}. New members don't get it.")
            join_role = None
    for interest in await store.list_interests(guild.id):
        problem = role_problem(guild, guild.get_role(interest.role_id))
        if problem:
            notes.append(f"Interest **{interest.label}**: {problem}.")
        if interest.role_id == cfg.join_role_id:
            notes.append(f"Interest **{interest.label}** uses the join role: members who untick it lose that role.")
    for label, channel_id, _ in await store.all_recommendations(guild.id):
        if guild.get_channel(channel_id) is None:
            notes.append(f"A channel recommended for **{label}** was deleted.")
    steps = await store.list_steps(guild.id)
    if cfg.tour_mode == "required" and not steps:
        notes.append("The tour is required but has no steps, so it is skipped.")
    for step in steps:
        if step.channel_id and guild.get_channel(step.channel_id) is None:
            notes.append(f"Tour step {step.position + 1} points to a deleted channel.")
    if cfg.verification_enabled:
        newcomer = guild.get_role(cfg.newcomer_role_id) if cfg.newcomer_role_id else None
        if newcomer is not None:
            allowed = {cfg.verification_channel_id, cfg.welcome_channel_id}
            on_join = [newcomer] + ([join_role] if join_role is not None else [])
            leaks = channels_visible_to_newcomers(guild, on_join, {c for c in allowed if c})
            if leaks:
                names = ", ".join(c.mention for c in leaks[:10]) + (" …" if len(leaks) > 10 else "")
                fix = (f"deny **View Channel** to {newcomer.mention} there (or to @everyone, and allow it "
                       f"to the verified role)")
                if join_role is not None:
                    fix += f", and make sure {join_role.mention} doesn't allow it, since it is given on join too"
                notes.append(
                    f"🔓 Newcomers can still see {len(leaks)} channel(s): {names}. Hiding them in the bot is not "
                    f"enough: {fix}."
                )
        if not cfg.verified_role_id:
            notes.append("No verified role: verifying only removes the newcomer role.")
        if cfg.welcome_mode == "dm":
            notes.append("Members with closed DMs get the welcome in the welcome channel, if one is set.")
    return notes


async def post_panel(store: Store, guild: discord.Guild, cfg: GuildConfig) -> str:
    from bot.onboarding.verification import panel

    channel = guild.get_channel(cfg.verification_channel_id) if cfg.verification_channel_id else None
    if channel is None:
        return "⚠️ No verification channel, so no 'Verify me' message was posted."
    embed, view = panel(cfg, guild)
    try:
        await channel.send(embed=embed, view=view)
    except discord.HTTPException as e:
        return f"⚠️ Couldn't post the 'Verify me' message in {channel.mention}: {e}"
    return f"📌 Posted the 'Verify me' message in {channel.mention}."


def summary_embed(cfg: GuildConfig, guild: discord.Guild, title: str) -> discord.Embed:
    def ch(cid):
        return f"<#{cid}>" if cid else "—"

    def rl(rid):
        return f"<@&{rid}>" if rid else "—"

    embed = discord.Embed(title=title, colour=colour_of(cfg))
    embed.add_field(name="Status", value="✅ on" if cfg.enabled else "⏸️ off")
    embed.add_field(name="Welcome", value=f"{cfg.welcome_mode} · {ch(cfg.welcome_channel_id)}")
    embed.add_field(name="Join role", value=rl(cfg.join_role_id))
    embed.add_field(name="Tour", value=cfg.tour_mode)
    embed.add_field(
        name="Verification",
        value=(f"on · {ch(cfg.verification_channel_id)}\nnewcomer {rl(cfg.newcomer_role_id)} → "
               f"verified {rl(cfg.verified_role_id)}\nrules: {'yes' if cfg.require_rules else 'no'} · "
               f"{cfg.max_attempts} tries, then {cfg.cooldown_seconds // 60} min wait")
        if cfg.verification_enabled else "off",
        inline=False,
    )
    embed.add_field(name="Goodbye", value=ch(cfg.goodbye_channel_id))
    embed.add_field(name="Log channel", value=ch(cfg.log_channel_id))
    return embed


async def save(interaction: discord.Interaction, changes: dict, title: str) -> None:
    store = get_store(interaction.client)
    guild = interaction.guild
    current = await store.ensure_config(guild.id)
    proposed = dataclasses.replace(current, **changes)
    errors = validate(guild, proposed)
    if errors:
        await reply(interaction, "Nothing was saved. Please fix this first:\n• " + "\n• ".join(errors))
        return
    cfg = await store.update_config(guild.id, **changes)
    await record(store, guild, cfg, interaction.user, "settings_changed", ", ".join(sorted(changes)) or None)

    lines = []
    if cfg.verification_enabled and (not current.verification_enabled
                                     or current.verification_channel_id != cfg.verification_channel_id):
        lines.append(await post_panel(store, guild, cfg))
    elif cfg.verification_enabled and {"rules_text", "require_rules"} & set(changes):
        lines.append("The rules changed: post the 'Verify me' message again with `/onboarding panel`.")
    notes = await warnings(store, guild, cfg)
    embed = summary_embed(cfg, guild, title)
    if notes:
        embed.add_field(name="⚠️ To check", value="\n".join(f"• {n}" for n in notes)[:1024], inline=False)
    await reply(interaction, "\n".join(lines) or None, embed=embed)


async def interest_names(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    store = get_store(interaction.client)
    names = [i.label for i in await store.list_interests(interaction.guild_id)]
    return [app_commands.Choice(name=n, value=n) for n in names if current.lower() in n.lower()][:25]


async def interest_or_general(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    choices = await interest_names(interaction, current)
    if "general".startswith(current.lower()):
        choices.insert(0, app_commands.Choice(name="general (members without interests)", value="general"))
    return choices[:25]


class MessagesModal(discord.ui.Modal, title="Onboarding messages"):
    def __init__(self, cfg: GuildConfig):
        super().__init__(timeout=900)
        self.welcome_title = discord.ui.TextInput(label="Welcome title", default=cfg.welcome_title, max_length=200)
        self.welcome_message = discord.ui.TextInput(
            label="Welcome message", style=discord.TextStyle.paragraph, default=cfg.welcome_message, max_length=2000,
            placeholder="Variables: {user} {username} {server} {member_count}",
        )
        self.goodbye_message = discord.ui.TextInput(
            label="Goodbye message (empty = none)", style=discord.TextStyle.paragraph,
            default=cfg.goodbye_message, max_length=1000, required=False,
        )
        self.rules_text = discord.ui.TextInput(
            label="Rules (shown when verifying)", style=discord.TextStyle.paragraph,
            default=cfg.rules_text, max_length=1000, required=False,
        )
        for item in (self.welcome_title, self.welcome_message, self.goodbye_message, self.rules_text):
            self.add_item(item)

    @guarded
    async def on_submit(self, interaction: discord.Interaction):
        await save(interaction, {
            "welcome_title": self.welcome_title.value.strip(),
            "welcome_message": self.welcome_message.value.strip(),
            "goodbye_message": self.goodbye_message.value.strip(),
            "rules_text": self.rules_text.value.strip(),
        }, "✏️ Messages saved")


class StepModal(discord.ui.Modal):
    def __init__(self, number: int | None, channel_id: int | None, title: str = "", body: str = ""):
        super().__init__(title="Edit tour step" if number else "New tour step", timeout=900)
        self.number, self.channel_id = number, channel_id
        self.step_title = discord.ui.TextInput(label="Title", default=title or None, max_length=200)
        self.body = discord.ui.TextInput(
            label="Text", style=discord.TextStyle.paragraph, default=body or None, max_length=2000,
            placeholder="Variables: {user} {username} {server} {member_count}",
        )
        self.add_item(self.step_title)
        self.add_item(self.body)

    @guarded
    async def on_submit(self, interaction: discord.Interaction):
        store = get_store(interaction.client)
        gid = interaction.guild_id
        try:
            if self.number:
                if not await store.update_step(gid, self.number, self.step_title.value, self.body.value, self.channel_id):
                    await reply(interaction, f"❌ There is no step {self.number}.")
                    return
            else:
                await store.add_step(gid, self.step_title.value, self.body.value, self.channel_id)
        except ValueError as e:
            await reply(interaction, f"❌ {e}")
            return
        await reply(interaction, await tour_list(store, gid))


async def tour_list(store: Store, guild_id: int) -> str:
    steps = await store.list_steps(guild_id)
    if not steps:
        return "The tour has no steps yet. Add one with `/onboarding tour action:add`."
    return "🗺️ **Tour steps**\n" + "\n".join(
        f"`{s.position + 1}.` **{s.title}**" + (f" → <#{s.channel_id}>" if s.channel_id else "") for s in steps
    )


class ResetView(discord.ui.View):
    def __init__(self, admin_id: int):
        super().__init__(timeout=60)
        self.admin_id = admin_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.admin_id

    @discord.ui.button(label="Yes, delete everything", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, _button: discord.ui.Button):
        store = get_store(interaction.client)
        await store.reset_guild(interaction.guild_id)
        await record(store, interaction.guild, None, interaction.user, "settings_reset")
        self.stop()
        await interaction.response.edit_message(
            content="🗑️ Onboarding was reset for this server. Run `/onboarding setup` to start again.", view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, _button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Nothing was changed.", view=None)


@app_commands.guild_only()
@app_commands.default_permissions(manage_guild=True)
class OnboardingAdmin(app_commands.Group, name="onboarding", description="Set up how new members are welcomed"):

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        # Discord hides the commands from others, but the permission is checked here again.
        member = interaction.user
        if interaction.guild is None or not getattr(member, "guild_permissions", None) \
                or not member.guild_permissions.manage_guild:
            await reply(interaction, "❌ You need the Manage Server permission to change onboarding.")
            return False
        return True

    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.exception("Onboarding admin command failed", exc_info=error)
        try:
            await reply(interaction, "❌ Something went wrong. Nothing more was changed.")
        except discord.HTTPException:
            pass

    @app_commands.command(name="setup", description="Turn on onboarding for this server")
    @app_commands.describe(
        welcome_channel="Where welcome messages go", mode="Welcome in the channel, by DM, or both",
        join_role="Role given to every new member as soon as they join",
        verification="Make newcomers verify before they see every channel",
        newcomer_role="Role given on join until verified (needed for verification)",
        verified_role="Role given after verification", verification_channel="Where the 'Verify me' button is posted",
        log_channel="Where important onboarding events are reported to moderators",
    )
    async def setup(
            self, interaction: discord.Interaction, welcome_channel: discord.TextChannel | None = None,
            mode: MODES = "channel", join_role: discord.Role | None = None, verification: bool = False,
            newcomer_role: discord.Role | None = None, verified_role: discord.Role | None = None,
            verification_channel: discord.TextChannel | None = None, log_channel: discord.TextChannel | None = None,
    ):
        changes = {"enabled": True, "welcome_mode": mode, "verification_enabled": verification}
        for key, value in (("welcome_channel_id", welcome_channel), ("join_role_id", join_role),
                           ("newcomer_role_id", newcomer_role),
                           ("verified_role_id", verified_role), ("verification_channel_id", verification_channel),
                           ("log_channel_id", log_channel)):
            if value is not None:
                changes[key] = value.id
        await save(interaction, changes, "✅ Onboarding is set up")

    @app_commands.command(name="configure", description="Change onboarding settings (only the options you fill in)")
    @app_commands.describe(
        enabled="Turn onboarding on or off", color="Embed colour, like #5865F2", card="Attach the welcome card image",
        join_role="Role given to every new member as soon as they join",
        cooldown_minutes="Wait after too many wrong verification attempts",
        clear="Remove a channel or role setting",
    )
    async def configure(
            self, interaction: discord.Interaction, enabled: bool | None = None,
            welcome_channel: discord.TextChannel | None = None, mode: MODES | None = None,
            join_role: discord.Role | None = None, color: str | None = None, card: bool | None = None,
            goodbye_channel: discord.TextChannel | None = None,
            log_channel: discord.TextChannel | None = None, tour_mode: TOUR_MODES | None = None,
            verification: bool | None = None, newcomer_role: discord.Role | None = None,
            verified_role: discord.Role | None = None, verification_channel: discord.TextChannel | None = None,
            require_rules: bool | None = None, max_attempts: app_commands.Range[int, 1, 10] | None = None,
            cooldown_minutes: app_commands.Range[int, 1, 1440] | None = None,
            clear: Literal["goodbye_channel", "join_role", "log_channel", "verified_role",
                           "welcome_channel"] | None = None,
    ):
        changes = {}
        if color is not None:
            value = parse_colour(color)
            if value is None:
                await reply(interaction, "❌ The colour must look like #5865F2.")
                return
            changes["welcome_color"] = value
        simple = {"enabled": enabled, "welcome_mode": mode, "welcome_card": card, "tour_mode": tour_mode,
                  "verification_enabled": verification, "require_rules": require_rules, "max_attempts": max_attempts}
        changes.update({k: v for k, v in simple.items() if v is not None})
        ids = {"welcome_channel_id": welcome_channel, "join_role_id": join_role,
               "goodbye_channel_id": goodbye_channel, "log_channel_id": log_channel,
               "newcomer_role_id": newcomer_role, "verified_role_id": verified_role,
               "verification_channel_id": verification_channel}
        changes.update({k: v.id for k, v in ids.items() if v is not None})
        if cooldown_minutes is not None:
            changes["cooldown_seconds"] = cooldown_minutes * 60
        if clear:
            changes[f"{clear}_id"] = None
        if not changes:
            await reply(interaction, "Fill in at least one option. Use `/onboarding messages` for the texts.")
            return
        await save(interaction, changes, "⚙️ Settings saved")

    @app_commands.command(name="messages", description="Edit the welcome, goodbye and rules texts")
    async def messages(self, interaction: discord.Interaction):
        cfg = await get_store(interaction.client).ensure_config(interaction.guild_id)
        await interaction.response.send_modal(MessagesModal(cfg))

    @app_commands.command(name="preview", description="See the welcome message and menus as a new member would")
    async def preview(self, interaction: discord.Interaction):
        from bot.onboarding.interests import picker
        from bot.onboarding.verification import panel
        from bot.onboarding.welcome import build_welcome

        await interaction.response.defer(ephemeral=True, thinking=True)
        store = get_store(interaction.client)
        cfg = await store.ensure_config(interaction.guild_id)
        member = interaction.user
        await interaction.followup.send("👀 **Preview** (the buttons work, and act on your own account):",
                                        ephemeral=True, **await build_welcome(store, cfg, member))
        built = await picker(store, member)
        if built:
            embed, view = built
            await interaction.followup.send(embed=embed, view=view, ephemeral=True)
        if cfg.verification_enabled:
            embed, view = panel(cfg, interaction.guild)
            await interaction.followup.send("Verification channel message:", embed=embed, view=view, ephemeral=True)

    @app_commands.command(name="tour", description="Manage the server tour steps")
    @app_commands.describe(step="Step number (for edit and remove)", channel="Channel this step points to")
    async def tour(self, interaction: discord.Interaction, action: Literal["list", "add", "edit", "remove"],
                   step: app_commands.Range[int, 1, 50] | None = None,
                   channel: discord.abc.GuildChannel | None = None):
        store = get_store(interaction.client)
        gid = interaction.guild_id
        if action == "list":
            await reply(interaction, await tour_list(store, gid))
        elif action == "add":
            await interaction.response.send_modal(StepModal(None, channel.id if channel else None))
        elif action == "edit":
            steps = await store.list_steps(gid)
            if step is None or step > len(steps):
                await reply(interaction, "❌ Give the number of an existing step (see `action:list`).")
                return
            current = steps[step - 1]
            channel_id = channel.id if channel else current.channel_id
            await interaction.response.send_modal(StepModal(step, channel_id, current.title, current.body))
        else:
            if step is None or not await store.remove_step(gid, step):
                await reply(interaction, "❌ Give the number of an existing step (see `action:list`).")
                return
            await reply(interaction, await tour_list(store, gid))

    @app_commands.command(name="interests", description="Manage the interests members can pick, and their roles")
    @app_commands.describe(name="Interest name, e.g. Gaming", role="Role given for this interest",
                           emoji="Emoji shown in the menu", description="Short text shown in the menu")
    @app_commands.autocomplete(name=interest_names)
    async def interests(self, interaction: discord.Interaction, action: LIST_ADD_REMOVE,
                        name: app_commands.Range[str, 1, 80] | None = None, role: discord.Role | None = None,
                        emoji: str | None = None, description: app_commands.Range[str, 1, 100] | None = None):
        store = get_store(interaction.client)
        guild = interaction.guild
        if action == "add":
            if not name or role is None:
                await reply(interaction, "❌ Give a name and a role.")
                return
            problem = role_problem(guild, role)
            if problem:
                await reply(interaction, f"❌ I can't hand out this role: {problem}.")
                return
            if not valid_emoji(emoji):
                await reply(interaction, "❌ That emoji isn't valid. Use one emoji, like 🎮, or a server emoji.")
                return
            try:
                await store.add_interest(guild.id, name, role.id, emoji.strip() if emoji else None, description)
            except ValueError as e:
                await reply(interaction, f"❌ {e}")
                return
        elif action == "remove":
            if not name or not await store.remove_interest(guild.id, name):
                await reply(interaction, "❌ There is no interest with that name.")
                return
        items = await store.list_interests(guild.id)
        text = "\n".join(f"{i.emoji or '•'} **{i.label}** → <@&{i.role_id}>" for i in items) or "No interests yet."
        await reply(interaction, f"🎯 **Interests**\n{text}")

    @app_commands.command(name="recommendations", description="Choose which channels to recommend for each interest")
    @app_commands.describe(interest="An interest, or 'general' for members without interests",
                           channel="Channel to recommend", description="Short text next to the channel")
    @app_commands.autocomplete(interest=interest_or_general)
    async def recommendations(self, interaction: discord.Interaction, action: LIST_ADD_REMOVE,
                              interest: str | None = None, channel: discord.abc.GuildChannel | None = None,
                              description: app_commands.Range[str, 1, 100] | None = None):
        store = get_store(interaction.client)
        gid = interaction.guild_id
        if action != "list":
            if not interest or channel is None or isinstance(channel, discord.CategoryChannel):
                await reply(interaction, "❌ Give an interest (or 'general') and a channel (not a category).")
                return
            interest_id = None
            if interest.lower() != "general":
                found = await store.find_interest(gid, interest)
                if found is None:
                    await reply(interaction, "❌ There is no interest with that name.")
                    return
                interest_id = found.id
            if action == "add":
                await store.add_recommendation(gid, interest_id, channel.id, description)
            elif not await store.remove_recommendation(gid, interest_id, channel.id):
                await reply(interaction, "❌ That channel wasn't recommended for this interest.")
                return
        rows = await store.all_recommendations(gid)
        text = "\n".join(f"**{label}** → <#{cid}>" + (f" · {desc}" if desc else "") for label, cid, desc in rows)
        await reply(interaction, f"🧭 **Recommendations**\n{text or 'None yet.'}")

    @app_commands.command(name="questions", description="Questions asked when verifying (up to 3)")
    @app_commands.describe(question="Shown in the form (45 characters max)",
                           answers="Accepted answers separated by |, e.g. blue|bleu", number="Question number to remove")
    async def questions(self, interaction: discord.Interaction, action: LIST_ADD_REMOVE,
                        question: app_commands.Range[str, 1, 45] | None = None,
                        answers: app_commands.Range[str, 1, 200] | None = None,
                        number: app_commands.Range[int, 1, 3] | None = None):
        store = get_store(interaction.client)
        gid = interaction.guild_id
        if action == "add":
            if not question or not answers or not any(a.strip() for a in answers.split("|")):
                await reply(interaction, "❌ Give a question and at least one accepted answer.")
                return
            try:
                await store.add_question(gid, question.strip(), answers.strip())
            except ValueError as e:
                await reply(interaction, f"❌ {e}")
                return
        elif action == "remove":
            if number is None or not await store.remove_question(gid, number):
                await reply(interaction, "❌ Give the number of an existing question.")
                return
        items = await store.list_questions(gid)
        text = "\n".join(f"`{q.position + 1}.` {q.question} → ||{q.answers}||" for q in items)
        await reply(interaction, f"❓ **Verification questions**\n{text or 'None: verifying only needs the rules.'}")

    @app_commands.command(name="panel", description="Post the 'Verify me' message again")
    async def panel_cmd(self, interaction: discord.Interaction):
        store = get_store(interaction.client)
        cfg = await store.ensure_config(interaction.guild_id)
        if not cfg.verification_enabled:
            await reply(interaction, "Verification is off. Turn it on with `/onboarding configure verification:True`.")
            return
        await reply(interaction, await post_panel(store, interaction.guild, cfg))

    @app_commands.command(name="status", description="Show the settings, statistics and anything to fix")
    async def status(self, interaction: discord.Interaction):
        store = get_store(interaction.client)
        guild = interaction.guild
        cfg = await store.ensure_config(guild.id)
        stats = await store.stats(guild.id)
        embed = summary_embed(cfg, guild, "📊 Onboarding status")
        week = stats["events_7d"]
        embed.add_field(
            name="Members",
            value=f"welcomed {stats['welcomed']} · verified {stats['verified']} · finished the tour {stats['toured']}",
            inline=False,
        )
        embed.add_field(
            name="Last 7 days",
            value=(f"joins welcomed {week.get('welcomed', 0)} · verified {week.get('verified', 0)} · "
                   f"failed attempts {week.get('verification_failed', 0)} · "
                   f"left before verifying {week.get('left_unverified', 0)}"),
            inline=False,
        )
        if stats["interests"]:
            embed.add_field(name="Interests", value=", ".join(f"{label} ({n})" for label, n in stats["interests"])[:1024],
                            inline=False)
        notes = await warnings(store, guild, cfg)
        if notes:
            embed.add_field(name="⚠️ To check", value="\n".join(f"• {n}" for n in notes)[:1024], inline=False)
        await reply(interaction, embed=embed)

    @app_commands.command(name="reset", description="Delete all onboarding settings of this server")
    async def reset(self, interaction: discord.Interaction):
        await reply(interaction, "⚠️ This deletes every onboarding setting, interest, tour step and member progress "
                                 "of this server. Roles already given stay. Are you sure?",
                    view=ResetView(interaction.user.id))
