"""Fusion stage: utterances + events -> fused timeline.

Produces a single plain-text timeline, utterances interleaved with
non-speaking events ordered by time, e.g.:

    [00:14:32] Mira (Lena): We are NOT opening the sarcophagus.
    [00:14:40] >>> MARKER: combat starts
    [00:15:01] GM (James): Roll initiative.

Speaker rendering is `CharacterName (PlayerName)`, or `GM (PlayerName)` when
is_gm, falling back to the raw speaker label. The rendered file is the
intermediate input for the recap stage and the transcript debug view.
"""

import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings
from tablescribe.models import Event, Player, Session, Utterance


def fused_path(data_dir: Path, session_id: int) -> Path:
    return data_dir / "sessions" / str(session_id) / "fused.txt"


def format_ts(ms: int) -> str:
    seconds = ms // 1000
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def speaker_display(utterance: Utterance, players_by_id: dict[int, Player]) -> str:
    player = players_by_id.get(utterance.player_id) if utterance.player_id else None
    if player is None:
        return utterance.speaker_label or "unknown"
    if player.is_gm:
        return f"GM ({player.display_name})"
    if player.character_name:
        return f"{player.character_name} ({player.display_name})"
    return player.display_name


def render_event(event: Event) -> str:
    label = event.payload.get("label") if isinstance(event.payload, dict) else None
    detail = label if label is not None else json.dumps(event.payload)
    return f">>> {event.type.upper()}: {detail}"


def build_fused_text(
    utterances: list[Utterance], events: list[Event], players_by_id: dict[int, Player]
) -> str:
    entries: list[tuple[int, int, str]] = []  # (ts_ms, tiebreak, line body)
    for utterance in utterances:
        display = speaker_display(utterance, players_by_id)
        entries.append((utterance.t0_ms, 1, f"{display}: {utterance.text}"))
    for event in events:
        if event.type == "speaking":
            continue
        entries.append((event.ts_ms, 0, render_event(event)))
    entries.sort(key=lambda e: (e[0], e[1]))
    return "\n".join(f"[{format_ts(ts)}] {body}" for ts, _tiebreak, body in entries) + "\n"


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    session = db.get(Session, session_id)
    players = db.scalars(select(Player).where(Player.campaign_id == session.campaign_id)).all()
    utterances = db.scalars(
        select(Utterance).where(Utterance.session_id == session_id).order_by(Utterance.t0_ms)
    ).all()
    events = db.scalars(
        select(Event).where(Event.session_id == session_id).order_by(Event.ts_ms)
    ).all()
    text = build_fused_text(list(utterances), list(events), {p.id: p for p in players})
    dest = fused_path(settings.tablescribe_data_dir, session_id)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
