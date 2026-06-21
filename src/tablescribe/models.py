"""SQLAlchemy models. All *_ms columns are integer milliseconds from session start."""

import enum
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Enum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class SessionStatus(enum.StrEnum):
    draft = "draft"
    uploading = "uploading"
    processing = "processing"
    ready = "ready"
    failed = "failed"


class TrackKind(enum.StrEnum):
    speaker = "speaker"
    mixed = "mixed"
    operator_mic = "operator_mic"


class JobStage(enum.StrEnum):
    preprocess = "preprocess"
    transcribe = "transcribe"
    attribute = "attribute"
    fuse = "fuse"
    recap = "recap"


class JobStatus(enum.StrEnum):
    queued = "queued"
    running = "running"
    done = "done"
    failed = "failed"


def _enum(e: type[enum.StrEnum]) -> Enum:
    return Enum(e, values_callable=lambda x: [m.value for m in x], native_enum=False, length=32)


class Campaign(Base):
    __tablename__ = "campaign"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    glossary_text: Mapped[str] = mapped_column(Text, default="")
    # LLM-maintained running "story so far" chaining the session recaps.
    story_so_far: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    players: Mapped[list["Player"]] = relationship(back_populates="campaign")
    sessions: Mapped[list["Session"]] = relationship(back_populates="campaign")


class Player(Base):
    __tablename__ = "player"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaign.id"))
    display_name: Mapped[str] = mapped_column(String(255))
    character_name: Mapped[str] = mapped_column(String(255), default="")
    discord_user_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    vtt_username: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_gm: Mapped[bool] = mapped_column(Boolean, default=False)
    # ignore=true is for music bots / non-player voice users
    ignore: Mapped[bool] = mapped_column(Boolean, default=False)

    campaign: Mapped[Campaign] = relationship(back_populates="players")


class Session(Base):
    __tablename__ = "session"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaign.id"))
    title: Mapped[str] = mapped_column(String(255))
    status: Mapped[SessionStatus] = mapped_column(_enum(SessionStatus), default=SessionStatus.draft)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes_text: Mapped[str] = mapped_column(Text, default="")
    # Random URL-safe secret for the public read-only player share page; null = not shared.
    # Uniqueness is guaranteed by the token generator (no DB constraint; SQLite can't
    # add one in place).
    share_token: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    campaign: Mapped[Campaign] = relationship(back_populates="sessions")
    tracks: Mapped[list["Track"]] = relationship(back_populates="session")
    events: Mapped[list["Event"]] = relationship(back_populates="session")
    jobs: Mapped[list["Job"]] = relationship(back_populates="session")


class Track(Base):
    __tablename__ = "track"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("session.id"))
    kind: Mapped[TrackKind] = mapped_column(_enum(TrackKind))
    # player_id is required when kind=speaker or operator_mic
    player_id: Mapped[int | None] = mapped_column(ForeignKey("player.id"), nullable=True)
    file_path: Mapped[str] = mapped_column(String(1024))
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    session: Mapped[Session] = relationship(back_populates="tracks")
    player: Mapped[Player | None] = relationship()


class Event(Base):
    __tablename__ = "event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("session.id"))
    ts_ms: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(64))
    # v0/v1 types: speaking (payload {user_id, state: "start"|"stop"}), marker (payload {label});
    # schema must accept arbitrary future types: chat, roll, scene, turn
    type: Mapped[str] = mapped_column(String(64))
    actor_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    session: Mapped[Session] = relationship(back_populates="events")


class Utterance(Base):
    __tablename__ = "utterance"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("session.id"))
    t0_ms: Mapped[int] = mapped_column(Integer)
    t1_ms: Mapped[int] = mapped_column(Integer)
    player_id: Mapped[int | None] = mapped_column(ForeignKey("player.id"), nullable=True)
    # resolved display fallback when player unknown
    speaker_label: Mapped[str] = mapped_column(String(255), default="")
    text: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    alternates: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    source_track_id: Mapped[int | None] = mapped_column(ForeignKey("track.id"), nullable=True)

    player: Mapped[Player | None] = relationship()


class Job(Base):
    __tablename__ = "job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("session.id"))
    stage: Mapped[JobStage] = mapped_column(_enum(JobStage))
    status: Mapped[JobStatus] = mapped_column(_enum(JobStatus), default=JobStatus.queued)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    log: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    session: Mapped[Session] = relationship(back_populates="jobs")


class Recap(Base):
    __tablename__ = "recap"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("session.id"))
    version: Mapped[int] = mapped_column(Integer, default=1)
    markdown: Mapped[str] = mapped_column(Text)
    # Spoiler-free player-facing handout derived from the full recap.
    player_markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str] = mapped_column(String(255))
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
