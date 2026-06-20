"""Preprocess stage: ffmpeg normalization (and, in v1, chunk assembly).

Every track is converted to 16 kHz mono WAV, stored alongside the original.
Re-running is a clean overwrite. duration_ms is computed from the normalized
file and stored on the Track row.
"""

import logging
import subprocess
import wave
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings
from tablescribe.models import Track
from tablescribe.pipeline.chunks import assemble_wav_chunks, is_chunked_track

logger = logging.getLogger(__name__)


def normalized_path(data_dir: Path, track: Track) -> Path:
    """Path of a track's 16 kHz mono WAV, derived by convention from the original."""
    original = data_dir / track.file_path
    return original.with_name(original.name + ".16k.wav")


def wav_duration_ms(path: Path) -> int:
    with wave.open(str(path), "rb") as wav:
        return round(wav.getnframes() / wav.getframerate() * 1000)


def convert_to_16k_mono(src: Path, dest: Path) -> None:
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(src)]
        + ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dest)],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed for {src}: {result.stderr.strip()}")


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    tracks = db.scalars(select(Track).where(Track.session_id == session_id)).all()
    for track in tracks:
        src = settings.tablescribe_data_dir / track.file_path
        if is_chunked_track(track.file_path):
            # Assemble uploaded chunks into the track's source WAV first.
            result = assemble_wav_chunks(src)
            if result.gaps:
                logger.warning(
                    "Track %s assembled with %d missing chunk(s): %s",
                    track.id,
                    len(result.gaps),
                    result.gaps,
                )
        if not src.exists():
            raise FileNotFoundError(f"Track {track.id} file missing: {src}")
        dest = normalized_path(settings.tablescribe_data_dir, track)
        convert_to_16k_mono(src, dest)
        track.duration_ms = wav_duration_ms(dest)
