"""FastAPI application factory."""

from fastapi import FastAPI

from tablescribe.config import Settings, get_settings
from tablescribe.db import make_engine, make_session_factory, run_migrations


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.tablescribe_data_dir.mkdir(parents=True, exist_ok=True)
    run_migrations(settings.tablescribe_db_url)

    application = FastAPI(title="TableScribe")
    application.state.settings = settings
    application.state.session_factory = make_session_factory(
        make_engine(settings.tablescribe_db_url)
    )

    from tablescribe.api import campaigns, sessions, uploads

    application.include_router(campaigns.router)
    application.include_router(sessions.router)
    application.include_router(uploads.router)

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return application
