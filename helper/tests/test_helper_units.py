"""Unit tests for the helper's Sim implementations and chunk slicing."""

import io
import json
import wave
from pathlib import Path

from tablescribe_helper.capture import SimAudio
from tablescribe_helper.rpc import DiscordRPC, SimRPC


def write_wav(path: Path, seconds: float, rate: int = 16000) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * int(rate * seconds))


def wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as wav:
        return wav.getnframes() / wav.getframerate()


def test_simaudio_slices_into_chunks(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    write_wav(path, seconds=7.0)
    chunks = list(SimAudio(path, chunk_ms=3000).chunks())
    assert [c.seq for c in chunks] == [0, 1, 2]
    assert [c.t0_ms for c in chunks] == [0, 3000, 6000]
    # Each chunk is a standalone valid WAV; last one is the short remainder.
    assert abs(wav_seconds(chunks[0].wav_bytes) - 3.0) < 0.01
    assert wav_seconds(chunks[2].wav_bytes) < 3.0


def test_simaudio_stop_halts_iteration(tmp_path: Path) -> None:
    path = tmp_path / "a.wav"
    write_wav(path, seconds=10.0)
    cap = SimAudio(path, chunk_ms=1000)
    out = []
    for chunk in cap.chunks():
        out.append(chunk)
        if len(out) == 2:
            cap.stop()
    assert len(out) == 2  # stop halts before the next chunk is yielded


def test_simrpc_parses_and_sorts_events(tmp_path: Path) -> None:
    path = tmp_path / "ev.jsonl"
    lines = [
        {"ts_ms": 2000, "type": "speaking", "payload": {"user_id": "9", "state": "stop"}},
        {"ts_ms": 1000, "type": "speaking", "payload": {"user_id": "9", "state": "start"}},
    ]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    rpc = SimRPC(path)
    rpc.connect()
    events = list(rpc.events())
    assert [e.ts_ms for e in events] == [1000, 2000]
    assert events[0].as_speaking_event() == {
        "ts_ms": 1000,
        "source": "discord_rpc",
        "type": "speaking",
        "payload": {"user_id": "9", "state": "start"},
    }


def test_discordrpc_handshake_not_implemented() -> None:
    import pytest

    rpc = DiscordRPC(client_id="")
    with pytest.raises(NotImplementedError):
        rpc.connect()
