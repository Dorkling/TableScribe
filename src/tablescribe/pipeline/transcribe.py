"""Transcribe stage: faster-whisper wrapper.

Runs per track on the normalized 16 kHz WAV with vad_filter and
word_timestamps enabled. Raw segments and words are persisted as JSON files in
the data dir per track (not in the DB) for the attribution stage and for
debugging. Re-running cleanly overwrites the JSON files.
"""

import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings
from tablescribe.models import Campaign, Player, Session, Track
from tablescribe.pipeline.preprocess import normalized_path

# The recap stage and the spec both estimate tokens at 4 chars per token; the
# initial_prompt cap of 200 tokens uses the same estimate.
INITIAL_PROMPT_MAX_CHARS = 200 * 4

_MODEL_CACHE: dict[tuple[str, str], Any] = {}


def get_model(model_name: str, compute_type: str) -> Any:
    key = (model_name, compute_type)
    if key not in _MODEL_CACHE:
        from faster_whisper import WhisperModel

        _MODEL_CACHE[key] = WhisperModel(model_name, device="cpu", compute_type=compute_type)
    return _MODEL_CACHE[key]


def build_initial_prompt(campaign: Campaign, players: list[Player]) -> str:
    """Comma-separated character names, player names and glossary terms, capped."""
    terms: list[str] = []
    for player in players:
        if player.character_name:
            terms.append(player.character_name)
    for player in players:
        terms.append(player.display_name)
    for chunk in campaign.glossary_text.replace(",", "\n").splitlines():
        term = chunk.strip()
        if term:
            terms.append(term)
    seen: set[str] = set()
    unique = [t for t in terms if not (t.lower() in seen or seen.add(t.lower()))]
    prompt = ", ".join(unique)
    return prompt[:INITIAL_PROMPT_MAX_CHARS]


def transcript_path(data_dir: Path, session_id: int, track_id: int) -> Path:
    return data_dir / "sessions" / str(session_id) / "transcripts" / f"track_{track_id}.json"


def transcribe_track(audio_path: Path, model: Any, initial_prompt: str) -> list[dict[str, Any]]:
    segments, _info = model.transcribe(
        str(audio_path),
        language="en",
        vad_filter=True,
        word_timestamps=True,
        initial_prompt=initial_prompt or None,
    )
    out: list[dict[str, Any]] = []
    for segment in segments:
        out.append(
            {
                "t0_ms": round(segment.start * 1000),
                "t1_ms": round(segment.end * 1000),
                "text": segment.text,
                "words": [
                    {
                        "t0_ms": round(word.start * 1000),
                        "t1_ms": round(word.end * 1000),
                        "text": word.word.strip(),
                        "prob": word.probability,
                    }
                    for word in (segment.words or [])
                ],
            }
        )
    return out


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    session = db.get(Session, session_id)
    campaign = db.get(Campaign, session.campaign_id)
    players = db.scalars(select(Player).where(Player.campaign_id == campaign.id)).all()
    initial_prompt = build_initial_prompt(campaign, list(players))

    tracks = db.scalars(select(Track).where(Track.session_id == session_id)).all()
    model = get_model(settings.whisper_model, settings.whisper_compute_type)
    for track in tracks:
        audio = normalized_path(settings.tablescribe_data_dir, track)
        segments = transcribe_track(audio, model, initial_prompt)
        dest = transcript_path(settings.tablescribe_data_dir, session_id, track.id)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            json.dumps({"track_id": track.id, "segments": segments}, indent=1),
            encoding="utf-8",
        )
