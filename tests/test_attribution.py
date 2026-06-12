"""Unit tests for the interval builder and the mixed-mode assignment algorithm."""

from dataclasses import dataclass
from types import SimpleNamespace

from tablescribe.pipeline.attribution.assign import (
    OVERLAP,
    UNKNOWN,
    AssignedWord,
    assign_mixed_words,
    assign_word,
    coverage_fraction,
    group_assigned,
    group_words,
    mixed_track_utterances,
    smooth_segment,
)
from tablescribe.pipeline.attribution.intervals import SpeakingInterval, build_intervals


@dataclass
class FakePlayer:
    id: int
    display_name: str
    discord_user_id: str | None = None
    ignore: bool = False


def event(ts_ms: int, user_id: str, state: str) -> SimpleNamespace:
    return SimpleNamespace(ts_ms=ts_ms, payload={"user_id": user_id, "state": state})


def word(t0_ms: int, t1_ms: int, text: str = "word") -> dict:
    return {"t0_ms": t0_ms, "t1_ms": t1_ms, "text": text, "prob": 1.0}


LENA = FakePlayer(1, "Lena", "111")
TOM = FakePlayer(2, "Tom", "222")
BOT = FakePlayer(3, "MusicBot", "999", ignore=True)
PLAYERS = [LENA, TOM, BOT]
PLAYERS_BY_ID = {p.id: p for p in PLAYERS}


class TestBuildIntervals:
    def test_matching_padding_and_synthetic_labels(self) -> None:
        events = [
            event(1000, "111", "start"),
            event(2000, "111", "stop"),
            event(3000, "555", "start"),
            event(3500, "555", "stop"),
        ]
        intervals = build_intervals(events, PLAYERS, pad_start_ms=200)
        assert intervals == [
            SpeakingInterval("player:1", 1, 800, 2000),
            SpeakingInterval("unknown:555", None, 2800, 3500),
        ]

    def test_ignored_players_are_dropped(self) -> None:
        events = [event(0, "999", "start"), event(1000, "999", "stop")]
        assert build_intervals(events, PLAYERS, pad_start_ms=200) == []

    def test_pad_clamps_to_zero_and_dangling_start_closes_at_last_event(self) -> None:
        events = [
            event(100, "111", "start"),
            event(500, "111", "stop"),
            event(700, "222", "start"),
            event(900, "111", "start"),
            event(2000, "222", "stop"),
        ]
        intervals = build_intervals(events, PLAYERS, pad_start_ms=200)
        assert SpeakingInterval("player:1", 1, 0, 500) in intervals
        assert SpeakingInterval("player:2", 2, 500, 2000) in intervals
        assert SpeakingInterval("player:1", 1, 700, 2000) in intervals  # dangling start

    def test_duplicate_start_is_a_continuation(self) -> None:
        events = [
            event(0, "111", "start"),
            event(400, "111", "start"),
            event(1000, "111", "stop"),
        ]
        intervals = build_intervals(events, PLAYERS, pad_start_ms=0)
        assert intervals == [SpeakingInterval("player:1", 1, 0, 1000)]


INTERVALS = [
    SpeakingInterval("player:1", 1, 1000, 2000),
    SpeakingInterval("player:2", 2, 1800, 3000),
]


class TestAssignWord:
    def test_single_candidate(self) -> None:
        assert assign_word(word(1400, 1600), INTERVALS, snap_ms=750).label == "player:1"

    def test_multiple_candidates_mark_overlap_with_candidate_set(self) -> None:
        assigned = assign_word(word(1850, 1950), INTERVALS, snap_ms=750)
        assert assigned.label == OVERLAP
        assert assigned.candidates == frozenset({"player:1", "player:2"})

    def test_zero_candidates_snap_to_nearest_edge_within_snap_ms(self) -> None:
        assert assign_word(word(3300, 3700), INTERVALS, snap_ms=750).label == "player:2"

    def test_zero_candidates_beyond_snap_ms_is_unknown(self) -> None:
        assert assign_word(word(3900, 4100), INTERVALS, snap_ms=750).label == UNKNOWN


class TestSmoothing:
    def test_isolated_flip_adopts_neighbour_label(self) -> None:
        assigned = [
            AssignedWord(word(0, 200), "player:1"),
            AssignedWord(word(300, 500), "player:2"),
            AssignedWord(word(600, 800), "player:1"),
        ]
        smooth_segment(assigned)
        assert [a.label for a in assigned] == ["player:1", "player:1", "player:1"]

    def test_never_smooths_across_gap_over_1500ms(self) -> None:
        assigned = [
            AssignedWord(word(0, 200), "player:1"),
            AssignedWord(word(2000, 2200), "player:2"),
            AssignedWord(word(2300, 2500), "player:1"),
        ]
        smooth_segment(assigned)
        assert assigned[1].label == "player:2"

    def test_no_flip_when_neighbours_disagree(self) -> None:
        assigned = [
            AssignedWord(word(0, 200), "player:1"),
            AssignedWord(word(300, 500), UNKNOWN),
            AssignedWord(word(600, 800), "player:2"),
        ]
        smooth_segment(assigned)
        assert assigned[1].label == UNKNOWN

    def test_smoothing_is_per_segment(self) -> None:
        segments = [
            {"words": [word(0, 200, "a"), word(300, 500, "b")]},
            {"words": [word(600, 800, "c")]},
        ]
        intervals = [SpeakingInterval("player:1", 1, 0, 900)]
        assigned = assign_mixed_words(segments, intervals, snap_ms=750)
        assert [a.label for a in assigned] == ["player:1"] * 3


class TestGrouping:
    def test_split_on_silence_gap_over_1200ms(self) -> None:
        words = [word(0, 500, "a"), word(1801, 2000, "b")]
        assert len(group_words(words)) == 2

    def test_split_on_sentence_final_punctuation_with_gap_over_600ms(self) -> None:
        words = [word(0, 500, "done."), word(1200, 1400, "next")]
        assert len(group_words(words)) == 2

    def test_no_split_below_thresholds(self) -> None:
        words = [word(0, 500, "done."), word(1000, 1200, "next"), word(1300, 1500, "more")]
        assert len(group_words(words)) == 1

    def test_group_assigned_splits_on_label_change(self) -> None:
        assigned = [
            AssignedWord(word(0, 200, "a"), "player:1"),
            AssignedWord(word(300, 500, "b"), "player:2"),
        ]
        assert len(group_assigned(assigned)) == 2


class TestOverlapResolution:
    def test_coverage_fraction(self) -> None:
        intervals = [SpeakingInterval("player:1", 1, 0, 900)]
        assert coverage_fraction("player:1", 500, 1000, intervals) == 0.8
        assert coverage_fraction("player:2", 500, 1000, intervals) == 0.0

    def test_overlap_run_resolves_to_greatest_coverage_with_alternates(self) -> None:
        intervals = [
            SpeakingInterval("player:1", 1, 0, 850),
            SpeakingInterval("player:2", 2, 500, 2000),
        ]
        segments = {"words": [word(500, 700, "hey"), word(750, 900, "you")]}
        track = SimpleNamespace(id=42)
        utterances = mixed_track_utterances(
            session_id=1,
            track=track,
            segments=[segments],
            intervals=intervals,
            players_by_id=PLAYERS_BY_ID,
            snap_ms=750,
        )
        assert len(utterances) == 1
        utterance = utterances[0]
        assert utterance.player_id == 2  # Tom covers the whole 500-900 run, Lena only to 850
        assert utterance.speaker_label == "Tom"
        assert utterance.confidence == 1.0
        assert utterance.alternates == [{"player_id": 1, "label": "Lena", "coverage": 0.875}]
        assert utterance.source_track_id == 42

    def test_clean_single_candidate_utterance_has_confidence_1(self) -> None:
        intervals = [SpeakingInterval("player:1", 1, 0, 1000)]
        utterances = mixed_track_utterances(
            session_id=1,
            track=SimpleNamespace(id=7),
            segments=[{"words": [word(100, 400, "hello"), word(450, 800, "world")]}],
            intervals=intervals,
            players_by_id=PLAYERS_BY_ID,
            snap_ms=750,
        )
        assert len(utterances) == 1
        assert utterances[0].player_id == 1
        assert utterances[0].confidence == 1.0
        assert utterances[0].alternates is None
        assert utterances[0].text == "hello world"

    def test_unknown_run_has_zero_confidence(self) -> None:
        utterances = mixed_track_utterances(
            session_id=1,
            track=SimpleNamespace(id=7),
            segments=[{"words": [word(5000, 5400, "ghost")]}],
            intervals=[SpeakingInterval("player:1", 1, 0, 1000)],
            players_by_id=PLAYERS_BY_ID,
            snap_ms=750,
        )
        assert utterances[0].player_id is None
        assert utterances[0].speaker_label == UNKNOWN
        assert utterances[0].confidence == 0.0
