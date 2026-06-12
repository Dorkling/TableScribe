"""Recap stage: prompt build, Anthropic call, chunking fallback.

M1 stub: real implementation lands in M4.
"""

from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    pass
