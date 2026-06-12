from fastapi.testclient import TestClient


def test_health(anon_client: TestClient) -> None:
    resp = anon_client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
