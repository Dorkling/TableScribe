"""F5: Discord-free single-device recording path (capture -> mixed track -> diarize).

Uses SimAudio as the capture source and the in-process TestClient as the
uploader transport, so the whole record->diarize path runs without Discord,
real audio devices, sherpa-onnx, or network.
"""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient

from conftest import TOKEN
from helpers import ensure_fixtures
from tablescribe_helper.capture import SimAudio
from tablescribe_helper.main import run_record_local
from tablescribe_helper.uploader import Uploader


def test_record_local_creates_diarized_session(
    client: TestClient, run_worker: Callable[[], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture_dir = ensure_fixtures()

    class FakeEmbedder:
        def embed(self, audio):  # noqa: ANN001
            import numpy as np

            return np.asarray([len(audio) % 2, (len(audio) + 1) % 2], dtype=np.float32)

    monkeypatch.setattr(
        "tablescribe.pipeline.attribution.assign.make_embedder",
        lambda settings: FakeEmbedder(),
    )

    campaign_id = client.post("/api/campaigns", json={"name": "In-person table"}).json()["id"]
    uploader = Uploader(str(client.base_url), TOKEN, client=client)
    capture = SimAudio(fixture_dir / "mixed.wav", chunk_ms=30_000)

    session_id = run_record_local(uploader, capture, campaign_id, title="Friday night")

    # One mixed track was created from the chunks; no speaking events were sent.
    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "processing"
    assert [t["kind"] for t in detail["tracks"]] == ["mixed"]

    run_worker()

    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "ready", [
        (j["stage"], j["status"], j["log"][-1500:]) for j in detail["jobs"]
    ]
    transcript = client.get(f"/api/sessions/{session_id}/transcript").json()
    assert transcript
    # Diarization labelled speakers (no roster mapping yet).
    assert all(u["player_id"] is None for u in transcript)
    assert any(u["speaker_label"].startswith("Speaker ") for u in transcript)
