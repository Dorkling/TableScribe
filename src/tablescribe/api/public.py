"""Public, unauthenticated read-only routes for sharing the player handout.

Access is gated solely by the per-session random share_token in the URL; there
is no campaign token here, so only the spoiler-free player handout is exposed
(never the DM recap, transcript, or audio)."""

import json
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, select
from sqlalchemy.orm import Session as DbSession

from tablescribe.api.deps import get_db
from tablescribe.models import Recap, Session

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(include_in_schema=False)


def _session_by_token(db: DbSession, token: str) -> Session | None:
    if not token:
        return None
    return db.scalars(select(Session).where(Session.share_token == token)).first()


def _latest_handout(db: DbSession, session_id: int) -> str | None:
    recap = db.scalars(
        select(Recap).where(Recap.session_id == session_id).order_by(desc(Recap.version)).limit(1)
    ).first()
    return recap.player_markdown if recap else None


@router.get("/shared/{token}", response_class=HTMLResponse)
def shared_page(token: str, request: Request):
    db = next(get_db(request))
    try:
        session = _session_by_token(db, token)
        if session is None:
            return HTMLResponse("Not found", status_code=404)
        handout = _latest_handout(db, session.id)
        return templates.TemplateResponse(
            request,
            "shared.html",
            {
                "title": session.title,
                "handout": handout,
                "handout_json": json.dumps(handout),
                "token": token,
            },
        )
    finally:
        db.close()


@router.get("/shared/{token}/handout.md", response_class=PlainTextResponse)
def shared_handout_md(token: str, request: Request):
    db = next(get_db(request))
    try:
        session = _session_by_token(db, token)
        if session is None:
            return Response("Not found", status_code=404)
        handout = _latest_handout(db, session.id)
        if not handout:
            return Response("No handout yet", status_code=404)
        return PlainTextResponse(handout)
    finally:
        db.close()
