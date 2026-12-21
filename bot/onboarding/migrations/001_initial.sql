-- Onboarding: one row of settings per server, and the progress of each member.
-- Times are Unix seconds. Discord ids are 64-bit integers.

CREATE TABLE guild_config (
    guild_id                INTEGER PRIMARY KEY,
    enabled                 INTEGER NOT NULL DEFAULT 0,
    welcome_channel_id      INTEGER,
    welcome_mode            TEXT    NOT NULL DEFAULT 'channel' CHECK (welcome_mode IN ('channel', 'dm', 'both')),
    welcome_title           TEXT    NOT NULL DEFAULT 'Welcome to {server}!',
    welcome_message         TEXT    NOT NULL DEFAULT 'Hi {user}, you are member #{member_count}. Use the buttons below to get started.',
    welcome_color           INTEGER NOT NULL DEFAULT 5793266,
    welcome_card            INTEGER NOT NULL DEFAULT 1,
    goodbye_channel_id      INTEGER,
    goodbye_message         TEXT    NOT NULL DEFAULT '{username} left the server.',
    log_channel_id          INTEGER,
    tour_mode               TEXT    NOT NULL DEFAULT 'optional' CHECK (tour_mode IN ('off', 'optional', 'required')),
    verification_enabled    INTEGER NOT NULL DEFAULT 0,
    newcomer_role_id        INTEGER,
    verified_role_id        INTEGER,
    verification_channel_id INTEGER,
    require_rules           INTEGER NOT NULL DEFAULT 1,
    rules_text              TEXT    NOT NULL DEFAULT 'Be respectful. No spam. Follow the Discord Terms of Service.',
    max_attempts            INTEGER NOT NULL DEFAULT 3,
    cooldown_seconds        INTEGER NOT NULL DEFAULT 600,
    updated_at              INTEGER NOT NULL DEFAULT (unixepoch())
);

CREATE TABLE interests (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id    INTEGER NOT NULL,
    label       TEXT    NOT NULL,
    emoji       TEXT,
    description TEXT,
    role_id     INTEGER NOT NULL,
    position    INTEGER NOT NULL,
    UNIQUE (guild_id, label),
    UNIQUE (guild_id, role_id)
);

-- Channels recommended for an interest.
CREATE TABLE interest_channels (
    interest_id INTEGER NOT NULL REFERENCES interests (id) ON DELETE CASCADE,
    channel_id  INTEGER NOT NULL,
    description TEXT,
    PRIMARY KEY (interest_id, channel_id)
);

-- Channels recommended to members without interests.
CREATE TABLE general_channels (
    guild_id    INTEGER NOT NULL,
    channel_id  INTEGER NOT NULL,
    description TEXT,
    PRIMARY KEY (guild_id, channel_id)
);

CREATE TABLE tour_steps (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    position   INTEGER NOT NULL,
    title      TEXT    NOT NULL,
    body       TEXT    NOT NULL,
    channel_id INTEGER
);
CREATE INDEX tour_steps_guild ON tour_steps (guild_id, position);

CREATE TABLE verification_questions (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    position INTEGER NOT NULL,
    question TEXT    NOT NULL,
    -- Accepted answers, separated by '|', compared without case or surrounding spaces.
    answers  TEXT    NOT NULL
);
CREATE INDEX verification_questions_guild ON verification_questions (guild_id, position);

CREATE TABLE member_onboarding (
    guild_id        INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    joined_at       INTEGER NOT NULL DEFAULT (unixepoch()),
    welcomed_at     INTEGER,
    tour_step       INTEGER NOT NULL DEFAULT 0,
    tour_done_at    INTEGER,
    verified_at     INTEGER,
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_attempt_at INTEGER,
    PRIMARY KEY (guild_id, user_id)
);

-- What each member chose; applied as roles (after verification when it is on).
CREATE TABLE member_interests (
    guild_id    INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    interest_id INTEGER NOT NULL REFERENCES interests (id) ON DELETE CASCADE,
    PRIMARY KEY (guild_id, user_id, interest_id)
);

CREATE TABLE onboarding_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER,
    event      TEXT    NOT NULL,
    detail     TEXT,
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX onboarding_events_guild ON onboarding_events (guild_id, created_at);
