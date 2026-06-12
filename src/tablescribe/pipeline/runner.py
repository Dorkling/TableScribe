"""Worker loop and per-session job state machine.

The pipeline is a linear state machine per session:
preprocess -> transcribe -> attribute -> fuse -> recap.
Each stage is idempotent and resumable. A failed stage stores the traceback in
Job.log and sets the session status to failed; it can be retried from the
failed stage.
"""

import logging
import time
import traceback
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession
from sqlalchemy.orm import sessionmaker

from tablescribe.config import Settings, get_settings
from tablescribe.models import Job, JobStage, JobStatus, Session, SessionStatus

logger = logging.getLogger(__name__)

STAGE_ORDER: list[JobStage] = [
    JobStage.preprocess,
    JobStage.transcribe,
    JobStage.attribute,
    JobStage.fuse,
    JobStage.recap,
]

StageFn = Callable[[DbSession, int, Settings], None]


def get_stage_fn(stage: JobStage) -> StageFn:
    # Imported lazily so the API process never pays for heavy pipeline imports
    # (faster-whisper et al.) just to enqueue jobs.
    from tablescribe.pipeline import fusion, preprocess, recap, transcribe
    from tablescribe.pipeline.attribution import assign

    return {
        JobStage.preprocess: preprocess.run,
        JobStage.transcribe: transcribe.run,
        JobStage.attribute: assign.run,
        JobStage.fuse: fusion.run,
        JobStage.recap: recap.run,
    }[stage]


def enqueue_pipeline(
    db: DbSession, session_id: int, start_stage: JobStage = JobStage.preprocess
) -> Job:
    """Queue the pipeline for a session starting at start_stage."""
    job = Job(session_id=session_id, stage=start_stage, status=JobStatus.queued)
    db.add(job)
    return job


def next_stage(stage: JobStage) -> JobStage | None:
    idx = STAGE_ORDER.index(stage)
    return STAGE_ORDER[idx + 1] if idx + 1 < len(STAGE_ORDER) else None


def run_once(session_factory: sessionmaker[DbSession], settings: Settings) -> bool:
    """Claim and run a single queued job. Returns True if a job was processed."""
    with session_factory() as db:
        job = db.scalars(select(Job).where(Job.status == JobStatus.queued).order_by(Job.id)).first()
        if job is None:
            return False
        job.status = JobStatus.running
        job.attempts += 1
        db.commit()

        session = db.get(Session, job.session_id)
        try:
            get_stage_fn(job.stage)(db, job.session_id, settings)
        except Exception:
            db.rollback()
            job = db.get(Job, job.id)
            job.status = JobStatus.failed
            job.log = traceback.format_exc()
            session = db.get(Session, job.session_id)
            session.status = SessionStatus.failed
            db.commit()
            logger.exception("Stage %s failed for session %s", job.stage, job.session_id)
            return True

        job.status = JobStatus.done
        following = next_stage(job.stage)
        if following is not None:
            enqueue_pipeline(db, job.session_id, following)
        else:
            session.status = SessionStatus.ready
        db.commit()
        logger.info("Stage %s done for session %s", job.stage, job.session_id)
        return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    settings.tablescribe_data_dir.mkdir(parents=True, exist_ok=True)

    from tablescribe.db import make_engine, make_session_factory, run_migrations

    run_migrations(settings.tablescribe_db_url)
    session_factory = make_session_factory(make_engine(settings.tablescribe_db_url))
    logger.info("Worker started, polling job table")
    while True:
        processed = run_once(session_factory, settings)
        if not processed:
            time.sleep(1.0)


if __name__ == "__main__":
    main()
