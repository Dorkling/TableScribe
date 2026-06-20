"""Shared FastAPI dependencies: DB session, settings, bearer-token auth."""

import secrets
from collections.abc import Iterator

from fastapi import Header, HTTPException, Request
from sqlalchemy.orm import Session

from tablescribe.config import Settings
from tablescribe.security import COOKIE_NAME, verify_cookie


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Iterator[Session]:
    db: Session = request.app.state.session_factory()
    try:
        yield db
    finally:
        db.close()


def require_token(request: Request, authorization: str | None = Header(default=None)) -> None:
    """Accept either an `Authorization: Bearer <token>` header (for /api clients)
    or a valid signed UI login cookie (so the browser UI's fetch() calls work)."""
    settings: Settings = request.app.state.settings
    expected = f"Bearer {settings.tablescribe_token}"
    if authorization is not None and secrets.compare_digest(authorization, expected):
        return
    if verify_cookie(settings.tablescribe_token, request.cookies.get(COOKIE_NAME)):
        return
    raise HTTPException(status_code=401, detail="Invalid or missing credentials")
