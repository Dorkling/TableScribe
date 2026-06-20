"""Session lifecycle endpoints: create, events, finalize, status, transcript."""

import secrets

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from tablescribe.api.deps import get_db, require_token
from tablescribe.models import (
    Campaign,
    Event,
    Job,
    JobStatus,
    Player,
    Session,
    SessionStatus,
    Track,
    TrackKind,
    Utterance,
)
from tablescribe.pipeline.runner import enqueue_pipeline
from tablescribe.schemas import (
    EventIn,
    EventOut,
    SessionCreate,
    SessionOut,
    ShareOut,
    SpeakerMap,
    UtteranceOut,
    UtterancePatch,
)

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


def get_session_or_404(db: DbSession, session_id: int) -> Session:
    session = db.get(Session, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.post("/sessions", response_model=SessionOut)
def create_session(body: SessionCreate, db: DbSession = Depends(get_db)) -> Session:
    if db.get(Campaign, body.campaign_id) is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    session = Session(
        campaign_id=body.campaign_id,
        title=body.title,
        notes_text=body.notes_text,
        started_at=body.started_at,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


@router.get("/sessions/{session_id}", response_model=SessionOut)
def get_session(session_id: int, db: DbSession = Depends(get_db)) -> Session:
    return get_session_or_404(db, session_id)


@router.post("/sessions/{session_id}/events", response_model=list[EventOut])
def add_events(
    session_id: int, body: list[EventIn], db: DbSession = Depends(get_db)
) -> list[Event]:
    get_session_or_404(db, session_id)
    events = [
        Event(
            session_id=session_id,
            ts_ms=e.ts_ms,
            source=e.source,
            type=e.type,
            actor_ref=e.actor_ref,
            payload=e.payload,
        )
        for e in body
    ]
    db.add_all(events)
    db.commit()
    return events


def validate_finalize(db: DbSession, session: Session) -> str | None:
    """Return a human-readable reason the session cannot be finalized, or None if OK."""
    tracks = db.scalars(select(Track).where(Track.session_id == session.id)).all()
    speakerish = [t for t in tracks if t.kind in (TrackKind.speaker, TrackKind.operator_mic)]
    mixed = [t for t in tracks if t.kind == TrackKind.mixed]
    if speakerish:
        return None
    if not mixed:
        return (
            "Session has no audio: upload one or more speaker/operator_mic tracks, "
            "or one mixed track (speaking events optional; without them speakers are "
            "diarized automatically)."
        )
    if len(mixed) > 1:
        return f"Session has {len(mixed)} mixed tracks; exactly one is required."
    # A lone mixed track is valid: with speaking events it uses interval
    # attribution, without them it falls back to embedding diarization.
    return None


@router.post("/sessions/{session_id}/finalize", response_model=SessionOut)
def finalize_session(session_id: int, db: DbSession = Depends(get_db)) -> Session:
    session = get_session_or_404(db, session_id)
    if session.status == SessionStatus.processing:
        raise HTTPException(status_code=409, detail="Session is already processing")
    reason = validate_finalize(db, session)
    if reason is not None:
        raise HTTPException(status_code=422, detail=reason)
    session.status = SessionStatus.processing
    enqueue_pipeline(db, session.id)
    db.commit()
    db.refresh(session)
    return session


@router.post("/sessions/{session_id}/retry", response_model=SessionOut)
def retry_session(session_id: int, db: DbSession = Depends(get_db)) -> Session:
    session = get_session_or_404(db, session_id)
    if session.status != SessionStatus.failed:
        raise HTTPException(status_code=409, detail="Only failed sessions can be retried")
    failed = db.scalars(
        select(Job)
        .where(Job.session_id == session_id, Job.status == JobStatus.failed)
        .order_by(Job.id.desc())
    ).first()
    if failed is None:
        raise HTTPException(status_code=409, detail="No failed stage to retry from")
    session.status = SessionStatus.processing
    enqueue_pipeline(db, session_id, failed.stage)
    db.commit()
    db.refresh(session)
    return session


@router.post("/sessions/{session_id}/share", response_model=ShareOut)
def share_session(session_id: int, db: DbSession = Depends(get_db)) -> ShareOut:
    """Create (or return) a read-only public share link for the player handout."""
    session = get_session_or_404(db, session_id)
    if not session.share_token:
        session.share_token = secrets.token_urlsafe(24)
        db.commit()
    return ShareOut(share_token=session.share_token, share_path=f"/shared/{session.share_token}")


@router.post("/sessions/{session_id}/unshare", response_model=ShareOut)
def unshare_session(session_id: int, db: DbSession = Depends(get_db)) -> ShareOut:
    session = get_session_or_404(db, session_id)
    session.share_token = None
    db.commit()
    return ShareOut(share_token=None, share_path=None)


@router.get("/sessions/{session_id}/transcript", response_model=list[UtteranceOut])
def get_transcript(session_id: int, db: DbSession = Depends(get_db)) -> list[Utterance]:
    get_session_or_404(db, session_id)
    return list(
        db.scalars(
            select(Utterance).where(Utterance.session_id == session_id).order_by(Utterance.t0_ms)
        )
    )


@router.post("/sessions/{session_id}/map-speaker", response_model=int)
def map_speaker(session_id: int, body: SpeakerMap, db: DbSession = Depends(get_db)) -> int:
    """Assign every utterance carrying speaker_label to a player (or clear it).
    Returns the number of utterances updated. Used to map diarized 'Speaker N'
    labels onto the roster in one action."""
    get_session_or_404(db, session_id)
    display = ""
    new_player_id: int | None = None
    if body.player_id is not None:
        player = db.get(Player, body.player_id)
        if player is None:
            raise HTTPException(status_code=404, detail="Player not found")
        new_player_id, display = player.id, player.display_name
    rows = db.scalars(
        select(Utterance).where(
            Utterance.session_id == session_id, Utterance.speaker_label == body.speaker_label
        )
    ).all()
    for utterance in rows:
        utterance.player_id = new_player_id
        if new_player_id is not None:
            utterance.speaker_label = display
    db.commit()
    return len(rows)


@router.patch("/utterances/{utterance_id}", response_model=UtteranceOut)
def reassign_utterance(
    utterance_id: int, body: UtterancePatch, db: DbSession = Depends(get_db)
) -> Utterance:
    utterance = db.get(Utterance, utterance_id)
    if utterance is None:
        raise HTTPException(status_code=404, detail="Utterance not found")
    if body.player_id is not None:
        player = db.get(Player, body.player_id)
        if player is None:
            raise HTTPException(status_code=404, detail="Player not found")
        utterance.player_id = player.id
        utterance.speaker_label = player.display_name
    else:
        utterance.player_id = None
    db.commit()
    db.refresh(utterance)
    return utterance
