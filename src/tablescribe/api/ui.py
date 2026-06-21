"""Server-rendered UI pages (Jinja2). Login sets a signed cookie; all other
pages require it and redirect to /login when missing. Page JS talks to /api via
plain fetch(), authenticated by the same cookie."""

import json
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, select
from sqlalchemy.orm import Session as DbSession

from tablescribe.api.deps import get_db
from tablescribe.models import Campaign, Recap, Session
from tablescribe.security import COOKIE_NAME, make_cookie, verify_cookie

TEMPLATES_DIR = Path(__file__).parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(include_in_schema=False)


def _authed(request: Request) -> bool:
    token = request.app.state.settings.tablescribe_token
    return verify_cookie(token, request.cookies.get(COOKIE_NAME))


def _redirect_login() -> RedirectResponse:
    return RedirectResponse("/login", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "login.html", {"error": None})


@router.post("/login")
def login_submit(request: Request, token: str = Form()):
    settings = request.app.state.settings
    if token != settings.tablescribe_token:
        return templates.TemplateResponse(
            request, "login.html", {"error": "Incorrect token."}, status_code=401
        )
    response = RedirectResponse("/", status_code=303)
    response.set_cookie(
        COOKIE_NAME, make_cookie(settings.tablescribe_token), httponly=True, samesite="lax"
    )
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME)
    return response


@router.get("/", response_class=HTMLResponse)
def campaigns_page(request: Request, db: DbSession = Depends(get_db)):
    if not _authed(request):
        return _redirect_login()
    campaigns = db.scalars(select(Campaign).order_by(desc(Campaign.created_at))).all()
    return templates.TemplateResponse(request, "campaigns.html", {"campaigns": campaigns})


@router.get("/campaigns/{campaign_id}", response_class=HTMLResponse)
def campaign_detail_page(request: Request, campaign_id: int, db: DbSession = Depends(get_db)):
    if not _authed(request):
        return _redirect_login()
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        return RedirectResponse("/", status_code=303)
    sessions = db.scalars(
        select(Session).where(Session.campaign_id == campaign_id).order_by(desc(Session.created_at))
    ).all()
    return templates.TemplateResponse(
        request,
        "campaign.html",
        {
            "campaign": campaign,
            "players": campaign.players,
            "sessions": sessions,
            "story_md_json": json.dumps(campaign.story_so_far or None),
        },
    )


@router.get("/campaigns/{campaign_id}/new-session", response_class=HTMLResponse)
def new_session_page(request: Request, campaign_id: int, db: DbSession = Depends(get_db)):
    if not _authed(request):
        return _redirect_login()
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        return RedirectResponse("/", status_code=303)
    players_json = json.dumps(
        [
            {"id": p.id, "display_name": p.display_name, "character_name": p.character_name}
            for p in campaign.players
        ]
    )
    return templates.TemplateResponse(
        request,
        "new_session.html",
        {"campaign": campaign, "players": campaign.players, "players_json": players_json},
    )


@router.get("/sessions/{session_id}", response_class=HTMLResponse)
def session_status_page(request: Request, session_id: int, db: DbSession = Depends(get_db)):
    if not _authed(request):
        return _redirect_login()
    session = db.get(Session, session_id)
    if session is None:
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse(
        request, "session.html", {"session": session, "jobs": session.jobs}
    )


@router.get("/sessions/{session_id}/transcript", response_class=HTMLResponse)
def transcript_page(request: Request, session_id: int, db: DbSession = Depends(get_db)):
    if not _authed(request):
        return _redirect_login()
    session = db.get(Session, session_id)
    if session is None:
        return RedirectResponse("/", status_code=303)
    players_json = json.dumps(
        [
            {
                "id": p.id,
                "display_name": p.display_name,
                "character_name": p.character_name,
                "is_gm": p.is_gm,
            }
            for p in session.campaign.players
        ]
    )
    return templates.TemplateResponse(
        request,
        "transcript.html",
        {"session": session, "players_json": players_json},
    )


@router.get("/sessions/{session_id}/recap", response_class=HTMLResponse)
def recap_page(request: Request, session_id: int, db: DbSession = Depends(get_db)):
    if not _authed(request):
        return _redirect_login()
    session = db.get(Session, session_id)
    if session is None:
        return RedirectResponse("/", status_code=303)
    recap = db.scalars(
        select(Recap).where(Recap.session_id == session_id).order_by(desc(Recap.version)).limit(1)
    ).first()
    recap_md_json = json.dumps(recap.markdown if recap else None)
    handout_md_json = json.dumps(recap.player_markdown if recap else None)
    return templates.TemplateResponse(
        request,
        "recap.html",
        {
            "session": session,
            "recap": recap,
            "recap_md_json": recap_md_json,
            "handout_md_json": handout_md_json,
        },
    )
