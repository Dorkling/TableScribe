"""Campaign and roster endpoints."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from tablescribe.api.deps import get_db, require_token
from tablescribe.models import Campaign, Player
from tablescribe.schemas import (
    CampaignCreate,
    CampaignOut,
    GlossaryUpdate,
    PlayerIn,
    PlayerOut,
)

router = APIRouter(prefix="/api/campaigns", dependencies=[Depends(require_token)])


@router.post("", response_model=CampaignOut)
def create_campaign(body: CampaignCreate, db: Session = Depends(get_db)) -> Campaign:
    campaign = Campaign(name=body.name, glossary_text=body.glossary_text)
    db.add(campaign)
    db.commit()
    db.refresh(campaign)
    return campaign


def get_campaign_or_404(db: Session, campaign_id: int) -> Campaign:
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign


@router.get("/{campaign_id}", response_model=CampaignOut)
def get_campaign(campaign_id: int, db: Session = Depends(get_db)) -> Campaign:
    return get_campaign_or_404(db, campaign_id)


@router.post("/{campaign_id}/glossary", response_model=CampaignOut)
def update_glossary(
    campaign_id: int, body: GlossaryUpdate, db: Session = Depends(get_db)
) -> Campaign:
    campaign = get_campaign_or_404(db, campaign_id)
    campaign.glossary_text = body.glossary_text
    db.commit()
    db.refresh(campaign)
    return campaign


@router.post("/{campaign_id}/players", response_model=list[PlayerOut])
def upsert_players(
    campaign_id: int, body: list[PlayerIn], db: Session = Depends(get_db)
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
