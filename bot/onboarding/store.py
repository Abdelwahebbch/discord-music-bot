"""All onboarding SQL. Every query is filtered on the server (guild) id, so servers never see each other's data."""
import logging
import time
from dataclasses import dataclass, fields
from pathlib import Path

import aiosqlite

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
MAX_INTERESTS = 25  # a Discord select menu holds at most 25 options
MAX_QUESTIONS = 3
MAX_TOUR_STEPS = 15


@dataclass
class GuildConfig:
    guild_id: int
    enabled: bool
    welcome_channel_id: int | None
    welcome_mode: str
    welcome_title: str
    welcome_message: str
    welcome_color: int
    welcome_card: bool
    goodbye_channel_id: int | None
    goodbye_message: str
    log_channel_id: int | None
    tour_mode: str
    verification_enabled: bool
    newcomer_role_id: int | None
    verified_role_id: int | None
    verification_channel_id: int | None
    join_role_id: int | None
    require_rules: bool
    rules_text: str
    max_attempts: int
    cooldown_seconds: int
    updated_at: int


CONFIG_COLUMNS = {f.name for f in fields(GuildConfig)} - {"guild_id", "updated_at"}
BOOL_COLUMNS = {"enabled", "welcome_card", "verification_enabled", "require_rules"}


@dataclass
class Interest:
    id: int
    label: str
    emoji: str | None
    description: str | None
    role_id: int


@dataclass
class TourStep:
    id: int
    position: int
    title: str
    body: str
    channel_id: int | None


@dataclass
class Question:
    id: int
    position: int
    question: str
    answers: str

    def accepts(self, answer: str) -> bool:
        given = " ".join(answer.split()).casefold()
        return any(given == " ".join(a.split()).casefold() for a in self.answers.split("|") if a.strip())


@dataclass
class MemberState:
    guild_id: int
    user_id: int
    joined_at: int
    welcomed_at: int | None
    tour_step: int
    tour_done_at: int | None
    verified_at: int | None
    attempts: int
    last_attempt_at: int | None


class Store:
    def __init__(self, path: str):
        self.path = path
        self.db: aiosqlite.Connection | None = None

    async def open(self) -> None:
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.execute("PRAGMA foreign_keys = ON")
        await self.db.execute("PRAGMA journal_mode = WAL")
        await self.db.execute("PRAGMA busy_timeout = 5000")
        await self._migrate()

    async def close(self) -> None:
        if self.db is not None:
            await self.db.close()
            self.db = None

    async def _migrate(self) -> None:
        await self.db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)")
        async with self.db.execute("SELECT version FROM schema_migrations") as cur:
            applied = {row[0] async for row in cur}
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version in applied:
                continue
            log.info("Applying onboarding migration %s", path.name)
            # executescript runs the whole file and commits; the version is recorded right after.
            await self.db.executescript(path.read_text(encoding="utf-8"))
            await self.db.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
            await self.db.commit()

    async def _one(self, sql: str, params: tuple = ()) -> aiosqlite.Row | None:
        async with self.db.execute(sql, params) as cur:
            return await cur.fetchone()

    async def _all(self, sql: str, params: tuple = ()) -> list[aiosqlite.Row]:
        async with self.db.execute(sql, params) as cur:
            return list(await cur.fetchall())

    async def _write(self, sql: str, params: tuple = ()) -> int:
        cur = await self.db.execute(sql, params)
        await self.db.commit()
        return cur.rowcount

    # --- server settings ---

    async def get_config(self, guild_id: int) -> GuildConfig | None:
        row = await self._one("SELECT * FROM guild_config WHERE guild_id = ?", (guild_id,))
        if row is None:
            return None
        data = dict(row)
        for name in BOOL_COLUMNS:
            data[name] = bool(data[name])
        return GuildConfig(**data)

    async def ensure_config(self, guild_id: int) -> GuildConfig:
        await self._write("INSERT OR IGNORE INTO guild_config (guild_id) VALUES (?)", (guild_id,))
        return await self.get_config(guild_id)

    async def update_config(self, guild_id: int, **values) -> GuildConfig:
        unknown = set(values) - CONFIG_COLUMNS
        if unknown:
            raise ValueError(f"Unknown settings: {', '.join(sorted(unknown))}")
        await self.ensure_config(guild_id)
        if values:
            columns = ", ".join(f"{name} = ?" for name in values)
            params = tuple(int(v) if isinstance(v, bool) else v for v in values.values())
            await self._write(
                f"UPDATE guild_config SET {columns}, updated_at = unixepoch() WHERE guild_id = ?",
                params + (guild_id,),
            )
        return await self.get_config(guild_id)

    async def reset_guild(self, guild_id: int) -> None:
        for table in ("member_interests", "interests", "general_channels", "tour_steps",
                      "verification_questions", "member_onboarding", "guild_config"):
            await self.db.execute(f"DELETE FROM {table} WHERE guild_id = ?", (guild_id,))
        await self.db.commit()

    # --- interests and recommendations ---

    async def list_interests(self, guild_id: int) -> list[Interest]:
        rows = await self._all(
            "SELECT id, label, emoji, description, role_id FROM interests WHERE guild_id = ? ORDER BY position, id",
            (guild_id,),
        )
        return [Interest(**dict(r)) for r in rows]

    async def find_interest(self, guild_id: int, label: str) -> Interest | None:
        row = await self._one(
            "SELECT id, label, emoji, description, role_id FROM interests WHERE guild_id = ? AND label = ? COLLATE NOCASE",
            (guild_id, label.strip()),
        )
        return Interest(**dict(row)) if row else None

    async def add_interest(self, guild_id: int, label: str, role_id: int, emoji: str | None, description: str | None) -> Interest:
        count = (await self._one("SELECT COUNT(*) FROM interests WHERE guild_id = ?", (guild_id,)))[0]
        if count >= MAX_INTERESTS:
            raise ValueError(f"A server can have at most {MAX_INTERESTS} interests.")
        try:
            await self._write(
                "INSERT INTO interests (guild_id, label, emoji, description, role_id, position) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, label.strip(), emoji, description, role_id, count),
            )
        except aiosqlite.IntegrityError:
            raise ValueError("An interest with this name or this role already exists.") from None
        return await self.find_interest(guild_id, label)

    async def remove_interest(self, guild_id: int, label: str) -> bool:
        return await self._write(
            "DELETE FROM interests WHERE guild_id = ? AND label = ? COLLATE NOCASE", (guild_id, label.strip())
        ) > 0

    async def add_recommendation(self, guild_id: int, interest_id: int | None, channel_id: int, description: str | None) -> None:
        if interest_id is None:
            await self._write(
                "INSERT INTO general_channels (guild_id, channel_id, description) VALUES (?, ?, ?) "
                "ON CONFLICT (guild_id, channel_id) DO UPDATE SET description = excluded.description",
                (guild_id, channel_id, description),
            )
            return
        owner = await self._one("SELECT 1 FROM interests WHERE id = ? AND guild_id = ?", (interest_id, guild_id))
        if owner is None:
            raise ValueError("Unknown interest.")
        await self._write(
            "INSERT INTO interest_channels (interest_id, channel_id, description) VALUES (?, ?, ?) "
            "ON CONFLICT (interest_id, channel_id) DO UPDATE SET description = excluded.description",
            (interest_id, channel_id, description),
        )

    async def remove_recommendation(self, guild_id: int, interest_id: int | None, channel_id: int) -> bool:
        if interest_id is None:
            return await self._write(
                "DELETE FROM general_channels WHERE guild_id = ? AND channel_id = ?", (guild_id, channel_id)
            ) > 0
        return await self._write(
            "DELETE FROM interest_channels WHERE channel_id = ? AND interest_id IN "
            "(SELECT id FROM interests WHERE id = ? AND guild_id = ?)",
            (channel_id, interest_id, guild_id),
        ) > 0

    async def recommendations(self, guild_id: int, interest_ids: list[int]) -> list[tuple[int, str | None]]:
        """Channels for these interests, in interest order, duplicates included (the caller merges them)."""
        if not interest_ids:
            return []
        marks = ", ".join("?" for _ in interest_ids)
        rows = await self._all(
            "SELECT c.channel_id, c.description FROM interest_channels c JOIN interests i ON i.id = c.interest_id "
            f"WHERE i.guild_id = ? AND i.id IN ({marks}) ORDER BY i.position, i.id, c.rowid",
            (guild_id, *interest_ids),
        )
        return [(r["channel_id"], r["description"]) for r in rows]

    async def general_channels(self, guild_id: int) -> list[tuple[int, str | None]]:
        rows = await self._all(
            "SELECT channel_id, description FROM general_channels WHERE guild_id = ? ORDER BY rowid", (guild_id,)
        )
        return [(r["channel_id"], r["description"]) for r in rows]

    async def all_recommendations(self, guild_id: int) -> list[tuple[str, int, str | None]]:
        rows = await self._all(
            "SELECT i.label, c.channel_id, c.description FROM interest_channels c JOIN interests i ON i.id = c.interest_id "
            "WHERE i.guild_id = ? ORDER BY i.position, i.id, c.rowid",
            (guild_id,),
        )
        general = await self.general_channels(guild_id)
        return [(r["label"], r["channel_id"], r["description"]) for r in rows] + [("general", c, d) for c, d in general]

    # --- tour ---

    async def list_steps(self, guild_id: int) -> list[TourStep]:
        rows = await self._all(
            "SELECT id, position, title, body, channel_id FROM tour_steps WHERE guild_id = ? ORDER BY position, id",
            (guild_id,),
        )
        return [TourStep(**dict(r)) for r in rows]

    async def _renumber(self, table: str, guild_id: int) -> None:
        rows = await self._all(f"SELECT id FROM {table} WHERE guild_id = ? ORDER BY position, id", (guild_id,))
        for index, row in enumerate(rows):
            await self.db.execute(f"UPDATE {table} SET position = ? WHERE id = ?", (index, row["id"]))
        await self.db.commit()

    async def add_step(self, guild_id: int, title: str, body: str, channel_id: int | None, position: int | None = None) -> None:
        steps = await self.list_steps(guild_id)
        if len(steps) >= MAX_TOUR_STEPS:
            raise ValueError(f"The tour can have at most {MAX_TOUR_STEPS} steps.")
        index = len(steps) if position is None else max(0, min(position - 1, len(steps)))
        await self.db.execute(
            "UPDATE tour_steps SET position = position + 1 WHERE guild_id = ? AND position >= ?", (guild_id, index)
        )
        await self._write(
            "INSERT INTO tour_steps (guild_id, position, title, body, channel_id) VALUES (?, ?, ?, ?, ?)",
            (guild_id, index, title, body, channel_id),
        )
        await self._renumber("tour_steps", guild_id)

    async def update_step(self, guild_id: int, number: int, title: str, body: str, channel_id: int | None) -> bool:
        return await self._write(
            "UPDATE tour_steps SET title = ?, body = ?, channel_id = ? WHERE guild_id = ? AND position = ?",
            (title, body, channel_id, guild_id, number - 1),
        ) > 0

    async def remove_step(self, guild_id: int, number: int) -> bool:
        removed = await self._write(
            "DELETE FROM tour_steps WHERE guild_id = ? AND position = ?", (guild_id, number - 1)
        ) > 0
        await self._renumber("tour_steps", guild_id)
        return removed

    # --- verification questions ---

    async def list_questions(self, guild_id: int) -> list[Question]:
        rows = await self._all(
            "SELECT id, position, question, answers FROM verification_questions WHERE guild_id = ? ORDER BY position, id",
            (guild_id,),
        )
        return [Question(**dict(r)) for r in rows]

    async def add_question(self, guild_id: int, question: str, answers: str) -> None:
        count = (await self._one("SELECT COUNT(*) FROM verification_questions WHERE guild_id = ?", (guild_id,)))[0]
        if count >= MAX_QUESTIONS:
            raise ValueError(f"You can have at most {MAX_QUESTIONS} questions.")
        await self._write(
            "INSERT INTO verification_questions (guild_id, position, question, answers) VALUES (?, ?, ?, ?)",
            (guild_id, count, question, answers),
        )

    async def remove_question(self, guild_id: int, number: int) -> bool:
        removed = await self._write(
            "DELETE FROM verification_questions WHERE guild_id = ? AND position = ?", (guild_id, number - 1)
        ) > 0
        await self._renumber("verification_questions", guild_id)
        return removed

    # --- members ---

    async def get_member(self, guild_id: int, user_id: int) -> MemberState | None:
        row = await self._one("SELECT * FROM member_onboarding WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        return MemberState(**dict(row)) if row else None

    async def ensure_member(self, guild_id: int, user_id: int) -> MemberState:
        await self._write(
            "INSERT OR IGNORE INTO member_onboarding (guild_id, user_id) VALUES (?, ?)", (guild_id, user_id)
        )
        return await self.get_member(guild_id, user_id)

    async def claim_welcome(self, guild_id: int, user_id: int) -> bool:
        """True only for the first caller after a join: stops duplicate welcomes."""
        await self.ensure_member(guild_id, user_id)
        return await self._write(
            "UPDATE member_onboarding SET welcomed_at = unixepoch() "
            "WHERE guild_id = ? AND user_id = ? AND welcomed_at IS NULL",
            (guild_id, user_id),
        ) == 1

    async def forget_member(self, guild_id: int, user_id: int) -> MemberState | None:
        state = await self.get_member(guild_id, user_id)
        await self.db.execute("DELETE FROM member_interests WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        await self._write("DELETE FROM member_onboarding WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        return state

    async def set_tour_step(self, guild_id: int, user_id: int, step: int, done: bool = False) -> None:
        await self.ensure_member(guild_id, user_id)
        await self._write(
            "UPDATE member_onboarding SET tour_step = ?, "
            "tour_done_at = CASE WHEN ? THEN COALESCE(tour_done_at, unixepoch()) ELSE tour_done_at END "
            "WHERE guild_id = ? AND user_id = ?",
            (step, int(done), guild_id, user_id),
        )

    async def record_failed_attempt(self, guild_id: int, user_id: int) -> MemberState:
        await self.ensure_member(guild_id, user_id)
        await self._write(
            "UPDATE member_onboarding SET attempts = attempts + 1, last_attempt_at = unixepoch() "
            "WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return await self.get_member(guild_id, user_id)

    async def reset_attempts(self, guild_id: int, user_id: int) -> None:
        await self._write(
            "UPDATE member_onboarding SET attempts = 0 WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )

    async def mark_verified(self, guild_id: int, user_id: int) -> None:
        await self.ensure_member(guild_id, user_id)
        await self._write(
            "UPDATE member_onboarding SET verified_at = unixepoch(), attempts = 0 WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )

    async def get_member_interests(self, guild_id: int, user_id: int) -> list[int]:
        rows = await self._all(
            "SELECT m.interest_id FROM member_interests m JOIN interests i ON i.id = m.interest_id "
            "WHERE m.guild_id = ? AND m.user_id = ? AND i.guild_id = ? ORDER BY i.position, i.id",
            (guild_id, user_id, guild_id),
        )
        return [r["interest_id"] for r in rows]

    async def set_member_interests(self, guild_id: int, user_id: int, interest_ids: list[int]) -> None:
        await self.db.execute("DELETE FROM member_interests WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
        await self.db.executemany(
            "INSERT INTO member_interests (guild_id, user_id, interest_id) "
            "SELECT ?, ?, id FROM interests WHERE id = ? AND guild_id = ?",
            [(guild_id, user_id, i, guild_id) for i in interest_ids],
        )
        await self.db.commit()

    # --- events and statistics ---

    async def log_event(self, guild_id: int, user_id: int | None, event: str, detail: str | None = None) -> None:
        await self._write(
            "INSERT INTO onboarding_events (guild_id, user_id, event, detail) VALUES (?, ?, ?, ?)",
            (guild_id, user_id, event, detail),
        )

    async def stats(self, guild_id: int) -> dict:
        since = int(time.time()) - 7 * 24 * 3600
        members = await self._one(
            "SELECT COUNT(*) AS tracked, COUNT(welcomed_at) AS welcomed, COUNT(verified_at) AS verified, "
            "COUNT(tour_done_at) AS toured FROM member_onboarding WHERE guild_id = ?",
            (guild_id,),
        )
        events = await self._all(
            "SELECT event, COUNT(*) AS n FROM onboarding_events WHERE guild_id = ? AND created_at >= ? GROUP BY event",
            (guild_id, since),
        )
        interests = await self._all(
            "SELECT i.label, COUNT(m.user_id) AS n FROM interests i "
            "LEFT JOIN member_interests m ON m.interest_id = i.id AND m.guild_id = i.guild_id "
            "WHERE i.guild_id = ? GROUP BY i.id ORDER BY n DESC, i.position",
            (guild_id,),
        )
        return {
            **dict(members),
            "events_7d": {r["event"]: r["n"] for r in events},
            "interests": [(r["label"], r["n"]) for r in interests],
        }
