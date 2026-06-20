"""Attribution stage: word -> player assignment.

Per-speaker tracks mode: every word from a speaker/operator_mic track belongs
to that track's player; words are grouped into utterances on silence gaps
> 1200 ms or sentence-final punctuation followed by a gap > 600 ms.

Mixed plus intervals mode implements the spec's algorithm exactly:
1. per-player intervals from speaking events (starts padded PAD_START_MS),
2. word midpoint -> candidate intervals,
3. one candidate assigns, several mark `overlap`, none snaps within SNAP_MS
   else `unknown`,
4. sliding majority vote (window 3) within each whisper segment, never across
   a gap > 1500 ms,
5. consecutive same-label words group into utterances; overlap runs resolve
   to the candidate with greatest interval coverage, others go to alternates,
   confidence is the covered-duration fraction,
6. operator_mic tracks are handled exactly as per-speaker mode,
7. everything merges into one timeline sorted by t0_ms.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings
from tablescribe.models import Event, Player, Track, TrackKind, Utterance
from tablescribe.pipeline.attribution.embeddings import (
    SpeakerClusterer,
    SpeakerEmbedder,
    default_embedder,
    load_wav_mono16k,
    slice_window,
)
from tablescribe.pipeline.attribution.intervals import (
    SpeakingInterval,
    build_intervals,
    player_label,
)
from tablescribe.pipeline.preprocess import normalized_path
from tablescribe.pipeline.transcribe import transcript_path

GAP_MS = 1200
PUNCT_GAP_MS = 600
SMOOTH_MAX_GAP_MS = 1500
SENTENCE_FINAL = (".", "!", "?")

UNKNOWN = "unknown"
OVERLAP = "__overlap__"

Word = dict[str, Any]


def group_words(words: list[Word]) -> list[list[Word]]:
    """Split a word stream into utterance groups using the spec's gap rules."""
    groups: list[list[Word]] = []
    current: list[Word] = []
    for word in words:
        if current:
            gap = word["t0_ms"] - current[-1]["t1_ms"]
            punct_break = current[-1]["text"].endswith(SENTENCE_FINAL) and gap > PUNCT_GAP_MS
            if gap > GAP_MS or punct_break:
                groups.append(current)
                current = []
        current.append(word)
    if current:
        groups.append(current)
    return groups


def load_track_segments(settings: Settings, session_id: int, track_id: int) -> list[dict]:
    path = transcript_path(settings.tablescribe_data_dir, session_id, track_id)
    return json.loads(path.read_text(encoding="utf-8"))["segments"]


def utterances_for_speaker_track(
    settings: Settings, session_id: int, track: Track, player: Player
) -> list[Utterance]:
    segments = load_track_segments(settings, session_id, track.id)
    words = [word for segment in segments for word in segment["words"]]
    return [
        Utterance(
            session_id=session_id,
            t0_ms=group[0]["t0_ms"],
            t1_ms=group[-1]["t1_ms"],
            player_id=player.id,
            speaker_label=player.display_name,
            text=" ".join(word["text"] for word in group),
            confidence=1.0,
            source_track_id=track.id,
        )
        for group in group_words(words)
    ]


# ---------------------------------------------------------------- mixed mode


@dataclass
class AssignedWord:
    word: Word
    label: str  # "player:<id>", "unknown:<uid>", UNKNOWN or OVERLAP
    candidates: frozenset[str] = field(default_factory=frozenset)  # set when label == OVERLAP


def midpoint(word: Word) -> float:
    return (word["t0_ms"] + word["t1_ms"]) / 2


def assign_word(word: Word, intervals: list[SpeakingInterval], snap_ms: int) -> AssignedWord:
    t = midpoint(word)
    candidates = {iv.label for iv in intervals if iv.contains(t)}
    if len(candidates) == 1:
        return AssignedWord(word, next(iter(candidates)))
    if len(candidates) > 1:
        return AssignedWord(word, OVERLAP, frozenset(candidates))
    # Zero candidates: snap to the nearest interval edge within snap_ms.
    nearest: SpeakingInterval | None = None
    nearest_distance = float("inf")
    for interval in intervals:
        distance = interval.distance(t)
        if distance < nearest_distance:
            nearest, nearest_distance = interval, distance
    if nearest is not None and nearest_distance <= snap_ms:
        return AssignedWord(word, nearest.label)
    return AssignedWord(word, UNKNOWN)


def smooth_segment(assigned: list[AssignedWord]) -> None:
    """Sliding majority vote (window 3): an isolated single-word flip adopts its
    neighbours' shared label. Never smooths across a gap > 1500 ms."""
    for i in range(1, len(assigned) - 1):
        prev, cur, nxt = assigned[i - 1], assigned[i], assigned[i + 1]
        if prev.label != nxt.label or prev.label in (OVERLAP, UNKNOWN):
            continue
        if cur.label == prev.label:
            continue
        gap_before = cur.word["t0_ms"] - prev.word["t1_ms"]
        gap_after = nxt.word["t0_ms"] - cur.word["t1_ms"]
        if gap_before > SMOOTH_MAX_GAP_MS or gap_after > SMOOTH_MAX_GAP_MS:
            continue
        cur.label = prev.label
        cur.candidates = frozenset()


def assign_mixed_words(
    segments: list[dict], intervals: list[SpeakingInterval], snap_ms: int
) -> list[AssignedWord]:
    out: list[AssignedWord] = []
    for segment in segments:
        assigned = [assign_word(word, intervals, snap_ms) for word in segment["words"]]
        smooth_segment(assigned)
        out.extend(assigned)
    return out


def coverage_fraction(
    label: str, t0_ms: int, t1_ms: int, intervals: list[SpeakingInterval]
) -> float:
    """Fraction of [t0_ms, t1_ms] covered by the labelled speaker's intervals."""
    if t1_ms <= t0_ms:
        return 0.0
    covered = 0
    for interval in intervals:
        if interval.label != label:
            continue
        lo = max(t0_ms, interval.t0_ms)
        hi = min(t1_ms, interval.t1_ms)
        if hi > lo:
            covered += hi - lo
    return covered / (t1_ms - t0_ms)


def group_assigned(assigned: list[AssignedWord]) -> list[list[AssignedWord]]:
    """Group consecutive same-label words using the same gap rules as
    per-speaker mode. Consecutive OVERLAP words form one run."""
    runs: list[list[AssignedWord]] = []
    current: list[AssignedWord] = []
    for item in assigned:
        if current:
            last = current[-1]
            gap = item.word["t0_ms"] - last.word["t1_ms"]
            punct_break = last.word["text"].endswith(SENTENCE_FINAL) and gap > PUNCT_GAP_MS
            if item.label != last.label or gap > GAP_MS or punct_break:
                runs.append(current)
                current = []
        current.append(item)
    if current:
        runs.append(current)
    return runs


def resolve_label(label: str, players_by_id: dict[int, Player]) -> tuple[int | None, str]:
    """A label becomes (player_id, display label)."""
    if label.startswith("player:"):
        player = players_by_id[int(label.removeprefix("player:"))]
        return player.id, player.display_name
    return None, label


def mixed_track_utterances(
    session_id: int,
    track: Track,
    segments: list[dict],
    intervals: list[SpeakingInterval],
    players_by_id: dict[int, Player],
    snap_ms: int,
) -> list[Utterance]:
    assigned = assign_mixed_words(segments, intervals, snap_ms)
    utterances: list[Utterance] = []
    for run in group_assigned(assigned):
        t0_ms = run[0].word["t0_ms"]
        t1_ms = run[-1].word["t1_ms"]
        text = " ".join(item.word["text"] for item in run)
        label = run[0].label
        alternates: list[dict] | None = None
        if label == OVERLAP:
            candidates = sorted(set().union(*(item.candidates for item in run)))
            scored = sorted(
                ((coverage_fraction(c, t0_ms, t1_ms, intervals), c) for c in candidates),
                reverse=True,
            )
            confidence, label = scored[0]
            alternates = [
                {
                    "player_id": resolve_label(c, players_by_id)[0],
                    "label": resolve_label(c, players_by_id)[1],
                    "coverage": cov,
                }
                for cov, c in scored[1:]
            ]
        elif label == UNKNOWN:
            confidence = 0.0
        else:
            confidence = 1.0
        player_id, display = resolve_label(label, players_by_id)
        utterances.append(
            Utterance(
                session_id=session_id,
                t0_ms=t0_ms,
                t1_ms=t1_ms,
                player_id=player_id,
                speaker_label=display,
                text=text,
                confidence=round(confidence, 4),
                alternates=alternates,
                source_track_id=track.id,
            )
        )
    return utterances


# ------------------------------------------------- solo diarization mode


def make_embedder(settings: Settings) -> SpeakerEmbedder:
    """Indirection so tests can inject a fake embedder (no sherpa / no network)."""
    return default_embedder(settings)


def diarize_track_utterances(
    session_id: int,
    track: Track,
    segments: list[dict],
    audio,
    rate: int,
    clusterer: SpeakerClusterer,
    embedder: SpeakerEmbedder,
) -> list[Utterance]:
    """Group the mixed track's words into utterances and label each with a
    clustered 'Speaker N' from its voice embedding. No roster mapping here; the
    operator maps Speaker N -> player in the UI afterwards."""
    words = [word for segment in segments for word in segment["words"]]
    utterances: list[Utterance] = []
    for group in group_words(words):
        t0_ms = group[0]["t0_ms"]
        t1_ms = group[-1]["t1_ms"]
        window = slice_window(audio, rate, t0_ms, t1_ms)
        label, similarity = clusterer.assign(embedder.embed(window))
        utterances.append(
            Utterance(
                session_id=session_id,
                t0_ms=t0_ms,
                t1_ms=t1_ms,
                player_id=None,
                speaker_label=label or UNKNOWN,
                text=" ".join(word["text"] for word in group),
                confidence=round(min(max(similarity, 0.0), 1.0), 4) if label else 0.0,
                source_track_id=track.id,
            )
        )
    return utterances


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    # Idempotent: clean overwrite of any previous attribution pass.
    db.execute(delete(Utterance).where(Utterance.session_id == session_id))

    tracks = db.scalars(select(Track).where(Track.session_id == session_id)).all()
    campaign_id = tracks[0].session.campaign_id if tracks else None
    players = (
        db.scalars(select(Player).where(Player.campaign_id == campaign_id)).all()
        if campaign_id is not None
        else []
    )
    players_by_id = {p.id: p for p in players}

    utterances: list[Utterance] = []
    for track in tracks:
        if track.kind in (TrackKind.speaker, TrackKind.operator_mic):
            player = players_by_id[track.player_id]
            utterances.extend(utterances_for_speaker_track(settings, session_id, track, player))
        elif track.kind == TrackKind.mixed:
            speaking_events = db.scalars(
                select(Event)
                .where(Event.session_id == session_id, Event.type == "speaking")
                .order_by(Event.ts_ms)
            ).all()
            segments = load_track_segments(settings, session_id, track.id)
            if speaking_events:
                # Mixed plus intervals mode (Discord SPEAKING_START/STOP).
                intervals = build_intervals(
                    list(speaking_events), list(players), settings.pad_start_ms
                )
                utterances.extend(
                    mixed_track_utterances(
                        session_id, track, segments, intervals, players_by_id, settings.snap_ms
                    )
                )
            else:
                # Solo diarization mode: one mixed track, no intervals. Cluster
                # voice embeddings into Speaker N; the operator maps them to the
                # roster afterwards.
                audio, rate = load_wav_mono16k(
                    normalized_path(settings.tablescribe_data_dir, track)
                )
                clusterer = SpeakerClusterer(
                    threshold=settings.speaker_similarity_threshold,
                    max_speakers=settings.speaker_max_speakers,
                )
                utterances.extend(
                    diarize_track_utterances(
                        session_id, track, segments, audio, rate, clusterer, make_embedder(settings)
                    )
                )
    db.add_all(utterances)


__all__ = [
    "GAP_MS",
    "PUNCT_GAP_MS",
    "AssignedWord",
    "assign_word",
    "assign_mixed_words",
    "build_intervals",
    "coverage_fraction",
    "group_assigned",
    "group_words",
    "mixed_track_utterances",
    "player_label",
    "run",
    "smooth_segment",
]
