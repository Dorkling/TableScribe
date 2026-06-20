"""Unit tests for server-side chunk assembly (gap tolerance)."""

import wave
from pathlib import Path

import pytest

from tablescribe.pipeline.chunks import assemble_wav_chunks, is_chunked_track


def write_part(path: Path, seconds: float, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x01\x00" * int(rate * seconds))


def test_is_chunked_track() -> None:
    assert is_chunked_track("sessions/1/chunks/mixed/assembled.wav")
    assert is_chunked_track("sessions\\1\\chunks\\mixed\\assembled.wav")
    assert not is_chunked_track("sessions/1/tracks/3_voice.wav")


def test_assemble_concatenates_in_seq_order(tmp_path: Path) -> None:
    for seq in (0, 1, 2):
        write_part(tmp_path / f"part_{seq:09d}.wav", seconds=1.0)
    result = assemble_wav_chunks(tmp_path / "assembled.wav")
    assert result.seqs == [0, 1, 2]
    assert result.gaps == []
    with wave.open(str(tmp_path / "assembled.wav"), "rb") as wav:
        assert abs(wav.getnframes() / wav.getframerate() - 3.0) < 0.01


def test_assemble_tolerates_and_reports_gaps(tmp_path: Path) -> None:
    for seq in (0, 2, 5):  # missing 1, 3, 4
        write_part(tmp_path / f"part_{seq:09d}.wav", seconds=0.5)
    result = assemble_wav_chunks(tmp_path / "assembled.wav")
    assert result.seqs == [0, 2, 5]
    assert result.gaps == [1, 3, 4]
    assert (tmp_path / "assembled.wav").exists()


def test_assemble_raises_when_no_parts(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        assemble_wav_chunks(tmp_path / "assembled.wav")
