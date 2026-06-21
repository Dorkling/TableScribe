"""Seed a demo campaign + roster against a running TableScribe server.

Usage:
    TABLESCRIBE_SERVER=http://localhost:8000 TABLESCRIBE_TOKEN=change-me \
        uv run python scripts/seed_demo.py

So a fresh deployment isn't an empty table when you first log in.
"""

import os
import sys

import httpx

SERVER = os.environ.get("TABLESCRIBE_SERVER", "http://localhost:8000").rstrip("/")
TOKEN = os.environ.get("TABLESCRIBE_TOKEN", "change-me")

ROSTER = [
    {"display_name": "James", "character_name": "", "is_gm": True},
    {"display_name": "Lena", "character_name": "Mira Thorn", "discord_user_id": "1001"},
    {"display_name": "Tom", "character_name": "Brutus Ironhide", "discord_user_id": "1002"},
    {"display_name": "Ana", "character_name": "Sage Willow", "discord_user_id": "1003"},
]


def main() -> int:
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with httpx.Client(base_url=SERVER, headers=headers, timeout=30) as client:
        try:
            client.get("/health").raise_for_status()
        except Exception as exc:  # noqa: BLE001
            print(f"Cannot reach {SERVER}: {exc}", file=sys.stderr)
            return 1
        campaign = client.post(
            "/api/campaigns",
            json={
                "name": "Curse of the Bone Throne",
                "glossary_text": "Duskmere, Vael the Lich, Sunblade, the Bone Throne",
            },
        ).json()
        client.post(f"/api/campaigns/{campaign['id']}/players", json=ROSTER).raise_for_status()
        cid = campaign["id"]
        print(f"Seeded campaign #{cid} 'Curse of the Bone Throne' with {len(ROSTER)} players.")
        print(f"Open {SERVER}/campaigns/{cid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
