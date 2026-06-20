"""Application settings, loaded from environment variables (see .env.example)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tablescribe_token: str = "change-me"
    tablescribe_data_dir: Path = Path("./data")
    tablescribe_db_url: str = "sqlite:///./data/tablescribe.db"
    anthropic_api_key: str = ""
    recap_model: str = "claude-sonnet-4-6"
    recap_max_input_tokens: int = 150000
    whisper_model: str = "small"
    whisper_compute_type: str = "int8"
    pad_start_ms: int = 200
    snap_ms: int = 750
    helper_discord_client_id: str = ""

    # Speaker-embedding diarization (solo mixed-track mode, no Discord intervals).
    # The WeSpeaker model is downloaded on first use to the data dir.
    speaker_model_url: str = (
        "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
        "speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
    )
    speaker_similarity_threshold: float = 0.45
    speaker_max_speakers: int = 8


@lru_cache
def get_settings() -> Settings:
    return Settings()
