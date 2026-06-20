import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tablescribe.app import create_app
from tablescribe.config import Settings

TOKEN = "test-token"

# Tests default to the fastest whisper model; thresholds in the golden tests
# are calibrated against imperfect transcription either way (SPEC section 11).
TEST_WHISPER_MODEL = os.environ.get("TABLESCRIBE_TEST_WHISPER_MODEL", "tiny")


@pytest.fixture()
def settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    return Settings(
        _env_file=None,
        tablescribe_token=TOKEN,
        tablescribe_data_dir=data_dir,
        tablescribe_db_url=f"sqlite:///{(data_dir / 'test.db').as_posix()}",
        whisper_model=TEST_WHISPER_MODEL,
    )


class _EchoAnthropic:
    """Mock Anthropic client whose response text echoes the prompt it received.
    Used as the suite-wide safety net so no test ever calls the network."""

    def __init__(self) -> None:
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, *, model, max_tokens, messages):  # noqa: ANN001
        prompt = messages[0]["content"]
        return SimpleNamespace(
            content=[SimpleNamespace(text=prompt)],
            usage=SimpleNamespace(input_tokens=len(prompt) // 4, output_tokens=10),
        )


@pytest.fixture(autouse=True)
def mock_anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never construct a real Anthropic client in tests (SPEC section 7.5)."""
    monkeypatch.setattr("tablescribe.pipeline.recap.get_client", lambda settings: _EchoAnthropic())


@pytest.fixture()
def stub_transcription(monkeypatch: pytest.MonkeyPatch) -> None:
    """No-op the heavy pipeline stages for tests that only exercise the state machine."""
    monkeypatch.setattr("tablescribe.pipeline.transcribe.run", lambda db, sid, st: None)
    monkeypatch.setattr("tablescribe.pipeline.attribution.assign.run", lambda db, sid, st: None)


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
