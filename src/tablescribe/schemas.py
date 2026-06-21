"""Pydantic API schemas."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from tablescribe.models import JobStage, JobStatus, SessionStatus, TrackKind


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CampaignCreate(BaseModel):
    name: str
    glossary_text: str = ""


class GlossaryUpdate(BaseModel):
    glossary_text: str = ""


class PlayerIn(BaseModel):
    id: int | None = None  # present = update existing roster entry
    display_name: str
    character_name: str = ""
    discord_user_id: str | None = None
    vtt_username: str | None = None
    is_gm: bool = False
    ignore: bool = False


class PlayerOut(ORMModel):
    id: int
    campaign_id: int
    display_name: str
    character_name: str
    discord_user_id: str | None
    vtt_username: str | None
    is_gm: bool
    ignore: bool


class CampaignOut(ORMModel):
    id: int
    name: str
    glossary_text: str
    story_so_far: str = ""
    created_at: datetime
    players: list[PlayerOut] = []


class SessionCreate(BaseModel):
    campaign_id: int
    title: str
    notes_text: str = ""
    started_at: datetime | None = None


class JobOut(ORMModel):
    id: int
    stage: JobStage
    status: JobStatus
    attempts: int
    log: str
    updated_at: datetime


class TrackOut(ORMModel):
    id: int
    session_id: int
    kind: TrackKind
    player_id: int | None
    file_path: str
    duration_ms: int | None


class SessionOut(ORMModel):
    id: int
    campaign_id: int
    title: str
    status: SessionStatus
    started_at: datetime | None
    notes_text: str
    created_at: datetime
    tracks: list[TrackOut] = []
    jobs: list[JobOut] = []


class EventIn(BaseModel):
    ts_ms: int = Field(ge=0)
    source: str = "manual"
    type: str
    actor_ref: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class EventOut(ORMModel):
    id: int
    session_id: int
    ts_ms: int
    source: str
    type: str
    actor_ref: str | None
    payload: dict[str, Any]


class UtterancePatch(BaseModel):
    player_id: int | None


class SpeakerMap(BaseModel):
    """Bulk-assign every utterance with a given speaker_label to one player."""

    speaker_label: str
    player_id: int | None


class UtteranceOut(ORMModel):
    id: int
    session_id: int
    t0_ms: int
    t1_ms: int
    player_id: int | None
    speaker_label: str
    text: str
    confidence: float
    alternates: list[Any] | None
    source_track_id: int | None


class ShareOut(BaseModel):
    share_token: str | None
    share_path: str | None  # relative public URL, e.g. /shared/<token>


class RecapOut(ORMModel):
    id: int
    session_id: int
    version: int
    markdown: str
    player_markdown: str | None
    model: str
    token_usage: dict[str, Any] | None
    created_at: datetime
