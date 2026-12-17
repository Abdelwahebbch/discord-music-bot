from google.genai import types


def _no_args(name: str, description: str) -> types.FunctionDeclaration:
    return types.FunctionDeclaration(name=name, description=description, parameters={"type": "OBJECT", "properties": {}})


TOOLS = [
    types.FunctionDeclaration(
        name="play_music",
        description="Search YouTube for a song/video and play it in the user's current voice channel. Adds to queue if something is already playing.",
        parameters={
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Song name, artist, or search terms, e.g. 'Bohemian Rhapsody Queen'",
                }
            },
            "required": ["query"],
        },
    ),
    _no_args("skip_music", "Skip the currently playing song and move to the next one in the queue."),
    _no_args("pause_music", "Pause the currently playing song."),
    _no_args("resume_music", "Resume a paused song."),
    _no_args("stop_music", "Stop playback and clear the queue, but stay in the voice channel."),
    _no_args("leave_music", "Stop playback, clear the queue, and leave/disconnect from the voice channel."),
    types.FunctionDeclaration(
        name="show_queue",
        description="Show the list of songs waiting to be played.",
        parameters={
            "type": "OBJECT",
            "properties": {
                "page": {"type": "INTEGER", "description": "Page number, 10 songs per page. Defaults to 1."}
            },
        },
    ),
    _no_args("now_playing", "Show the current song with its progress, the loop mode and the volume."),
    types.FunctionDeclaration(
        name="set_volume",
        description="Change the music volume.",
        parameters={
            "type": "OBJECT",
            "properties": {
                "level": {"type": "INTEGER", "description": "Volume from 0 to 150. 100 is the normal volume."}
            },
            "required": ["level"],
        },
    ),
    types.FunctionDeclaration(
        name="set_loop",
        description="Repeat the current song, repeat the whole queue, or turn repeating off.",
        parameters={
            "type": "OBJECT",
            "properties": {
                "mode": {
                    "type": "STRING",
                    "enum": ["off", "song", "queue"],
                    "description": "'song' repeats the current song, 'queue' repeats the whole queue, 'off' stops repeating.",
                }
            },
            "required": ["mode"],
        },
    ),
    _no_args("shuffle_queue", "Shuffle the songs waiting in the queue."),
    types.FunctionDeclaration(
        name="remove_from_queue",
        description="Remove one song from the queue, by its number in the queue (1 is the next song).",
        parameters={
            "type": "OBJECT",
            "properties": {
                "position": {"type": "INTEGER", "description": "The song's number in the queue, starting at 1."}
            },
            "required": ["position"],
        },
    ),
    _no_args("clear_queue", "Remove every waiting song from the queue. The current song keeps playing."),
]

SYSTEM_INSTRUCTION = (
    "You are a helpful Discord bot assistant Your owner is Abdelwaheb Bouchahwa. If the user's message asks you to "
    "control the music (play, pause, resume, skip, stop, leave the voice channel, show the queue or the current song, "
    "change the volume, loop, shuffle, remove a song or clear the queue), call the matching tool. "
    "You may call several tools for one message, for example to play several songs. "
    "Otherwise, just reply conversationally in plain text. Keep replies short. "
    "Each user message starts with the name of the person speaking, followed by a colon. "
    "Use the earlier messages and the current music state below to understand references such as "
    "'this song', 'another one by him' or 'the second one in the queue'. "
    "Always respond in the Tunisian Arabic dialect (Derja) unless the user explicitly asks you to use another language."
)
