"""Recap endpoints: (re)generate, fetch latest, download markdown."""

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy import desc, select
from sqlalchemy.orm import Session as DbSession

from tablescribe.api.deps import get_db, require_token
from tablescribe.api.sessions import get_session_or_404
from tablescribe.models import Recap
from tablescribe.schemas import RecapOut

router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


def latest_recap(db: DbSession, session_id: int) -> Recap | None:
    return db.scalars(
        select(Recap).where(Recap.session_id == session_id).order_by(desc(Recap.version)).limit(1)
    ).first()


@router.post("/sessions/{session_id}/recap", response_model=RecapOut)
def regenerate_recap(session_id: int, db: DbSession = Depends(get_db)) -> Recap:
    get_session_or_404(db, session_id)
    from tablescribe.models import JobStage
    from tablescribe.pipeline.runner import enqueue_pipeline

    enqueue_pipeline(db, session_id, JobStage.recap)
    db.commit()
    # The worker produces the new Recap row asynchronously; return the latest
    # known recap (may be the previous version until the worker runs).
    recap = latest_recap(db, session_id)
    if recap is None:
        raise HTTPException(
            status_code=202, detail="Recap generation enqueued; no recap exists yet"
        )
    return recap


@router.get("/sessions/{session_id}/recap.md", response_class=PlainTextResponse)
def download_recap(session_id: int, db: DbSession = Depends(get_db)) -> str:
    get_session_or_404(db, session_id)
    recap = latest_recap(db, session_id)
    if recap is None:
        raise HTTPException(status_code=404, detail="No recap generated yet")
    return recap.markdown


@router.get("/sessions/{session_id}/handout.md", response_class=PlainTextResponse)
def download_handout(session_id: int, db: DbSession = Depends(get_db)) -> str:
    get_session_or_404(db, session_id)
    recap = latest_recap(db, session_id)
    if recap is None or not recap.player_markdown:
        raise HTTPException(status_code=404, detail="No player handout generated yet")
    return recap.player_markdown
