from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tablescribe.app import create_app
from tablescribe.config import Settings

TOKEN = "test-token"


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    return Settings(
        _env_file=None,
        tablescribe_token=TOKEN,
        tablescribe_data_dir=data_dir,
        tablescribe_db_url=f"sqlite:///{(data_dir / 'test.db').as_posix()}",
    )


@pytest.fixture()
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture()
def client(app: FastAPI) -> TestClient:
    test_client = TestClient(app)
    test_client.headers["Authorization"] = f"Bearer {TOKEN}"
    return test_client


@pytest.fixture()
def anon_client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def run_worker(app: FastAPI, settings: Settings) -> Callable[[], None]:
    """Synchronously drain the job queue, as the worker process would."""

    def _run() -> None:
        from tablescribe.pipeline.runner import run_once

        while run_once(app.state.session_factory, settings):
            pass

    return _run
