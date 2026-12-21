"""New member verification: a newcomer role on join, a 'Verify me' button, optional rules and questions.

Nothing here trusts the button or the form: every step re-reads the member, the settings and the
attempt count from the database, and a member counts as verified only after Discord accepted the
role changes.
"""
import asyncio
import logging
import time

import discord

from bot.onboarding.common import colour_of, get_store, guarded, record, reply, resolve_member
from bot.onboarding.safety import safe_role
from bot.onboarding.store import GuildConfig, MemberState, Question, Store

log = logging.getLogger(__name__)

_locks: dict[tuple[int, int], asyncio.Lock] = {}


def _lock(guild_id: int, user_id: int) -> asyncio.Lock:
    """One verification at a time per member, so double clicks can't run it twice."""
    if len(_locks) > 5000:
        for key in [k for k, lock in _locks.items() if not lock.locked()]:
            del _locks[key]
    return _locks.setdefault((guild_id, user_id), asyncio.Lock())


def is_verified(cfg: GuildConfig, member: discord.Member, state: MemberState | None) -> bool:
    if cfg.newcomer_role_id and member.get_role(cfg.newcomer_role_id):
        return False
    if cfg.verified_role_id:
        return member.get_role(cfg.verified_role_id) is not None
    return bool(state and state.verified_at)


def wait_left(cfg: GuildConfig, state: MemberState, now: float | None = None) -> int:
    """Seconds before this member may try again (0 when they can try now)."""
    if state.attempts < cfg.max_attempts or not state.last_attempt_at:
        return 0
    return max(0, int(state.last_attempt_at + cfg.cooldown_seconds - (now or time.time())))


async def add_newcomer_role(store: Store, cfg: GuildConfig, member: discord.Member) -> bool:
    role, problem = safe_role(member.guild, cfg.newcomer_role_id)
    if problem:
        await record(store, member.guild, cfg, member, "newcomer_role_failed", problem, notify=True)
        return False
    if member.get_role(role.id):
        return True
    try:
        await member.add_roles(role, reason="Onboarding: waiting for verification")
    except discord.HTTPException as e:
        await record(store, member.guild, cfg, member, "newcomer_role_failed", str(e), notify=True)
        return False
    await record(store, member.guild, cfg, member, "newcomer_role_added")
    return True


async def grant(store: Store, cfg: GuildConfig, member: discord.Member) -> tuple[bool, str]:
    """Swap the newcomer role for the verified role, then add the interest roles chosen meanwhile."""
    guild = member.guild
    verified_role = newcomer_role = None
    if cfg.verified_role_id:
        verified_role, problem = safe_role(guild, cfg.verified_role_id)
        if problem:
            await record(store, guild, cfg, member, "verification_misconfigured", f"verified role: {problem}", notify=True)
            return False, "❌ Verification isn't set up correctly. The moderators were told; please try again later."
    if cfg.newcomer_role_id:
        newcomer_role, problem = safe_role(guild, cfg.newcomer_role_id)
        if problem:
            await record(store, guild, cfg, member, "verification_misconfigured", f"newcomer role: {problem}", notify=True)
            return False, "❌ Verification isn't set up correctly. The moderators were told; please try again later."

    try:
        if verified_role and not member.get_role(verified_role.id):
            await member.add_roles(verified_role, reason="Onboarding: verified")
        if newcomer_role and member.get_role(newcomer_role.id):
            await member.remove_roles(newcomer_role, reason="Onboarding: verified")
    except discord.HTTPException as e:
        await record(store, guild, cfg, member, "verification_failed", f"role change refused: {e}", notify=True)
        return False, "❌ I couldn't update your roles, so you're not verified yet. The moderators were told."

    await store.mark_verified(guild.id, member.id)
    await record(store, guild, cfg, member, "verified", notify=True)

    message = "✅ You're verified. Welcome aboard!"
    saved = set(await store.get_member_interests(guild.id, member.id))
    if saved:
        from bot.onboarding.interests import sync_interest_roles

        interests = await store.list_interests(guild.id)
        try:
            _, _, problems = await sync_interest_roles(member, interests, saved)
        except discord.HTTPException as e:
            problems = [(None, str(e))]
        if problems:
            detail = "; ".join(f"{getattr(i, 'label', 'interests')}: {p}" for i, p in problems)
            await record(store, guild, cfg, member, "interest_role_problem", detail, notify=True)
            message += "\n⚠️ Some of your interest roles couldn't be added; the moderators were told."
        else:
            message += " Your interest roles were added too."
    return True, message


async def check_answers(store: Store, guild_id: int, asked: list[Question], answers: dict[int, str],
                        rules_ok: bool, cfg: GuildConfig) -> str | None:
    """None when everything is right, otherwise what was wrong (without revealing the answers)."""
    if cfg.require_rules and not rules_ok:
        return "You need to accept the rules."
    current = {q.id: q for q in await store.list_questions(guild_id)}
    if {q.id for q in asked} != set(current):
        return "The questions changed while you were answering. Please open the form again."
    wrong = sum(1 for q in current.values() if not q.accepts(answers.get(q.id, "")))
    if wrong:
        return f"{wrong} answer{'s are' if wrong > 1 else ' is'} not right."
    return None


async def finish_attempt(interaction: discord.Interaction, member: discord.Member, problem: str | None) -> None:
    store = get_store(interaction.client)
    guild = member.guild
    async with _lock(guild.id, member.id):
        cfg = await store.get_config(guild.id)
        if cfg is None or not cfg.verification_enabled:
            await reply(interaction, "Verification is turned off on this server.")
            return
        state = await store.ensure_member(guild.id, member.id)
        if is_verified(cfg, member, state):
            await reply(interaction, "✅ You're already verified.")
            return
        wait = wait_left(cfg, state)
        if wait:
            await reply(interaction, f"⏳ Too many attempts. Try again in {max(1, wait // 60)} minute(s).")
            return

        if problem:
            if state.attempts >= cfg.max_attempts:  # the cool-down is over: start a new series of attempts
                await store.reset_attempts(guild.id, member.id)
            state = await store.record_failed_attempt(guild.id, member.id)
            left = cfg.max_attempts - state.attempts
            await record(store, guild, cfg, member, "verification_failed", problem, notify=left <= 0)
            if left <= 0:
                await reply(interaction, f"❌ {problem} Too many attempts: try again in "
                                         f"{max(1, cfg.cooldown_seconds // 60)} minute(s).")
            else:
                await reply(interaction, f"❌ {problem} You have {left} attempt(s) left.")
            return

        ok, message = await grant(store, cfg, member)
        await reply(interaction, message)


class VerifyModal(discord.ui.Modal):
    def __init__(self, guild_id: int, cfg: GuildConfig, questions: list[Question], server_name: str, *, checkbox: bool = True):
        super().__init__(title=f"Verify · {server_name}"[:45], timeout=900)
        self.guild_id = guild_id
        self.questions = questions
        self.rules_box: discord.ui.Checkbox | None = None
        self.rules_text: discord.ui.TextInput | None = None
        self.answers: dict[int, discord.ui.TextInput] = {}

        if cfg.require_rules:
            if checkbox:
                self.rules_box = discord.ui.Checkbox()
                self.add_item(discord.ui.Label(
                    text="I have read and accept the rules", description=cfg.rules_text[:100] or None,
                    component=self.rules_box,
                ))
            else:
                self.rules_text = discord.ui.TextInput(placeholder="Type: I agree", max_length=20)
                self.add_item(discord.ui.Label(text="Type 'I agree' to accept the rules", component=self.rules_text))
        for q in questions:
            field = discord.ui.TextInput(max_length=100)
            self.answers[q.id] = field
            self.add_item(discord.ui.Label(text=q.question[:45], component=field))

    def rules_accepted(self) -> bool:
        if self.rules_box is not None:
            return bool(self.rules_box.value)
        if self.rules_text is not None:
            return " ".join(self.rules_text.value.split()).casefold() == "i agree"
        return True

    @guarded
    async def on_submit(self, interaction: discord.Interaction):
        member = await resolve_member(interaction, self.guild_id)
        if member is None:
            await reply(interaction, "❌ You're no longer a member of that server.")
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        store = get_store(interaction.client)
        cfg = await store.get_config(self.guild_id)
        if cfg is None:
            await reply(interaction, "Verification is turned off on this server.")
            return
        answers = {qid: field.value for qid, field in self.answers.items()}
        problem = await check_answers(store, self.guild_id, self.questions, answers, self.rules_accepted(), cfg)
        await finish_attempt(interaction, member, problem)


async def start(interaction: discord.Interaction, member: discord.Member) -> None:
    store = get_store(interaction.client)
    guild = member.guild
    cfg = await store.get_config(guild.id)
    if cfg is None or not cfg.verification_enabled:
        await reply(interaction, "Verification is turned off on this server.")
        return
    state = await store.ensure_member(guild.id, member.id)
    if is_verified(cfg, member, state):
        await reply(interaction, "✅ You're already verified.")
        return
    wait = wait_left(cfg, state)
    if wait:
        await reply(interaction, f"⏳ Too many attempts. Try again in {max(1, wait // 60)} minute(s).")
        return

    from bot.onboarding.tour import TourButton, tour_required

    steps = await store.list_steps(guild.id)
    if tour_required(cfg, steps) and not state.tour_done_at:
        view = discord.ui.View(timeout=None)
        view.add_item(TourButton(guild.id, "start"))
        await reply(interaction, "🗺️ Please finish the server tour first, then come back to verify.", view=view)
        return

    questions = await store.list_questions(guild.id)
    if not cfg.require_rules and not questions:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await finish_attempt(interaction, member, None)
        return

    try:
        await interaction.response.send_modal(VerifyModal(guild.id, cfg, questions, guild.name))
    except discord.HTTPException:
        # Older Discord apps may not know checkboxes: fall back to typing "I agree".
        if interaction.response.is_done():
            raise
        log.warning("Verification form with a checkbox was refused; using the text version")
        await interaction.response.send_modal(VerifyModal(guild.id, cfg, questions, guild.name, checkbox=False))


def panel(cfg: GuildConfig, guild: discord.Guild) -> tuple[discord.Embed, discord.ui.View]:
    embed = discord.Embed(
        title=f"🔐 Welcome to {guild.name}",
        description="To keep the server safe, new members verify before they can see every channel.\n"
                    "Press **Verify me** below. I will never ask for your password or any login code.",
        colour=colour_of(cfg),
    )
    if cfg.require_rules and cfg.rules_text:
        embed.add_field(name="📜 Rules", value=cfg.rules_text[:1024], inline=False)
    view = discord.ui.View(timeout=None)
    view.add_item(VerifyButton(guild.id))
    return embed, view


class VerifyButton(discord.ui.DynamicItem[discord.ui.Button], template=r"onb:verify:(?P<guild>[0-9]+)"):
    def __init__(self, guild_id: int):
        super().__init__(discord.ui.Button(
            label="Verify me", emoji="✅", style=discord.ButtonStyle.success, custom_id=f"onb:verify:{guild_id}",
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
        await start(interaction, member)
