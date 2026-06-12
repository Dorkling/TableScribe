"""Attribution stage: word -> player assignment.

Per-speaker tracks mode: every word from a speaker/operator_mic track belongs
to that track's player; words are grouped into utterances on silence gaps
> 1200 ms or sentence-final punctuation followed by a gap > 600 ms.

Mixed plus intervals mode lands in M3.
"""

import json
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings
from tablescribe.models import Player, Track, TrackKind, Utterance
from tablescribe.pipeline.transcribe import transcript_path

GAP_MS = 1200
PUNCT_GAP_MS = 600
SENTENCE_FINAL = (".", "!", "?")

Word = dict[str, Any]


def group_words(words: list[Word]) -> list[list[Word]]:
    """Split a word stream into utterance groups using the spec's gap rules."""
    groups: list[list[Word]] = []
    current: list[Word] = []
    for word in words:
        if current:
            gap = word["t0_ms"] - current[-1]["t1_ms"]
            punct_break = current[-1]["text"].endswith(SENTENCE_FINAL) and gap > PUNCT_GAP_MS
            if gap > GAP_MS or punct_break:
                groups.append(current)
                current = []
        current.append(word)
    if current:
        groups.append(current)
    return groups


def load_track_words(settings: Settings, session_id: int, track_id: int) -> list[Word]:
    path = transcript_path(settings.tablescribe_data_dir, session_id, track_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    return [word for segment in data["segments"] for word in segment["words"]]


def utterances_for_speaker_track(
    settings: Settings, session_id: int, track: Track, player: Player
) -> list[Utterance]:
    words = load_track_words(settings, session_id, track.id)
    return [
        Utterance(
            session_id=session_id,
            t0_ms=group[0]["t0_ms"],
            t1_ms=group[-1]["t1_ms"],
            player_id=player.id,
            speaker_label=player.display_name,
            text=" ".join(word["text"] for word in group),
            confidence=1.0,
            source_track_id=track.id,
        )
        for group in group_words(words)
    ]


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    # Idempotent: clean overwrite of any previous attribution pass.
    db.execute(delete(Utterance).where(Utterance.session_id == session_id))

    tracks = db.scalars(select(Track).where(Track.session_id == session_id)).all()
    utterances: list[Utterance] = []
    for track in tracks:
        if track.kind in (TrackKind.speaker, TrackKind.operator_mic):
            player = db.get(Player, track.player_id)
            utterances.extend(utterances_for_speaker_track(settings, session_id, track, player))
        else:
            raise NotImplementedError("mixed-mode attribution lands in M3")
    db.add_all(utterances)
