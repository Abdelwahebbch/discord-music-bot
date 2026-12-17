import time
from collections import OrderedDict, deque

from google.genai import types


class ConversationMemory:
    """Remembers the last exchanges with the bot in each channel (in memory only, lost on restart)."""

    def __init__(self, max_exchanges: int = 10, idle_seconds: int = 30 * 60, max_channels: int = 500):
        self._max_exchanges = max_exchanges
        self._idle_seconds = idle_seconds
        self._max_channels = max_channels
        # channel id -> (time of the last exchange, exchanges); one exchange is a list of Content.
        self._channels: OrderedDict[int, tuple[float, deque[list[types.Content]]]] = OrderedDict()

    def history(self, channel_id: int) -> list[types.Content]:
        entry = self._channels.get(channel_id)
        if entry is None:
            return []
        last_used, exchanges = entry
        if time.monotonic() - last_used > self._idle_seconds:
            del self._channels[channel_id]
            return []
        return [content for exchange in exchanges for content in exchange]

    def add(self, channel_id: int, exchange: list[types.Content]) -> None:
        _, exchanges = self._channels.pop(channel_id, (0.0, deque(maxlen=self._max_exchanges)))
        exchanges.append(exchange)
        self._channels[channel_id] = (time.monotonic(), exchanges)
        while len(self._channels) > self._max_channels:
            self._channels.popitem(last=False)

    def forget(self, channel_id: int) -> bool:
        return self._channels.pop(channel_id, None) is not None
