"""Discord local-RPC source interface, with a Windows-bound real implementation
and a simulation implementation that carries all CI tests.

ToS guardrails (hard requirements, SPEC section 10): the helper must never read
Discord's auth token or local storage, and never connect to the Discord gateway
as a user account. Only the local RPC websocket on 127.0.0.1 is permitted.
"""

import json
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

# Discord local RPC scans these ports for the websocket endpoint.
RPC_PORTS = range(6463, 6473)


@dataclass
class RpcEvent:
    """A normalized event from the RPC source.

    type: "voice_join" | "voice_leave" | "speaking"
    For "speaking", state is "start"|"stop" and user_id identifies the speaker.
    ts_ms is the offset from the shared session clock (t0 at record start).
    """

    type: str
    ts_ms: int
    user_id: str | None = None
    state: str | None = None

    def as_speaking_event(self) -> dict:
        return {
            "ts_ms": self.ts_ms,
            "source": "discord_rpc",
            "type": "speaking",
            "payload": {"user_id": self.user_id, "state": self.state},
        }


class RPCSource(ABC):
    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def events(self) -> Iterator[RpcEvent]:
        """Yield RpcEvents until the source is exhausted or closed."""

    @abstractmethod
    def close(self) -> None: ...


class SimRPC(RPCSource):
    """Replays a fixture `speaking_events.jsonl` as RpcEvents. Each line is a
    server-shaped speaking event ({ts_ms, type, payload:{user_id,state}})."""

    def __init__(self, events_path: Path) -> None:
        self.events_path = Path(events_path)
        self._events: list[RpcEvent] = []

    def connect(self) -> None:
        self._events = []
        for line in self.events_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            raw = json.loads(line)
            payload = raw.get("payload", {})
            self._events.append(
                RpcEvent(
                    type="speaking",
                    ts_ms=int(raw["ts_ms"]),
                    user_id=str(payload.get("user_id")) if payload.get("user_id") else None,
                    state=payload.get("state"),
                )
            )
        self._events.sort(key=lambda e: e.ts_ms)

    def events(self) -> Iterator[RpcEvent]:
        yield from self._events

    def close(self) -> None:
        self._events = []


class DiscordRPC(RPCSource):
    """Real Discord local-RPC websocket source (Windows session host).

    VERIFY-AT-RUNTIME (SPEC section 10): the authorize/authenticate handshake
    and token exchange used by StreamKit-compatible tools must be confirmed
    against current open-source implementations before this can be completed.
    Until then `connect()` raises NotImplementedError and SimRPC carries tests.
    See HELPER_NOTES.md.
    """

    def __init__(self, client_id: str) -> None:
        self.client_id = client_id
        self._ws = None

    def connect(self) -> None:
        raise NotImplementedError(
            "Discord local-RPC handshake is unverified; see HELPER_NOTES.md. "
            "Use the simulate command (SimRPC) until the handshake is confirmed."
        )

    def events(self) -> Iterator[RpcEvent]:
        raise NotImplementedError("DiscordRPC handshake not verified; see HELPER_NOTES.md")

    def close(self) -> None:
        if self._ws is not None:
            self._ws.close()
            self._ws = None
