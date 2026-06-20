"""FastAPI application factory."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from tablescribe.config import Settings, get_settings
from tablescribe.db import make_engine, make_session_factory, run_migrations

STATIC_DIR = Path(__file__).parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.tablescribe_data_dir.mkdir(parents=True, exist_ok=True)
    run_migrations(settings.tablescribe_db_url)

    application = FastAPI(title="TableScribe")
    application.state.settings = settings
    application.state.session_factory = make_session_factory(
        make_engine(settings.tablescribe_db_url)
    )

    from tablescribe.api import campaigns, public, recaps, sessions, ui, uploads

    application.include_router(campaigns.router)
    application.include_router(sessions.router)
    application.include_router(uploads.router)
    application.include_router(recaps.router)
    application.include_router(public.router)
    application.include_router(ui.router)
    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return application
