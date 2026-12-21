# NAYZEK-X : 🎵 Discord Music AI Bot

A modern, feature-rich Discord bot built with **discord.py v2**, **Wavelink (Lavalink)** for audio streaming, **Google Gemini AI** for intelligent interactions, and **Pillow** for automated dynamic welcome cards.

---

## 🌟 Key Features

* 🎶 **High-Quality Audio Playback**: Stream music using Lavalink & Wavelink.
* 🤖 **AI-Driven Actions**: Mention the bot (or DM it) and ask in your own words: it plays, queues, loops, changes the volume... through Gemini AI.
* 🧠 **Conversation Memory**: The AI remembers the last 10 exchanges of each channel for 30 minutes and knows what is playing, so "add another one by him" works. `/forget` clears it. The memory is lost when the bot restarts.
* ⚡ **Slash Commands**: `/play`, `/pause`, `/resume`, `/skip`, `/stop`, `/leave`, `/queue`, `/nowplaying`, `/volume`, `/loop`, `/shuffle`, `/remove`, `/clear`, `/forget`.
* 🎛️ **Player Buttons**: Each song posts a "Now playing" message with Pause/Resume, Skip, Stop, Loop and Shuffle buttons, for people in the bot's voice channel.
* 🛟 **Reliability**: Leaves after 1 minute alone in the voice channel or 5 minutes without music, says when a song can't be played, and reconnects by itself when Lavalink restarts.
* 👋 **Smart Welcome & Onboarding**: Personal welcome (channel, DM or both) with the welcome card, interest roles (`/interests`), a guided tour (`/tour`), channel suggestions (`/discover`) and optional verification, all configured per server with `/onboarding`. See [docs/ONBOARDING.md](docs/ONBOARDING.md).
* 🐳 **Docker-Ready**: Fully containerized using `Docker` and `docker-compose`.

---

## 📂 Project Structure

```text
├── bot/
│   ├── main.py              # Bot entry point and command tree sync
│   ├── cogs/
│   │   ├── music.py         # Music commands, events and the Lavalink watchdog
│   │   ├── assistant.py     # Gemini chat (mentions and DMs) with per-channel memory
│   │   └── onboarding.py    # Join/leave events and member onboarding commands
│   ├── onboarding/          # Welcome, interests, tour, recommendations, verification, /onboarding admin
│   │   └── migrations/      # SQLite schema, applied at start-up
│   ├── music/
│   │   └── player.py        # Player with its "Now playing" message and buttons
│   └── IA/
│       ├── aiActions.py     # Gemini client and AI action router
│       ├── Tools.py         # Actions Gemini can call, and its instructions
│       └── memory.py        # Conversation memory per channel
├── data/                    # onboarding.db (created at start-up, not in git)
├── docs/ONBOARDING.md       # Onboarding setup guide
├── assets/
│   ├── background.png       # Welcome card template (800x300)
│   └── font.ttf             # Custom font file
├── Dockerfile               # Container build instructions
├── docker-compose.yml       # Docker deployment configuration
├── requirements.txt         # Python dependencies
└── README.md
