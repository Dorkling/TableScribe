"""Speaking-event log -> per-player speaking intervals.

Matches `payload.user_id` to `Player.discord_user_id`. Players with
ignore=true are dropped. Unmatched user_ids become synthetic speaker labels
`unknown:<user_id>`. Interval starts are padded PAD_START_MS earlier; ends are
kept as logged.
"""

from dataclasses import dataclass
from typing import Protocol


class SpeakingEvent(Protocol):
    ts_ms: int
    payload: dict


class PlayerLike(Protocol):
    id: int
    display_name: str
    discord_user_id: str | None
    ignore: bool


@dataclass(frozen=True)
class SpeakingInterval:
    label: str  # "player:<id>" or "unknown:<user_id>"
    player_id: int | None
    t0_ms: int
    t1_ms: int

    def contains(self, t_ms: float) -> bool:
        return self.t0_ms <= t_ms <= self.t1_ms

    def distance(self, t_ms: float) -> float:
        """Distance from t to the nearest edge, 0 when inside."""
        if self.contains(t_ms):
            return 0.0
        return min(abs(t_ms - self.t0_ms), abs(t_ms - self.t1_ms))


def player_label(player_id: int) -> str:
    return f"player:{player_id}"


def build_intervals(
    events: list[SpeakingEvent], players: list[PlayerLike], pad_start_ms: int
) -> list[SpeakingInterval]:
    by_user_id = {p.discord_user_id: p for p in players if p.discord_user_id}
    ordered = sorted(events, key=lambda e: e.ts_ms)
    last_ts = ordered[-1].ts_ms if ordered else 0

    intervals: list[SpeakingInterval] = []

    def add(user_id: str, t0_ms: int, t1_ms: int) -> None:
        player = by_user_id.get(user_id)
        if player is not None and player.ignore:
            return
        if player is not None:
            label, player_id = player_label(player.id), player.id
        else:
            label, player_id = f"unknown:{user_id}", None
        intervals.append(SpeakingInterval(label, player_id, max(0, t0_ms - pad_start_ms), t1_ms))

    open_starts: dict[str, int] = {}
    for event in ordered:
        user_id = str(event.payload.get("user_id", ""))
        state = event.payload.get("state")
        if state == "start":
            # A second start while open is treated as a continuation.
            open_starts.setdefault(user_id, event.ts_ms)
        elif state == "stop" and user_id in open_starts:
            add(user_id, open_starts.pop(user_id), event.ts_ms)
    # Dangling starts (no stop logged) close at the last event timestamp.
    for user_id, t0_ms in open_starts.items():
        if last_ts > t0_ms:
            add(user_id, t0_ms, last_ts)

    intervals.sort(key=lambda iv: iv.t0_ms)
    return intervals
