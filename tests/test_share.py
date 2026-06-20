"""F3: player read-only share links (per-session token, public access)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient


def _seeded_session_with_handout(app: FastAPI, client: TestClient) -> int:
    from tablescribe.models import Recap

    campaign_id = client.post("/api/campaigns", json={"name": "Bone Throne"}).json()["id"]
    session_id = client.post(
        "/api/sessions", json={"campaign_id": campaign_id, "title": "S1"}
    ).json()["id"]
    with app.state.session_factory() as db:
        db.add(
            Recap(
                session_id=session_id,
                version=1,
                markdown="# DM recap\nSecret: the duke is a doppelganger.",
                player_markdown="# S1 - Player Recap\n## The Story So Far\nThe party explored.",
                model="claude-sonnet-4-6",
            )
        )
        db.commit()
    return session_id


def test_share_creates_stable_token(app: FastAPI, client: TestClient) -> None:
    session_id = _seeded_session_with_handout(app, client)
    first = client.post(f"/api/sessions/{session_id}/share").json()
    assert first["share_token"]
    assert first["share_path"] == f"/shared/{first['share_token']}"
    # Idempotent: a second call returns the same token.
    assert (
        client.post(f"/api/sessions/{session_id}/share").json()["share_token"]
        == (first["share_token"])
    )


def test_public_page_and_markdown_need_no_auth(app: FastAPI, client: TestClient) -> None:
    session_id = _seeded_session_with_handout(app, client)
    token = client.post(f"/api/sessions/{session_id}/share").json()["share_token"]

    anon = TestClient(app)  # no Authorization header / cookie
    page = anon.get(f"/shared/{token}")
    assert page.status_code == 200
    assert "Player Recap" in page.text
    # The DM-only secret never appears on the public page.
    assert "doppelganger" not in page.text

    md = anon.get(f"/shared/{token}/handout.md")
    assert md.status_code == 200
    assert "The Story So Far" in md.text
    assert "doppelganger" not in md.text


def test_unknown_or_revoked_token_is_404(app: FastAPI, client: TestClient) -> None:
    session_id = _seeded_session_with_handout(app, client)
    token = client.post(f"/api/sessions/{session_id}/share").json()["share_token"]
    anon = TestClient(app)
    assert anon.get("/shared/not-a-real-token").status_code == 404

    client.post(f"/api/sessions/{session_id}/unshare")
    assert anon.get(f"/shared/{token}").status_code == 404


def test_share_requires_auth(app: FastAPI) -> None:
    anon = TestClient(app)
    assert anon.post("/api/sessions/1/share").status_code == 401
