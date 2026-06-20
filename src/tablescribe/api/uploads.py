"""Track upload endpoints. Files are stored under the data dir, paths kept relative to it."""

import re
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from tablescribe.api.deps import get_db, get_settings_dep, require_token
from tablescribe.api.sessions import get_session_or_404
from tablescribe.config import Settings
from tablescribe.models import Player, SessionStatus, Track, TrackKind
from tablescribe.schemas import TrackOut

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


def safe_filename(name: str) -> str:
    name = Path(name).name
    return re.sub(r"[^A-Za-z0-9._-]", "_", name) or "upload.bin"


def session_dir(settings: Settings, session_id: int) -> Path:
    return settings.tablescribe_data_dir / "sessions" / str(session_id)


@router.post("/sessions/{session_id}/tracks", response_model=TrackOut)
def upload_track(
    session_id: int,
    file: UploadFile,
    kind: TrackKind = Form(),
    player_id: int | None = Form(default=None),
    db: DbSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Track:
    session = get_session_or_404(db, session_id)
    if session.status not in (SessionStatus.draft, SessionStatus.uploading):
        raise HTTPException(
            status_code=409, detail=f"Cannot upload tracks to a {session.status} session"
        )
    if kind in (TrackKind.speaker, TrackKind.operator_mic):
        if player_id is None:
            raise HTTPException(
                status_code=422, detail=f"player_id is required for kind={kind.value}"
            )
        player = db.get(Player, player_id)
        if player is None or player.campaign_id != session.campaign_id:
            raise HTTPException(status_code=422, detail="player_id not in session campaign")

    track = Track(session_id=session_id, kind=kind, player_id=player_id, file_path="")
    db.add(track)
    db.flush()

    tracks_dir = session_dir(settings, session_id) / "tracks"
    tracks_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{track.id}_{safe_filename(file.filename or 'upload.bin')}"
    dest = tracks_dir / filename
    with dest.open("wb") as out:
        while chunk := file.file.read(1024 * 1024):
            out.write(chunk)
    track.file_path = str(dest.relative_to(settings.tablescribe_data_dir))

    if session.status == SessionStatus.draft:
        session.status = SessionStatus.uploading
    db.commit()
    db.refresh(track)
    return track


def chunk_dir(settings: Settings, session_id: int, track_key: str) -> Path:
    return session_dir(settings, session_id) / "chunks" / safe_filename(track_key)


@router.post("/sessions/{session_id}/chunks", response_model=TrackOut)
def upload_chunk(
    session_id: int,
    audio: UploadFile,
    track_key: str = Form(),
    seq: int = Form(),
    t0_ms: int = Form(),
    kind: TrackKind = Form(default=TrackKind.mixed),
    player_id: int | None = Form(default=None),
    db: DbSession = Depends(get_db),
    settings: Settings = Depends(get_settings_dep),
) -> Track:
    """Append one chunk for a logical track_key. The first chunk creates the
    Track row; preprocess assembles all chunks into the source WAV at finalize."""
    session = get_session_or_404(db, session_id)
    if session.status not in (SessionStatus.draft, SessionStatus.uploading):
        raise HTTPException(
            status_code=409, detail=f"Cannot upload chunks to a {session.status} session"
        )

    target_dir = chunk_dir(settings, session_id, track_key)
    assembled_rel = str((target_dir / "assembled.wav").relative_to(settings.tablescribe_data_dir))

    track = db.scalars(
        select(Track).where(Track.session_id == session_id, Track.file_path == assembled_rel)
    ).first()
    if track is None:
        if kind in (TrackKind.speaker, TrackKind.operator_mic):
            if player_id is None:
                raise HTTPException(
                    status_code=422, detail=f"player_id is required for kind={kind.value}"
                )
            player = db.get(Player, player_id)
            if player is None or player.campaign_id != session.campaign_id:
                raise HTTPException(status_code=422, detail="player_id not in session campaign")
        track = Track(
            session_id=session_id, kind=kind, player_id=player_id, file_path=assembled_rel
        )
        db.add(track)

    target_dir.mkdir(parents=True, exist_ok=True)
    part = target_dir / f"part_{seq:09d}.wav"
    with part.open("wb") as out:
        while data := audio.file.read(1024 * 1024):
            out.write(data)

    if session.status == SessionStatus.draft:
        session.status = SessionStatus.uploading
    db.commit()
    db.refresh(track)
    return track
