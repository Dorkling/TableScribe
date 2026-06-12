"""M3 golden test: mixed plus intervals mode end to end.

Thresholds (SPEC section 11):
- >= 90 percent of words in non-overlapping regions attributed to the correct
  player,
- overlap regions must carry the true speaker in candidates or alternates
  >= 80 percent of the time.
"""

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from helpers import ensure_fixtures, load_manifest, setup_campaign_from_manifest, word_midpoints

PAD_MS = 400


@pytest.fixture(scope="session")
def fixture_dir() -> Path:
    return ensure_fixtures()


def in_overlap(mid_ms: float, overlaps: list[dict]) -> bool:
    return any(o["t0_ms"] <= mid_ms <= o["t1_ms"] for o in overlaps)


def carries_player(utterance: dict, player_id: int) -> bool:
    if utterance["player_id"] == player_id:
        return True
    return any(alt.get("player_id") == player_id for alt in utterance["alternates"] or [])


def test_mixed_mode_golden(
    client: TestClient, run_worker: Callable[[], None], fixture_dir: Path
) -> None:
    manifest = load_manifest()
    campaign_id, player_by_speaker = setup_campaign_from_manifest(client, manifest)
    operator = next(s for s in manifest["speakers"] if s["kind"] == "operator_mic")

    session_id = client.post(
        "/api/sessions", json={"campaign_id": campaign_id, "title": "Session 2"}
    ).json()["id"]

    resp = client.post(
        f"/api/sessions/{session_id}/tracks",
        files={"file": ("mixed.wav", (fixture_dir / "mixed.wav").read_bytes(), "audio/wav")},
        data={"kind": "mixed"},
    )
    assert resp.status_code == 200, resp.text
    resp = client.post(
        f"/api/sessions/{session_id}/tracks",
        files={
            "file": (
                operator["track"],
                (fixture_dir / operator["track"]).read_bytes(),
                "audio/wav",
            )
        },
        data={"kind": "operator_mic", "player_id": str(player_by_speaker[operator["key"]])},
    )
    assert resp.status_code == 200, resp.text

    events = [
        json.loads(line)
        for line in (fixture_dir / "speaking_events.jsonl").read_text().splitlines()
        if line.strip()
    ]
    markers = json.loads((fixture_dir / "markers.json").read_text(encoding="utf-8"))
    events += [
        {
            "ts_ms": m["ts_ms"],
            "source": "manual",
            "type": "marker",
            "payload": {"label": m["label"]},
        }
        for m in markers
    ]
    assert client.post(f"/api/sessions/{session_id}/events", json=events).status_code == 200

    assert client.post(f"/api/sessions/{session_id}/finalize").status_code == 200, "finalize"
    run_worker()

    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "ready", [
        (j["stage"], j["status"], j["log"][-2000:]) for j in detail["jobs"]
    ]
    transcript = client.get(f"/api/sessions/{session_id}/transcript").json()

    remote = [u for u in manifest["utterances"] if u["speaker"] in manifest["mixed_speakers"]]
    overlaps = manifest["overlaps"]

    clean_total = clean_correct = 0
    overlap_total = overlap_carried = 0
    for manifest_utterance in remote:
        expected = player_by_speaker[manifest_utterance["speaker"]]
        for _word, mid_ms in word_midpoints(manifest_utterance):
            covering = [
                u for u in transcript if u["t0_ms"] - PAD_MS <= mid_ms <= u["t1_ms"] + PAD_MS
            ]
            if in_overlap(mid_ms, overlaps):
                overlap_total += 1
                overlap_carried += any(carries_player(u, expected) for u in covering)
            else:
                clean_total += 1
                clean_correct += any(u["player_id"] == expected for u in covering)

    clean_rate = clean_correct / clean_total
    overlap_rate = overlap_carried / overlap_total if overlap_total else 1.0
    assert overlap_total > 0, "fixture has no overlap words to score"
    assert clean_rate >= 0.90, f"non-overlap attribution {clean_rate:.3f} < 0.90"
    assert overlap_rate >= 0.80, f"overlap candidate coverage {overlap_rate:.3f} < 0.80"
