"""Audio capture interface, with a Windows WASAPI-loopback implementation and a
simulation implementation (slices a WAV fixture into chunks) that carries CI."""

import io
import wave
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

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


def _pcm16_to_wav(frames: bytes, channels: int, rate: int) -> bytes:
    """Wrap interleaved 16-bit PCM as a standalone mono WAV (down-mixing if needed)."""
    if channels > 1:
        samples = np.frombuffer(frames, dtype=np.int16).reshape(-1, channels)
        mono = samples.mean(axis=1).astype(np.int16).tobytes()
    else:
        mono = frames
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(mono)
    return buf.getvalue()


class WindowsLoopback(AudioCapture):
    """System-loopback capture via PyAudioWPatch (WASAPI loopback on the default
    output device) for the `mixed` track. This is the Discord-free single-source
    path: capture everyone the operator can hear into one mixed track, then let
    the server diarize speakers. Windows-only; excluded from CI and smoke-tested
    manually by the owner (SPEC sections 2, 10, 15).
    """

    def __init__(self, chunk_ms: int = CHUNK_MS, device_index: int | None = None) -> None:
        self.chunk_ms = chunk_ms
        self.device_index = device_index
        self._stopped = False

    def _resolve_loopback(self, pa):  # pragma: no cover - Windows/audio only
        import pyaudiowpatch as pyaudio

        if self.device_index is not None:
            return pa.get_device_info_by_index(self.device_index)
        wasapi = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
        speakers = pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
        if not speakers.get("isLoopbackDevice"):
            for loopback in pa.get_loopback_device_info_generator():
                if speakers["name"] in loopback["name"]:
                    return loopback
        return speakers

    def chunks(self) -> Iterator[AudioChunk]:  # pragma: no cover - Windows/audio only
        try:
            import pyaudiowpatch as pyaudio
        except ImportError as exc:
            raise NotImplementedError(
                "WindowsLoopback requires the 'windows' extra (pyaudiowpatch); use SimAudio in CI."
            ) from exc

        pa = pyaudio.PyAudio()
        try:
            device = self._resolve_loopback(pa)
            rate = int(device["defaultSampleRate"])
            channels = int(device["maxInputChannels"])
            frames_per_chunk = int(rate * self.chunk_ms / 1000)
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=channels,
                rate=rate,
                frames_per_buffer=4096,
                input=True,
                input_device_index=device["index"],
            )
            try:
                seq = 0
                while not self._stopped:
                    needed = frames_per_chunk
                    buf = bytearray()
                    while needed > 0 and not self._stopped:
                        block = min(4096, needed)
                        buf.extend(stream.read(block, exception_on_overflow=False))
                        needed -= block
                    if not buf:
                        break
                    yield AudioChunk(
                        seq=seq,
                        t0_ms=seq * self.chunk_ms,
                        wav_bytes=_pcm16_to_wav(bytes(buf), channels, rate),
                    )
                    seq += 1
            finally:
                stream.stop_stream()
                stream.close()
        finally:
            pa.terminate()

    def stop(self) -> None:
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
