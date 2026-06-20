"""M4 recap tests: prompt construction, mocked Anthropic client, chunking fallback.

No network is ever touched: the Anthropic client is mocked to echo its prompt.
"""

from types import SimpleNamespace

import pytest

from tablescribe.config import Settings
from tablescribe.pipeline import recap as recap_mod
from tablescribe.pipeline.fusion import build_fused_text
from tablescribe.pipeline.recap import (
    build_recap_prompt,
    chunk_timeline,
    estimate_tokens,
    generate_recap,
)


def player(id, display_name, character_name="", is_gm=False):  # noqa: A002
    return SimpleNamespace(
        id=id, display_name=display_name, character_name=character_name, is_gm=is_gm
    )


def utterance(t0_ms, text, player_id=None, speaker_label=""):
    return SimpleNamespace(t0_ms=t0_ms, text=text, player_id=player_id, speaker_label=speaker_label)


def marker(ts_ms, label):
    return SimpleNamespace(ts_ms=ts_ms, type="marker", payload={"label": label})


class EchoClient:
    """Mock Anthropic client whose response text is the prompt it received."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, *, model, max_tokens, messages):  # noqa: ANN001
        prompt = messages[0]["content"]
        self.prompts.append(prompt)
        return SimpleNamespace(
            content=[SimpleNamespace(text=prompt)],
            usage=SimpleNamespace(input_tokens=len(prompt) // 4, output_tokens=10),
        )


@pytest.fixture()
def small_settings() -> Settings:
    return Settings(_env_file=None, recap_model="claude-sonnet-4-6")


def sample_world():
    campaign = SimpleNamespace(
        name="Curse of the Bone Throne", glossary_text="Duskmere, Vael the Lich"
    )
    players = [player(1, "Lena", "Mira Thorn"), player(2, "James", is_gm=True)]
    session = SimpleNamespace(title="Session 7: The Crypt", notes_text="They seek the Sunblade.")
    return campaign, players, session


def test_prompt_contains_roster_glossary_markers_and_attributed_quote(
    small_settings: Settings,
) -> None:
    campaign, players, session = sample_world()
    players_by_id = {p.id: p for p in players}
    utterances = [
        utterance(872_000, "We are NOT opening the sarcophagus.", player_id=1),
        utterance(901_000, "Roll initiative.", player_id=2),
    ]
    events = [marker(880_000, "combat starts"), marker(120_000, "treasure room discovered")]
    timeline = build_fused_text(utterances, events, players_by_id)

    client = EchoClient()
    markdown, handout, usage = generate_recap(
        client, small_settings, campaign, players, session, timeline
    )

    # Echoed prompt == returned markdown.
    assert "Lena plays Mira Thorn." in markdown
    assert "James is the GM." in markdown
    assert "Duskmere, Vael the Lich" in markdown
    assert "combat starts" in markdown
    assert "treasure room discovered" in markdown
    # The known quote stays attributed to the right character/player.
    assert "Mira Thorn (Lena): We are NOT opening the sarcophagus." in markdown
    # DM prep section is present in the full recap prompt.
    assert "Loose Ends & Next-Session Prep" in markdown
    assert usage["input_tokens"] > 0
    # One recap call + one handout call, no chunking.
    assert len(client.prompts) == 2
    # The handout prompt is derived from the full recap and is spoiler-free.
    assert "Player Recap" in handout
    assert "spoiler-free" in handout


def test_build_recap_prompt_has_all_sections(small_settings: Settings) -> None:
    campaign, players, session = sample_world()
    prompt = build_recap_prompt(campaign, players, session, "[00:00:01] Mira (Lena): hi")
    for section in [
        "# Session 7: The Crypt",
        "## TL;DR",
        "## What Happened",
        "## Key Decisions",
        "## Combat and Outcomes",
        "## NPCs Encountered",
        "## Loot and Rewards",
        "## Open Threads",
        "## Memorable Quotes",
        "## Loose Ends & Next-Session Prep",
    ]:
        assert section in prompt


def test_chunk_timeline_breaks_at_markers() -> None:
    lines = []
    for i in range(20):
        lines.append(f"[00:{i:02d}:00] Mira (Lena): line number {i} with some words here")
    lines.insert(10, "[00:09:30] >>> MARKER: combat starts")
    timeline = "\n".join(lines)
    chunks = chunk_timeline(timeline, max_chars=400)
    assert len(chunks) > 1
    # The marker should begin a chunk rather than sit mid-chunk-tail.
    assert any(c.startswith("[00:09:30] >>> MARKER: combat starts") for c in chunks)


def test_chunking_fallback_runs_map_then_reduce(small_settings: Settings) -> None:
    campaign, players, session = sample_world()
    players_by_id = {p.id: p for p in players}
    # Build a long timeline that exceeds a tiny token budget to force chunking.
    utterances = [
        utterance(i * 1000, f"Mira says line {i} with plenty of words to fill space", player_id=1)
        for i in range(200)
    ]
    events = [marker(50_000, "combat starts"), marker(150_000, "treasure room discovered")]
    timeline = build_fused_text(utterances, events, players_by_id)

    small_settings.recap_max_input_tokens = 200  # ~800 chars; timeline is far larger
    assert estimate_tokens(timeline) > small_settings.recap_max_input_tokens

    client = EchoClient()
    markdown, handout, usage = generate_recap(
        client, small_settings, campaign, players, session, timeline
    )

    assert usage["map_calls"] >= 2  # multiple map summaries
    # map calls + the reduce (recap) call + the handout call
    assert len(client.prompts) == usage["map_calls"] + 2
    # The reduce prompt is the full recap template with all sections.
    assert "## Memorable Quotes" in client.prompts[-2]
    assert "## TL;DR" in markdown
    assert "Player Recap" in handout


def test_recap_run_persists_versioned_row(client, run_worker, monkeypatch, app, settings) -> None:
    """End to end through the worker with stubbed transcription + mocked client."""
    from helpers import make_wav_bytes
    from tablescribe.models import Recap

    monkeypatch.setattr(
        "tablescribe.pipeline.transcribe.run",
        lambda db, sid, st: _fake_transcribe(st, sid),
    )
    monkeypatch.setattr(recap_mod, "get_client", lambda settings: EchoClient())

    campaign_id = client.post("/api/campaigns", json={"name": "C", "glossary_text": "Vael"}).json()[
        "id"
    ]
    lena = client.post(
        f"/api/campaigns/{campaign_id}/players",
        json=[{"display_name": "Lena", "character_name": "Mira"}],
    ).json()[0]
    session_id = client.post(
        "/api/sessions", json={"campaign_id": campaign_id, "title": "S1"}
    ).json()["id"]
    client.post(
        f"/api/sessions/{session_id}/tracks",
        files={"file": ("a.wav", make_wav_bytes(), "audio/wav")},
        data={"kind": "speaker", "player_id": str(lena["id"])},
    )
    client.post(f"/api/sessions/{session_id}/finalize")
    run_worker()

    assert client.get(f"/api/sessions/{session_id}").json()["status"] == "ready"
    md = client.get(f"/api/sessions/{session_id}/recap.md").text
    assert "## TL;DR" in md
    handout = client.get(f"/api/sessions/{session_id}/handout.md").text
    assert "Player Recap" in handout

    # Regenerate bumps the version.
    client.post(f"/api/sessions/{session_id}/recap")
    run_worker()
    with app.state.session_factory() as db:
        versions = sorted(r.version for r in db.query(Recap).all())
    assert versions == [1, 2]


def _fake_transcribe(settings, session_id):
    """Write a minimal transcript JSON so attribute/fuse have words to work with."""
    import json

    from sqlalchemy import select

    from tablescribe.db import make_engine, make_session_factory
    from tablescribe.models import Track
    from tablescribe.pipeline.transcribe import transcript_path

    factory = make_session_factory(make_engine(settings.tablescribe_db_url))
    with factory() as db:
        track = db.scalars(select(Track).where(Track.session_id == session_id)).first()
        dest = transcript_path(settings.tablescribe_data_dir, session_id, track.id)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(
            json.dumps(
                {
                    "track_id": track.id,
                    "segments": [
                        {
                            "t0_ms": 1000,
                            "t1_ms": 2000,
                            "text": "We are not opening it.",
                            "words": [
                                {"t0_ms": 1000, "t1_ms": 1200, "text": "We", "prob": 1.0},
                                {"t0_ms": 1200, "t1_ms": 1600, "text": "are", "prob": 1.0},
                                {"t0_ms": 1600, "t1_ms": 2000, "text": "not.", "prob": 1.0},
                            ],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
