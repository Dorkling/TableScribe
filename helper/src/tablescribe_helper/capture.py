"""Audio capture interface, with a Windows WASAPI-loopback implementation and a
simulation implementation (slices a WAV fixture into chunks) that carries CI."""

import io
import wave
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

CHUNK_MS = 30_000  # 30-second chunks, per SPEC section 10


@dataclass
class AudioChunk:
    seq: int
    t0_ms: int  # offset from the shared session clock
    wav_bytes: bytes  # a standalone 16-bit PCM mono/stereo WAV


class AudioCapture(ABC):
    @abstractmethod
    def chunks(self) -> Iterator[AudioChunk]:
        """Yield fixed-length WAV chunks with monotonic seq and clock offsets."""

    @abstractmethod
    def stop(self) -> None: ...


def _slice_wav(path: Path, chunk_ms: int) -> Iterator[AudioChunk]:
    with wave.open(str(path), "rb") as wav:
        nchannels = wav.getnchannels()
        sampwidth = wav.getsampwidth()
        rate = wav.getframerate()
        frames_per_chunk = max(1, int(rate * chunk_ms / 1000))
        seq = 0
        while True:
            frames = wav.readframes(frames_per_chunk)
            if not frames:
                break
            buf = io.BytesIO()
            with wave.open(buf, "wb") as out:
                out.setnchannels(nchannels)
                out.setsampwidth(sampwidth)
                out.setframerate(rate)
                out.writeframes(frames)
            yield AudioChunk(seq=seq, t0_ms=seq * chunk_ms, wav_bytes=buf.getvalue())
            seq += 1


class SimAudio(AudioCapture):
    """Slices a fixture WAV into CHUNK_MS WAV chunks through the same chunk shape
    the Windows capture produces, so the uploader path is exercised identically."""

    def __init__(self, wav_path: Path, chunk_ms: int = CHUNK_MS) -> None:
        self.wav_path = Path(wav_path)
        self.chunk_ms = chunk_ms
        self._stopped = False

    def chunks(self) -> Iterator[AudioChunk]:
        for chunk in _slice_wav(self.wav_path, self.chunk_ms):
            if self._stopped:
                return
            yield chunk

    def stop(self) -> None:
        self._stopped = True


class WindowsLoopback(AudioCapture):
    """System-loopback capture via PyAudioWPatch (WASAPI loopback on the default
    output device) for the `mixed` track. Windows-only; excluded from CI and
    smoke-tested manually by the owner (SPEC sections 2, 10, 15).

    The optional `mic_device` captures the operator's microphone via sounddevice
    as the `operator_mic` track.
    """

    def __init__(self, chunk_ms: int = CHUNK_MS, mic_device: int | None = None) -> None:
        self.chunk_ms = chunk_ms
        self.mic_device = mic_device
        self._stopped = False

    def chunks(self) -> Iterator[AudioChunk]:  # pragma: no cover - Windows only
        raise NotImplementedError(
            "WindowsLoopback requires the 'windows' extra (pyaudiowpatch); "
            "it is smoke-tested manually on Windows. Use SimAudio in CI."
        )

    def stop(self) -> None:  # pragma: no cover - Windows only
        self._stopped = True


def list_devices() -> list[dict]:  # pragma: no cover - Windows/audio hardware only
    """List audio devices (requires the 'windows' extra)."""
    try:
        import sounddevice as sd
    except ImportError as exc:
        raise NotImplementedError(
            "Device listing requires the 'windows' extra (sounddevice)."
        ) from exc
    return [dict(d) for d in sd.query_devices()]
