"""M4 UI tests: login cookie flow, page auth gating, cookie-authed API access."""

from fastapi.testclient import TestClient

from conftest import TOKEN


def test_login_required_redirects(app) -> None:
    client = TestClient(app, follow_redirects=False)
    resp = client.get("/")
    assert resp.status_code == 303
    assert resp.headers["location"] == "/login"


def test_login_rejects_bad_token(app) -> None:
    client = TestClient(app, follow_redirects=False)
    resp = client.post("/login", data={"token": "nope"})
    assert resp.status_code == 401


def test_login_sets_cookie_and_grants_pages(app) -> None:
    client = TestClient(app, follow_redirects=False)
    resp = client.post("/login", data={"token": TOKEN})
    assert resp.status_code == 303
    assert resp.headers["location"] == "/"
    # Cookie now authorizes UI pages and the API without a bearer header.
    assert client.get("/").status_code == 200
    api = client.post("/api/campaigns", json={"name": "Cookie Campaign"})
    assert api.status_code == 200


def test_full_ui_page_set_renders(app, client) -> None:
    """All seven pages render once authed (login + the six app pages)."""
    cookie_client = TestClient(app)
    cookie_client.post("/login", data={"token": TOKEN})

    assert cookie_client.get("/login").status_code == 200  # 1. login

    campaign_id = client.post("/api/campaigns", json={"name": "Bone Throne"}).json()["id"]
    player = client.post(
        f"/api/campaigns/{campaign_id}/players",
        json=[{"display_name": "Lena", "character_name": "Mira"}],
    ).json()[0]
    session_id = client.post(
        "/api/sessions", json={"campaign_id": campaign_id, "title": "S1"}
    ).json()["id"]

    assert cookie_client.get("/").status_code == 200  # 2. campaign list
    assert cookie_client.get(f"/campaigns/{campaign_id}").status_code == 200  # 3. detail
    assert (
        cookie_client.get(f"/campaigns/{campaign_id}/new-session").status_code == 200
    )  # 4. new session
    assert cookie_client.get(f"/sessions/{session_id}").status_code == 200  # 5. status
    assert (
        cookie_client.get(f"/sessions/{session_id}/transcript").status_code == 200
    )  # 6. transcript
    assert cookie_client.get(f"/sessions/{session_id}/recap").status_code == 200  # 7. recap

    # The new-session page embeds the roster for its JS dropdowns.
    body = cookie_client.get(f"/campaigns/{campaign_id}/new-session").text
    assert "Mira" in body
    assert str(player["id"]) in body


def test_logout_clears_cookie(app) -> None:
    client = TestClient(app, follow_redirects=False)
    client.post("/login", data={"token": TOKEN})
    assert client.get("/").status_code == 200
    client.post("/logout")
    assert client.get("/").status_code == 303
