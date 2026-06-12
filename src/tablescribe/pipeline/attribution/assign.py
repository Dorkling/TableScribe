"""Attribution stage: word -> player assignment.

M1 stub: real implementation lands in M3.
"""

from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    pass
