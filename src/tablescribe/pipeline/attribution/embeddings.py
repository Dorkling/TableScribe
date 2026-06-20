"""Speaker-embedding diarization for the solo mixed-track mode.

Originally the spec left this as a v2 stub. It is now a real diarizer ported
from the Live Transcriber's SpeakerRegistry: utterance-level voice embeddings
(sherpa-onnx WeSpeaker) are clustered against running per-speaker centroids by
cosine similarity to produce stable "Speaker N" labels. Those labels are mapped
to roster players in the UI (one click per speaker).

The embedding extractor is injectable so the clustering logic is unit-tested
without sherpa-onnx or any model download (no network in CI). The real
SherpaEmbedder lazily loads the model and downloads it on first use.
"""

import urllib.request
import wave
from pathlib import Path
from typing import Protocol

import numpy as np

TARGET_RATE = 16000
MIN_EMBED_SAMPLES = int(0.5 * TARGET_RATE)  # too-short windows can't be embedded


class SpeakerEmbedder(Protocol):
    def embed(self, audio_16k: np.ndarray) -> np.ndarray | None:
        """Return a 1-D float32 embedding for mono 16 kHz audio, or None."""


class SpeakerClusterer:
    """Online cosine-similarity clustering into 'Speaker N' labels.

    Ported from the Live Transcriber's SpeakerRegistry: each new embedding is
    matched against running unit-norm centroids; a match above threshold (or
    once max_speakers is reached) updates that centroid, otherwise a new speaker
    is created.
    """

    def __init__(self, threshold: float = 0.45, max_speakers: int = 8) -> None:
        self.threshold = threshold
        self.max_speakers = max_speakers
        self.centroids: list[tuple[np.ndarray, int]] = []

    def assign(self, embedding: np.ndarray | None) -> tuple[str | None, float]:
        """Return (label, similarity). label is None when no embedding is given."""
        if embedding is None:
            return None, 0.0
        emb = np.asarray(embedding, dtype=np.float32)
        norm = float(np.linalg.norm(emb))
        if not norm:
            return None, 0.0
        emb = emb / norm

        best_idx, best_sim = -1, -1.0
        for i, (centroid, _count) in enumerate(self.centroids):
            sim = float(np.dot(emb, centroid))
            if sim > best_sim:
                best_idx, best_sim = i, sim

        if best_idx >= 0 and (
            best_sim >= self.threshold or len(self.centroids) >= self.max_speakers
        ):
            centroid, count = self.centroids[best_idx]
            updated = centroid * count + emb
            updated = updated / (float(np.linalg.norm(updated)) or 1.0)
            self.centroids[best_idx] = (updated, count + 1)
            return f"Speaker {best_idx + 1}", best_sim

        self.centroids.append((emb, 1))
        return f"Speaker {len(self.centroids)}", 1.0


def load_wav_mono16k(path: Path) -> tuple[np.ndarray, int]:
    """Load a WAV as float32 mono in [-1, 1]; returns (samples, samplerate).
    The diarization input is already 16 kHz mono (the normalized track)."""
    with wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        nchannels = wav.getnchannels()
        sampwidth = wav.getsampwidth()
        frames = wav.readframes(wav.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sampwidth={sampwidth}")
    data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if nchannels > 1:
        data = data.reshape(-1, nchannels).mean(axis=1)
    return data, rate


def slice_window(samples: np.ndarray, rate: int, t0_ms: int, t1_ms: int) -> np.ndarray:
    start = max(0, int(t0_ms / 1000 * rate))
    end = min(len(samples), int(t1_ms / 1000 * rate))
    return samples[start:end]


class SherpaEmbedder:
    """Real WeSpeaker embedder (sherpa-onnx). Lazily loads the model, downloading
    it to model_path on first use. Excluded from CI by injecting a fake embedder;
    exercised by the owner's manual runs and the optional integration test."""

    def __init__(self, model_path: Path, model_url: str) -> None:
        self.model_path = Path(model_path)
        self.model_url = model_url
        self._extractor = None

    def _ensure_model(self) -> None:
        if not self.model_path.exists():
            self.model_path.parent.mkdir(parents=True, exist_ok=True)
            urllib.request.urlretrieve(self.model_url, self.model_path)  # noqa: S310

    def _get_extractor(self):  # pragma: no cover - requires sherpa + model
        if self._extractor is None:
            import sherpa_onnx

            self._ensure_model()
            config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(self.model_path), num_threads=2
            )
            self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(config)
        return self._extractor

    def embed(self, audio_16k: np.ndarray) -> np.ndarray | None:  # pragma: no cover
        if audio_16k is None or len(audio_16k) < MIN_EMBED_SAMPLES:
            return None
        extractor = self._get_extractor()
        stream = extractor.create_stream()
        stream.accept_waveform(TARGET_RATE, audio_16k)
        stream.input_finished()
        return np.asarray(extractor.compute(stream), dtype=np.float32)


def default_embedder(settings) -> SherpaEmbedder:
    model_path = settings.tablescribe_data_dir / "models" / "speaker_embedding.onnx"
    return SherpaEmbedder(model_path, settings.speaker_model_url)
