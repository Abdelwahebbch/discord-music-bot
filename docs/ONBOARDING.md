# Smart Welcome & Onboarding

New members get a personal welcome, pick their interests (and the matching roles), take an optional tour,
get channel suggestions, and — if you turn it on — verify before they can see the whole server.
Every server has its own settings, stored in SQLite (`data/onboarding.db`).

## 1. Before you start (Discord side)

1. **Developer Portal → your app → Bot**: *Server Members Intent* must be on (the bot already needs it).
2. **Bot permissions** in your server: View Channels, Send Messages, Embed Links, Attach Files, **Manage Roles**.
3. **Role order** (Server Settings → Roles): drag the bot's role **above** the join, newcomer, verified and interest roles.
   The bot refuses to hand out any role above its own, managed roles, @everyone, and roles with moderator
   permissions (Administrator, Manage Server/Roles/Channels/Messages, Kick, Ban, Timeout…).

## 2. Quick setup

```
/onboarding setup welcome_channel:#welcome mode:channel
/onboarding messages                      → edit the welcome, goodbye and rules texts
/onboarding interests action:add name:Gaming role:@Gaming emoji:🎮
/onboarding interests action:add name:Programming role:@Programming emoji:💻 description:Python, JS, help
/onboarding recommendations action:add interest:Programming channel:#python description:Questions and help
/onboarding recommendations action:add interest:general channel:#general description:Say hi!
/onboarding tour action:add channel:#rules  → a form asks for the title and text
/onboarding preview                       → see it as a new member would
/onboarding status                        → settings, numbers, and anything to fix
```

Texts accept `{user}` (mention), `{username}`, `{server}` and `{member_count}`.
`mode` can be `channel`, `dm` or `both`; when a member's DMs are closed, the welcome goes to the channel.

Members can come back any time with `/interests`, `/discover`, `/tour` and `/verify`.

### Join role

```
/onboarding configure join_role:@Member      → given to every new member as soon as they join
/onboarding configure clear:join_role        → stop giving it
```

- It is given before the welcome, whether verification is on or off, and it stays (verifying doesn't remove it).
- Only new joins get it. For members already in the server: Server Settings → Roles → the role → *Manage Members*
  → *Add Members*.
- If it can't be given (role deleted, moved above the bot's role…), the welcome still goes out and the log channel is told.
- With verification on, it must differ from the newcomer and verified roles, and it must not open the channels newcomers
  shouldn't see: `/onboarding status` checks this together with the newcomer role.

## 3. Verification (optional)

1. Create a **Newcomer** role and a **Member** (verified) role, below the bot's role.
2. Set the channel permissions — this is what really protects the server, not the bot:
   - **Option A** (keeps existing members as they are): on every channel newcomers must not see, deny
     *View Channel* to **Newcomer**. Allow it in #welcome, #rules and #verify.
   - **Option B**: deny *View Channel* to **@everyone** on protected channels and allow it to **Member**.
     Existing members then need the Member role first (Server Settings → Roles → Member → Add members).
3. Turn it on:
   ```
   /onboarding configure verification:True newcomer_role:@Newcomer verified_role:@Member verification_channel:#verify log_channel:#mod-log
   ```
   The bot posts a **Verify me** message in #verify. Post it again with `/onboarding panel`.
4. Optional extras:
   - `/onboarding configure require_rules:True` → members tick "I accept the rules".
   - `/onboarding questions action:add question:What is our server about? answers:coding|programming`
     (up to 3; answers compared without case, several accepted answers separated by `|`).
   - `/onboarding configure tour_mode:required` → the tour must be finished before verifying.
   - `/onboarding configure max_attempts:3 cooldown_minutes:10` → wrong answers lock the form for a while.

`/onboarding status` lists every channel a newcomer could still open: fix those in Discord.
While a member is not verified, the interests they pick are saved but their roles are only added after
verification (an interest role could otherwise open a protected channel).

The bot never asks for passwords, tokens or login codes. There is no CAPTCHA: a reputable CAPTCHA
(hCaptcha, Cloudflare Turnstile) needs a web page and an account with that service, so it isn't included.

## 4. What is logged

Important events go to the log channel (if set) and to the database: verified, failed and locked attempts,
members who leave before verifying, role or channel problems, settings changes. `/onboarding status`
shows the totals of the last 7 days.

## 5. Data and backups

- The database is `./data/onboarding.db` next to `docker-compose.yml` (mounted at `/app/data`).
  Back this folder up with the rest; deleting it erases every server's onboarding settings.
- Migrations in `bot/onboarding/migrations/` run automatically at start-up and only add things.
- `/onboarding reset` deletes one server's settings after a confirmation. Roles already given stay.

## 6. Coming from the old welcome cog

The old welcome card and goodbye message used channel ids written in the code. They are now settings:

```
/onboarding setup welcome_channel:#welcome
/onboarding configure goodbye_channel:#goodbye
/onboarding messages        → goodbye message, e.g. "Barra zammer {username}"
```

## 7. Checklist on a test server

1. A second account joins → one welcome, with the right name and buttons.
2. It picks two interests → both roles; picking one removes the other.
3. Tour: Next, Previous, Finish; Skip is hidden when the tour is required.
4. `/discover` shows only channels that account can open, without duplicates.
5. With verification on: before verifying, it can't see protected channels; after, it gets Member and loses Newcomer.
6. A member without Manage Server doesn't see `/onboarding`.
7. Move the bot's role below an interest role → a clear message, and a note in the log channel.
8. Close the account's DMs with `mode:dm` → the welcome appears in the welcome channel.
