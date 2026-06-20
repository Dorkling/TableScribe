"""Chunk assembly for the v1 helper upload path.

Uploaded chunks are stored per track as `part_<seq>.wav` files in a chunk
directory. Before preprocessing converts a chunked track, the parts are
concatenated in seq order into the track's source WAV. Missing trailing (or
interior) chunks are tolerated and logged as gaps rather than failing.
"""

import re
import wave
from dataclasses import dataclass, field
from pathlib import Path

CHUNK_MARKER = "/chunks/"
PART_RE = re.compile(r"^part_(\d+)\.wav$")


def is_chunked_track(file_path: str) -> bool:
    return CHUNK_MARKER in file_path.replace("\\", "/")


@dataclass
class AssemblyResult:
    assembled_path: Path
    seqs: list[int] = field(default_factory=list)
    gaps: list[int] = field(default_factory=list)  # missing seqs between min and max


def _ordered_parts(chunk_dir: Path) -> list[tuple[int, Path]]:
    parts: list[tuple[int, Path]] = []
    for path in chunk_dir.iterdir():
        match = PART_RE.match(path.name)
        if match:
            parts.append((int(match.group(1)), path))
    parts.sort(key=lambda p: p[0])
    return parts


def assemble_wav_chunks(assembled_path: Path) -> AssemblyResult:
    """Concatenate part_<seq>.wav files in the directory of assembled_path into
    assembled_path. Returns the ordered seqs and any interior gaps."""
    chunk_dir = assembled_path.parent
    parts = _ordered_parts(chunk_dir)
    if not parts:
        raise FileNotFoundError(f"No chunk parts found in {chunk_dir}")

    seqs = [seq for seq, _ in parts]
    gaps = [s for s in range(seqs[0], seqs[-1] + 1) if s not in set(seqs)]

    params = None
    with wave.open(str(assembled_path), "wb") as out:
        for _seq, part in parts:
            with wave.open(str(part), "rb") as wav:
                if params is None:
                    params = wav.getparams()
                    out.setnchannels(params.nchannels)
                    out.setsampwidth(params.sampwidth)
                    out.setframerate(params.framerate)
                out.writeframes(wav.readframes(wav.getnframes()))

    return AssemblyResult(assembled_path=assembled_path, seqs=seqs, gaps=gaps)
