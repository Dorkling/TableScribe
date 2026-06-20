"""Tests for embedding diarization: the clustering core and the attribution mode.

No sherpa-onnx and no model download: a fake embedder returns deterministic
vectors so the clustering and utterance assembly are exercised in CI.
"""

from collections.abc import Callable
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from helpers import ensure_fixtures, load_manifest, setup_campaign_from_manifest
from tablescribe.pipeline.attribution import assign as assign_mod
from tablescribe.pipeline.attribution.embeddings import SpeakerClusterer


def vec(*xs: float) -> np.ndarray:
    return np.asarray(xs, dtype=np.float32)


class TestSpeakerClusterer:
    def test_groups_similar_and_separates_distinct(self) -> None:
        c = SpeakerClusterer(threshold=0.5, max_speakers=8)
        a1, _ = c.assign(vec(1, 0, 0))
        b1, _ = c.assign(vec(0, 1, 0))
        a2, _ = c.assign(vec(0.95, 0.05, 0))  # close to first speaker
        b2, _ = c.assign(vec(0.02, 0.99, 0))  # close to second speaker
        assert a1 == "Speaker 1"
        assert b1 == "Speaker 2"
        assert a2 == "Speaker 1"
        assert b2 == "Speaker 2"

    def test_none_embedding_yields_no_label(self) -> None:
        c = SpeakerClusterer()
        label, sim = c.assign(None)
        assert label is None and sim == 0.0

    def test_max_speakers_forces_merge_into_nearest(self) -> None:
        c = SpeakerClusterer(threshold=0.99, max_speakers=2)
        assert c.assign(vec(1, 0, 0))[0] == "Speaker 1"
        assert c.assign(vec(0, 1, 0))[0] == "Speaker 2"
        # Third distinct voice cannot create a new cluster at the cap; it merges.
        label, _ = c.assign(vec(0, 0, 1))
        assert label in ("Speaker 1", "Speaker 2")

    def test_zero_vector_is_ignored(self) -> None:
        c = SpeakerClusterer()
        assert c.assign(vec(0, 0, 0)) == (None, 0.0)


def test_diarize_track_utterances_clusters_by_true_speaker() -> None:
    """A fake embedder keyed to the active manifest speaker should yield one
    stable Speaker-N label per real speaker."""
    manifest = load_manifest()
    ensure_fixtures()
    remote = manifest["mixed_speakers"]
    # Map each mixed speaker to a distinct one-hot embedding by their utterance windows.
    windows: list[tuple[int, int, str]] = []  # (t0, t1, speaker_key)
    for u in manifest["utterances"]:
        if u["speaker"] in remote:
            windows.append((u["t0_ms"], u["t1_ms"], u["speaker"]))
    onehot = {key: np.eye(len(remote), dtype=np.float32)[i] for i, key in enumerate(remote)}

    def speaker_at(t0_ms: int, t1_ms: int) -> str | None:
        mid = (t0_ms + t1_ms) / 2
        for w0, w1, key in windows:
            if w0 <= mid <= w1:
                return key
        # Grouping can merge adjacent utterances so a midpoint lands in a gap;
        # fall back to the nearest window's speaker.
        return min(windows, key=lambda w: abs(mid - (w[0] + w[1]) / 2))[2]

    class FakeEmbedder:
        def embed(self, audio):  # noqa: ANN001
            # audio carries (t0, t1) via a tiny tagged array from our fake slicer.
            t0, t1 = int(audio[0]), int(audio[1])
            key = speaker_at(t0, t1)
            return onehot[key] if key else None

    # Build segments whose word windows match the manifest utterances.
    words = [{"t0_ms": w0, "t1_ms": w1, "text": "x", "prob": 1.0} for (w0, w1, _k) in windows]
    segments = [{"words": [w]} for w in words]

    # Patch slice_window to return a (t0, t1) tag instead of real audio.
    import tablescribe.pipeline.attribution.assign as a

    def fake_slice(samples, rate, t0_ms, t1_ms):  # noqa: ANN001
        return np.asarray([t0_ms, t1_ms], dtype=np.float32)

    orig = a.slice_window
    a.slice_window = fake_slice
    try:
        clusterer = SpeakerClusterer(threshold=0.5, max_speakers=8)
        utterances = a.diarize_track_utterances(
            session_id=1,
            track=SimpleNamespace(id=9),
            segments=segments,
            audio=np.zeros(10, dtype=np.float32),
            rate=16000,
            clusterer=clusterer,
            embedder=FakeEmbedder(),
        )
    finally:
        a.slice_window = orig

    # One cluster label per real speaker; each utterance labelled Speaker N.
    distinct_labels = {u.speaker_label for u in utterances}
    assert len(distinct_labels) == len(remote)
    assert all(u.player_id is None for u in utterances)
    assert all(u.speaker_label.startswith("Speaker ") for u in utterances)


def test_finalize_accepts_lone_mixed_track(client: TestClient) -> None:
    from helpers import make_wav_bytes

    campaign_id = client.post("/api/campaigns", json={"name": "Solo"}).json()["id"]
    session_id = client.post(
        "/api/sessions", json={"campaign_id": campaign_id, "title": "In person"}
    ).json()["id"]
    resp = client.post(
        f"/api/sessions/{session_id}/tracks",
        files={"file": ("mixed.wav", make_wav_bytes(), "audio/wav")},
        data={"kind": "mixed"},
    )
    assert resp.status_code == 200
    # No speaking events: diarization mode. Finalize must be accepted now.
    assert client.post(f"/api/sessions/{session_id}/finalize").status_code == 200


def test_diarization_end_to_end_with_fake_embedder(
    client: TestClient, run_worker: Callable[[], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Full pipeline on the mixed fixture with a fake embedder, then map a
    Speaker label onto a roster player via the bulk endpoint."""
    fixture_dir = ensure_fixtures()
    manifest = load_manifest()
    campaign_id, player_by_speaker = setup_campaign_from_manifest(client, manifest)

    class FakeEmbedder:
        def embed(self, audio):  # noqa: ANN001 - deterministic 2-cluster split by energy
            import numpy as np

            n = len(audio)
            return np.asarray([n % 2, (n + 1) % 2], dtype=np.float32)

    monkeypatch.setattr(assign_mod, "make_embedder", lambda settings: FakeEmbedder())

    session_id = client.post(
        "/api/sessions", json={"campaign_id": campaign_id, "title": "Diarized"}
    ).json()["id"]
    client.post(
        f"/api/sessions/{session_id}/tracks",
        files={"file": ("mixed.wav", (fixture_dir / "mixed.wav").read_bytes(), "audio/wav")},
        data={"kind": "mixed"},
    )
    assert client.post(f"/api/sessions/{session_id}/finalize").status_code == 200
    run_worker()

    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "ready", [
        (j["stage"], j["status"], j["log"][-1500:]) for j in detail["jobs"]
    ]
    transcript = client.get(f"/api/sessions/{session_id}/transcript").json()
    assert transcript
    labels = {u["speaker_label"] for u in transcript}
    assert any(label.startswith("Speaker ") for label in labels)

    # Map one detected speaker onto a real player; every line updates.
    target = next(label for label in labels if label.startswith("Speaker "))
    lena_id = player_by_speaker["lena"]
    n = client.post(
        f"/api/sessions/{session_id}/map-speaker",
        json={"speaker_label": target, "player_id": lena_id},
    ).json()
    assert n >= 1
    after = client.get(f"/api/sessions/{session_id}/transcript").json()
    assert any(u["player_id"] == lena_id for u in after)
