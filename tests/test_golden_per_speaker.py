"""M2 golden test: per-speaker tracks mode end to end through real transcription.

Threshold (SPEC section 11): >= 95 percent of manifest words appear in some
utterance assigned to the correct player, aligned by timestamp window.
"""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from helpers import (
    attribution_coverage,
    ensure_fixtures,
    load_manifest,
    setup_campaign_from_manifest,
)


@pytest.fixture(scope="session")
def fixture_dir() -> Path:
    return ensure_fixtures()


def test_per_speaker_golden(
    client: TestClient, run_worker: Callable[[], None], fixture_dir: Path
) -> None:
    manifest = load_manifest()
    campaign_id, player_by_speaker = setup_campaign_from_manifest(client, manifest)

    session_id = client.post(
        "/api/sessions", json={"campaign_id": campaign_id, "title": "Session 1"}
    ).json()["id"]

    for speaker in manifest["speakers"]:
        wav = (fixture_dir / speaker["track"]).read_bytes()
        resp = client.post(
            f"/api/sessions/{session_id}/tracks",
            files={"file": (speaker["track"], wav, "audio/wav")},
            data={"kind": speaker["kind"], "player_id": str(player_by_speaker[speaker["key"]])},
        )
        assert resp.status_code == 200, resp.text

    assert client.post(f"/api/sessions/{session_id}/finalize").status_code == 200
    run_worker()

    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "ready", [
        (j["stage"], j["status"], j["log"][-2000:]) for j in detail["jobs"]
    ]

    transcript = client.get(f"/api/sessions/{session_id}/transcript").json()
    assert transcript, "transcription produced no utterances"

    coverage = attribution_coverage(manifest["utterances"], transcript, player_by_speaker)
    assert coverage >= 0.95, f"per-speaker word coverage {coverage:.3f} < 0.95"
