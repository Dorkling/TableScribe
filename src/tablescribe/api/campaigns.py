"""Campaign and roster endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc, select
from sqlalchemy.orm import Session as DbSession

from tablescribe.api.deps import get_db, get_settings_dep, require_token
from tablescribe.config import Settings
from tablescribe.models import Campaign, Player, Recap
from tablescribe.models import Session as SessionModel
from tablescribe.schemas import (
    CampaignCreate,
    CampaignOut,
    GlossaryUpdate,
    PlayerIn,
    PlayerOut,
)

router = APIRouter(prefix="/api/campaigns", dependencies=[Depends(require_token)])


@router.post("", response_model=CampaignOut)
def create_campaign(body: CampaignCreate, db: DbSession = Depends(get_db)) -> Campaign:
    campaign = Campaign(name=body.name, glossary_text=body.glossary_text)
    db.add(campaign)
    db.commit()
    db.refresh(campaign)
    return campaign


def get_campaign_or_404(db: DbSession, campaign_id: int) -> Campaign:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign


@router.get("/{campaign_id}", response_model=CampaignOut)
def get_campaign(campaign_id: int, db: DbSession = Depends(get_db)) -> Campaign:
    return get_campaign_or_404(db, campaign_id)


@router.post("/{campaign_id}/glossary", response_model=CampaignOut)
def update_glossary(
    campaign_id: int, body: GlossaryUpdate, db: DbSession = Depends(get_db)
) -> Campaign:
    campaign = get_campaign_or_404(db, campaign_id)
    campaign.glossary_text = body.glossary_text
    db.commit()
    db.refresh(campaign)
    return campaign


@router.post("/{campaign_id}/players", response_model=list[PlayerOut])
def upsert_players(
    campaign_id: int, body: list[PlayerIn], db: DbSession = Depends(get_db)
) -> list[Player]:
    get_campaign_or_404(db, campaign_id)
    result: list[Player] = []
    for entry in body:
        if entry.id is not None:
            player = db.get(Player, entry.id)
            if player is None or player.campaign_id != campaign_id:
                raise HTTPException(
                    status_code=404, detail=f"Player {entry.id} not found in campaign"
                )
        else:
            player = Player(campaign_id=campaign_id, display_name=entry.display_name)
            db.add(player)
        player.display_name = entry.display_name
        player.character_name = entry.character_name
        player.discord_user_id = entry.discord_user_id
        player.vtt_username = entry.vtt_username
        player.is_gm = entry.is_gm
        player.ignore = entry.ignore
        result.append(player)
    db.commit()
    for player in result:
        db.refresh(player)
    return result


def _latest_recaps_chronological(db: DbSession, campaign_id: int) -> list[str]:
    """Latest recap markdown for each session, oldest session first."""
    sessions = db.scalars(
        select(SessionModel)
        .where(SessionModel.campaign_id == campaign_id)
        .order_by(SessionModel.started_at, SessionModel.created_at, SessionModel.id)
    ).all()
    out: list[str] = []
    for session in sessions:
        recap = db.scalars(
            select(Recap)
            .where(Recap.session_id == session.id)
            .order_by(desc(Recap.version))
            .limit(1)
        ).first()
        if recap:
            out.append(recap.markdown)
    return out


@router.post("/{campaign_id}/story", response_model=CampaignOut)
def regenerate_story(
    campaign_id: int,
    db: DbSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Campaign:
    """Regenerate the campaign 'story so far' from every session's latest recap."""
    campaign = get_campaign_or_404(db, campaign_id)
    recaps = _latest_recaps_chronological(db, campaign_id)
    if not recaps:
        raise HTTPException(status_code=422, detail="No session recaps yet to build a story from.")
    from tablescribe.pipeline.recap import generate_story, get_client

    story, _usage = generate_story(get_client(settings), settings, campaign, recaps)
    campaign.story_so_far = story
    db.commit()
    db.refresh(campaign)
    return campaign


@router.get("/{campaign_id}/glossary-suggestions", response_model=list[str])
def glossary_suggestions(campaign_id: int, db: DbSession = Depends(get_db)) -> list[str]:
    """Suggest proper-noun glossary terms found in recaps but not yet known."""
    from tablescribe.pipeline.glossary import suggest_glossary_terms

    campaign = get_campaign_or_404(db, campaign_id)
    recaps = _latest_recaps_chronological(db, campaign_id)
    known = [campaign.glossary_text]
    for player in campaign.players:
        known.append(player.display_name)
        if player.character_name:
            known.append(player.character_name)
    return suggest_glossary_terms(recaps, known)
