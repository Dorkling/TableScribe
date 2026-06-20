"""Chunked upload client. Talks to the TableScribe API over httpx; the same
code path is used by both `record` and `simulate`."""

from typing import Any

import httpx


class Uploader:
    def __init__(self, base_url: str, token: str, client: httpx.Client | None = None) -> None:
        self.token = token
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"))
        self._headers = {"Authorization": f"Bearer {token}"}

    def create_session(self, campaign_id: int, title: str, notes_text: str = "") -> int:
        resp = self._client.post(
            "/api/sessions",
            headers=self._headers,
            json={"campaign_id": campaign_id, "title": title, "notes_text": notes_text},
        )
        resp.raise_for_status()
        return resp.json()["id"]

    def upload_chunk(
        self,
        session_id: int,
        track_key: str,
        seq: int,
        t0_ms: int,
        wav_bytes: bytes,
        kind: str = "mixed",
        player_id: int | None = None,
    ) -> dict[str, Any]:
        data = {
            "track_key": track_key,
            "seq": str(seq),
            "t0_ms": str(t0_ms),
            "kind": kind,
        }
        if player_id is not None:
            data["player_id"] = str(player_id)
        resp = self._client.post(
            f"/api/sessions/{session_id}/chunks",
            headers=self._headers,
            data=data,
            files={"audio": (f"{track_key}_{seq}.wav", wav_bytes, "audio/wav")},
        )
        resp.raise_for_status()
        return resp.json()

    def post_events(self, session_id: int, events: list[dict]) -> None:
        if not events:
            return
        resp = self._client.post(
            f"/api/sessions/{session_id}/events", headers=self._headers, json=events
        )
        resp.raise_for_status()

    def finalize(self, session_id: int) -> dict[str, Any]:
        resp = self._client.post(f"/api/sessions/{session_id}/finalize", headers=self._headers)
        resp.raise_for_status()
        return resp.json()

    def session_url(self, session_id: int) -> str:
        return f"{self._client.base_url}/sessions/{session_id}"

    def close(self) -> None:
        # Only close a client we created; an injected client is the caller's.
        if self._owns_client:
            self._client.close()
