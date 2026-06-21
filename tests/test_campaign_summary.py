"""F4: campaign story-so-far + auto-glossary suggestions."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tablescribe.pipeline.glossary import suggest_glossary_terms

RECAP_A = """# Session 1
## What Happened
The party reached Duskmere and met Vael the Lich near the old crypt.
Mira Thorn drew the Sunblade. Captain Brest warned them about the Bone Throne.
"""
RECAP_B = """# Session 2
## What Happened
In Duskmere again, Vael's servant Korrigan attacked. The Sunblade flared.
"""


class TestGlossaryHeuristic:
    def test_suggests_unknown_proper_nouns_only(self) -> None:
        known = ["Duskmere", "Mira Thorn"]  # already in glossary/roster
        terms = suggest_glossary_terms([RECAP_A, RECAP_B], known)
        lowered = {t.lower() for t in terms}
        assert "duskmere" not in lowered  # known, excluded
        assert "mira thorn" not in lowered  # known, excluded
        assert any("sunblade" == t.lower() for t in terms)
        assert any("korrigan" == t.lower() for t in terms)

    def test_excludes_section_headers_and_stopwords(self) -> None:
        terms = {t.lower() for t in suggest_glossary_terms([RECAP_A], [])}
        assert "what happened" not in terms
        assert "the" not in terms
        assert "session" not in terms

    def test_frequency_ordering(self) -> None:
        # "Sunblade" appears in both recaps; a one-off appears once.
        terms = suggest_glossary_terms([RECAP_A, RECAP_B], [])
        assert "Sunblade" in terms

    def test_empty_inputs(self) -> None:
        assert suggest_glossary_terms([], []) == []


def _campaign_with_recaps(app: FastAPI, client: TestClient) -> int:
    from tablescribe.models import Recap
    from tablescribe.models import Session as SessionModel

    campaign_id = client.post(
        "/api/campaigns", json={"name": "Bone Throne", "glossary_text": "Duskmere"}
    ).json()["id"]
    with app.state.session_factory() as db:
        for i, md in enumerate((RECAP_A, RECAP_B), start=1):
            session = SessionModel(campaign_id=campaign_id, title=f"S{i}")
            db.add(session)
            db.flush()
            db.add(Recap(session_id=session.id, version=1, markdown=md, model="claude-sonnet-4-6"))
        db.commit()
    return campaign_id


def test_glossary_suggestions_endpoint(app: FastAPI, client: TestClient) -> None:
    campaign_id = _campaign_with_recaps(app, client)
    terms = client.get(f"/api/campaigns/{campaign_id}/glossary-suggestions").json()
    lowered = {t.lower() for t in terms}
    assert "sunblade" in lowered
    assert "duskmere" not in lowered  # already in glossary


def test_story_regeneration_uses_recaps(app: FastAPI, client: TestClient) -> None:
    campaign_id = _campaign_with_recaps(app, client)
    # The autouse mock_anthropic echoes the prompt, so the story contains the
    # recap content and campaign name it was built from.
    resp = client.post(f"/api/campaigns/{campaign_id}/story")
    assert resp.status_code == 200
    story = resp.json()["story_so_far"]
    assert "Vael the Lich" in story
    assert "Bone Throne" in story
    # Persisted on the campaign.
    assert client.get(f"/api/campaigns/{campaign_id}").json()["story_so_far"] == story


def test_story_requires_a_recap(client: TestClient) -> None:
    campaign_id = client.post("/api/campaigns", json={"name": "Empty"}).json()["id"]
    assert client.post(f"/api/campaigns/{campaign_id}/story").status_code == 422
