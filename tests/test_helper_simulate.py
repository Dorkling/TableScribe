"""M5 integration test: the helper's `simulate` path end to end.

Drives the real ASGI app in-process via httpx ASGITransport (no network), so it
runs inside `make check`. The same `run_simulate` code path serves the `record`
command and a docker-compose run against a real URL (see HELPER_NOTES.md).
"""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import TOKEN
from helpers import ensure_fixtures, load_manifest, setup_campaign_from_manifest
from tablescribe_helper.main import run_simulate
from tablescribe_helper.uploader import Uploader


@pytest.fixture()
def sim_fixture_dir(tmp_path: Path) -> Path:
    """A simulate fixture dir: mixed.wav + operator.wav + events + markers."""
    src = ensure_fixtures()
    manifest = load_manifest()
    operator = next(s for s in manifest["speakers"] if s["kind"] == "operator_mic")
    out = tmp_path / "simfix"
    out.mkdir()
    shutil.copy(src / "mixed.wav", out / "mixed.wav")
    shutil.copy(src / operator["track"], out / "operator.wav")
    shutil.copy(src / "speaking_events.jsonl", out / "speaking_events.jsonl")
    shutil.copy(src / "markers.json", out / "markers.json")
    return out


def test_simulate_end_to_end(
    client: TestClient, run_worker: Callable[[], None], sim_fixture_dir: Path
) -> None:
    manifest = load_manifest()
    campaign_id, player_by_speaker = setup_campaign_from_manifest(client, manifest)
    operator = next(s for s in manifest["speakers"] if s["kind"] == "operator_mic")
    operator_player_id = player_by_speaker[operator["key"]]

    # The Starlette TestClient is a synchronous httpx.Client that drives the ASGI
    # app in-process, so the uploader's real code path runs without any network.
    uploader = Uploader(str(client.base_url), TOKEN, client=client)
    session_id = run_simulate(
        uploader,
        sim_fixture_dir,
        campaign_id,
        operator_player_id=operator_player_id,
    )

    # Chunks were assembled into two tracks before finalize enqueued the pipeline.
    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "processing"
    kinds = sorted(t["kind"] for t in detail["tracks"])
    assert kinds == ["mixed", "operator_mic"]

    run_worker()

    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "ready", [
        (j["stage"], j["status"], j["log"][-1500:]) for j in detail["jobs"]
    ]
    for track in detail["tracks"]:
        assert track["duration_ms"] and track["duration_ms"] > 0

    transcript = client.get(f"/api/sessions/{session_id}/transcript").json()
    assert transcript, "simulate produced no utterances"
    # At least some speech attributed to a real roster player (not all unknown).
    assert any(u["player_id"] is not None for u in transcript)
