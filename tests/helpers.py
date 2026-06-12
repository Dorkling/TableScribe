"""Shared helpers for tests: tiny WAV synthesis, fixture loading, coverage metrics."""

import io
import json
import subprocess
import sys
import wave
from pathlib import Path

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def make_wav_bytes(duration_ms: int = 300, rate: int = 8000) -> bytes:
    """A small valid silent WAV for upload tests."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(b"\x00\x00" * (rate * duration_ms // 1000))
    return buf.getvalue()


def ensure_fixtures() -> Path:
    """Generate the synthetic session fixtures once per checkout if missing."""
    if not (FIXTURES_DIR / "manifest.json").exists():
        script = Path(__file__).parent / "make_fixtures.py"
        subprocess.run([sys.executable, str(script)], check=True)
    return FIXTURES_DIR


def load_manifest() -> dict:
    return json.loads((FIXTURES_DIR / "manifest.json").read_text(encoding="utf-8"))


def setup_campaign_from_manifest(client, manifest: dict) -> tuple[int, dict[str, int]]:
    """Create campaign + roster; return (campaign_id, player_id by speaker key)."""
    resp = client.post(
        "/api/campaigns",
        json={"name": "Curse of the Bone Throne", "glossary_text": manifest["glossary"]},
    )
    campaign_id = resp.json()["id"]
    roster = [
        {
            "display_name": s["player_name"],
            "character_name": s["character_name"],
            "discord_user_id": s["user_id"],
            "is_gm": s["is_gm"],
        }
        for s in manifest["speakers"]
    ]
    players = client.post(f"/api/campaigns/{campaign_id}/players", json=roster).json()
    by_speaker = {s["key"]: p["id"] for s, p in zip(manifest["speakers"], players, strict=True)}
    return campaign_id, by_speaker


def word_midpoints(utterance: dict) -> list[tuple[str, float]]:
    """Approximate (word, midpoint_ms) pairs by spreading words evenly over the window."""
    words = utterance["text"].split()
    t0, t1 = utterance["t0_ms"], utterance["t1_ms"]
    span = t1 - t0
    return [(w, t0 + (i + 0.5) * span / len(words)) for i, w in enumerate(words)]


def attribution_coverage(
    manifest_utterances: list[dict],
    transcript: list[dict],
    expected_player_by_speaker: dict[str, int],
    pad_ms: int = 400,
) -> float:
    """Fraction of manifest words that fall inside some utterance assigned to the
    correct player (aligned by timestamp window, not exact string match)."""
    covered = 0
    total = 0
    for manifest_utterance in manifest_utterances:
        expected = expected_player_by_speaker[manifest_utterance["speaker"]]
        candidates = [u for u in transcript if u["player_id"] == expected]
        for _word, mid_ms in word_midpoints(manifest_utterance):
            total += 1
            if any(u["t0_ms"] - pad_ms <= mid_ms <= u["t1_ms"] + pad_ms for u in candidates):
                covered += 1
    return covered / total if total else 0.0
