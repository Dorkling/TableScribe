"""M1 API tests: auth, campaigns/roster, sessions, uploads, events, finalize, worker."""

from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from helpers import make_wav_bytes

WAV_BYTES = make_wav_bytes()


def make_campaign(client: TestClient, name: str = "Curse of the Bone Throne") -> int:
    resp = client.post("/api/campaigns", json={"name": name, "glossary_text": "Mira Thorn"})
    assert resp.status_code == 200
    return resp.json()["id"]


def add_player(client: TestClient, campaign_id: int, **kwargs) -> dict:
    body = {"display_name": "Lena", "character_name": "Mira Thorn"}
    body.update(kwargs)
    resp = client.post(f"/api/campaigns/{campaign_id}/players", json=[body])
    assert resp.status_code == 200
    return resp.json()[0]


def make_session(client: TestClient, campaign_id: int, title: str = "Session 1") -> int:
    resp = client.post("/api/sessions", json={"campaign_id": campaign_id, "title": title})
    assert resp.status_code == 200
    assert resp.json()["status"] == "draft"
    return resp.json()["id"]


def upload_track(client: TestClient, session_id: int, kind: str, player_id: int | None = None):
    data = {"kind": kind}
    if player_id is not None:
        data["player_id"] = str(player_id)
    return client.post(
        f"/api/sessions/{session_id}/tracks",
        files={"file": ("voice.wav", WAV_BYTES, "audio/wav")},
        data=data,
    )


def test_auth_required(anon_client: TestClient) -> None:
    assert anon_client.post("/api/campaigns", json={"name": "x"}).status_code == 401
    anon_client.headers["Authorization"] = "Bearer wrong-token"
    assert anon_client.post("/api/campaigns", json={"name": "x"}).status_code == 401
    assert anon_client.get("/health").status_code == 200


def test_campaign_and_roster_upsert(client: TestClient) -> None:
    campaign_id = make_campaign(client)
    player = add_player(client, campaign_id, discord_user_id="111", is_gm=False)

    updated = client.post(
        f"/api/campaigns/{campaign_id}/players",
        json=[
            {
                "id": player["id"],
                "display_name": "Lena",
                "character_name": "Mira Thorn",
                "is_gm": False,
                "ignore": False,
                "discord_user_id": "222",
            },
            {"display_name": "James", "character_name": "", "is_gm": True},
        ],
    )
    assert updated.status_code == 200
    detail = client.get(f"/api/campaigns/{campaign_id}").json()
    assert len(detail["players"]) == 2
    by_name = {p["display_name"]: p for p in detail["players"]}
    assert by_name["Lena"]["discord_user_id"] == "222"
    assert by_name["James"]["is_gm"] is True


def test_track_upload_validation(client: TestClient) -> None:
    campaign_id = make_campaign(client)
    session_id = make_session(client, campaign_id)
    resp = upload_track(client, session_id, "speaker")
    assert resp.status_code == 422
    assert "player_id" in resp.json()["detail"]

    other_campaign = make_campaign(client, "Other")
    foreign_player = add_player(client, other_campaign)
    resp = upload_track(client, session_id, "speaker", player_id=foreign_player["id"])
    assert resp.status_code == 422


def test_finalize_validation_failures(client: TestClient) -> None:
    campaign_id = make_campaign(client)

    empty_session = make_session(client, campaign_id)
    resp = client.post(f"/api/sessions/{empty_session}/finalize")
    assert resp.status_code == 422
    assert "no audio" in resp.json()["detail"]

    # A lone mixed track with no speaking events is now valid (diarization mode).
    mixed_only = make_session(client, campaign_id)
    assert upload_track(client, mixed_only, "mixed").status_code == 200
    assert client.post(f"/api/sessions/{mixed_only}/finalize").status_code == 200

    two_mixed = make_session(client, campaign_id)
    assert upload_track(client, two_mixed, "mixed").status_code == 200
    assert upload_track(client, two_mixed, "mixed").status_code == 200
    resp = client.post(f"/api/sessions/{two_mixed}/finalize")
    assert resp.status_code == 422
    assert "exactly one" in resp.json()["detail"]


def test_per_speaker_happy_path_with_stub_pipeline(
    client: TestClient, run_worker: Callable[[], None], stub_transcription: None
) -> None:
    campaign_id = make_campaign(client)
    player = add_player(client, campaign_id)
    session_id = make_session(client, campaign_id)

    resp = upload_track(client, session_id, "speaker", player_id=player["id"])
    assert resp.status_code == 200
    assert resp.json()["kind"] == "speaker"

    resp = client.post(f"/api/sessions/{session_id}/finalize")
    assert resp.status_code == 200
    assert resp.json()["status"] == "processing"
    assert [j["stage"] for j in resp.json()["jobs"]] == ["preprocess"]

    run_worker()

    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "ready"
    stages = [j["stage"] for j in detail["jobs"]]
    assert stages == ["preprocess", "transcribe", "attribute", "fuse", "recap"]
    assert all(j["status"] == "done" for j in detail["jobs"])


def test_mixed_mode_happy_path(
    client: TestClient, run_worker: Callable[[], None], stub_transcription: None
) -> None:
    campaign_id = make_campaign(client)
    add_player(client, campaign_id, discord_user_id="111")
    session_id = make_session(client, campaign_id)

    assert upload_track(client, session_id, "mixed").status_code == 200
    events = [
        {
            "ts_ms": 1000,
            "source": "discord_rpc",
            "type": "speaking",
            "payload": {"user_id": "111", "state": "start"},
        },
        {
            "ts_ms": 2500,
            "source": "discord_rpc",
            "type": "speaking",
            "payload": {"user_id": "111", "state": "stop"},
        },
        {"ts_ms": 60000, "source": "manual", "type": "marker", "payload": {"label": "combat"}},
    ]
    resp = client.post(f"/api/sessions/{session_id}/events", json=events)
    assert resp.status_code == 200
    assert len(resp.json()) == 3

    assert client.post(f"/api/sessions/{session_id}/finalize").status_code == 200
    run_worker()
    assert client.get(f"/api/sessions/{session_id}").json()["status"] == "ready"


def test_stage_failure_records_traceback(
    client: TestClient, run_worker: Callable[[], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(db, session_id, settings):  # noqa: ANN001
        raise RuntimeError("preprocess exploded")

    monkeypatch.setattr("tablescribe.pipeline.preprocess.run", boom)

    campaign_id = make_campaign(client)
    player = add_player(client, campaign_id)
    session_id = make_session(client, campaign_id)
    upload_track(client, session_id, "speaker", player_id=player["id"])
    client.post(f"/api/sessions/{session_id}/finalize")

    run_worker()

    detail = client.get(f"/api/sessions/{session_id}").json()
    assert detail["status"] == "failed"
    job = detail["jobs"][0]
    assert job["status"] == "failed"
    assert "preprocess exploded" in job["log"]
    assert job["attempts"] == 1


def test_utterance_reassignment(app: FastAPI, client: TestClient) -> None:
    from tablescribe.models import Utterance

    campaign_id = make_campaign(client)
    lena = add_player(client, campaign_id)
    session_id = make_session(client, campaign_id)

    with app.state.session_factory() as db:
        utterance = Utterance(
            session_id=session_id,
            t0_ms=1000,
            t1_ms=2000,
            speaker_label="unknown:999",
            text="We are NOT opening the sarcophagus.",
            confidence=0.5,
        )
        db.add(utterance)
        db.commit()
        utterance_id = utterance.id

    transcript = client.get(f"/api/sessions/{session_id}/transcript").json()
    assert len(transcript) == 1
    assert transcript[0]["player_id"] is None

    resp = client.patch(f"/api/utterances/{utterance_id}", json={"player_id": lena["id"]})
    assert resp.status_code == 200
    assert resp.json()["player_id"] == lena["id"]
    assert resp.json()["speaker_label"] == "Lena"

    assert client.patch("/api/utterances/99999", json={"player_id": lena["id"]}).status_code == 404
