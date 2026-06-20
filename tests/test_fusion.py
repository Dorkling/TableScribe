"""M4 fusion tests: timeline rendering, marker positions, speaker rendering."""

from types import SimpleNamespace

from tablescribe.pipeline.fusion import build_fused_text, format_ts, speaker_display


def player(id, display_name, character_name="", is_gm=False):  # noqa: A002
    return SimpleNamespace(
        id=id, display_name=display_name, character_name=character_name, is_gm=is_gm
    )


def utterance(t0_ms, text, player_id=None, speaker_label=""):
    return SimpleNamespace(t0_ms=t0_ms, text=text, player_id=player_id, speaker_label=speaker_label)


def marker(ts_ms, label):
    return SimpleNamespace(ts_ms=ts_ms, type="marker", payload={"label": label})


def speaking(ts_ms):
    return SimpleNamespace(ts_ms=ts_ms, type="speaking", payload={"user_id": "1", "state": "start"})


def test_format_ts() -> None:
    assert format_ts(0) == "00:00:00"
    assert format_ts(872000) == "00:14:32"
    assert format_ts(3_661_000) == "01:01:01"


def test_speaker_rendering() -> None:
    players = {1: player(1, "Lena", "Mira"), 2: player(2, "James", is_gm=True)}
    assert speaker_display(utterance(0, "x", player_id=1), players) == "Mira (Lena)"
    assert speaker_display(utterance(0, "x", player_id=2), players) == "GM (James)"
    assert speaker_display(utterance(0, "x", speaker_label="unknown:9"), players) == "unknown:9"


def test_fused_timeline_interleaves_markers_at_correct_positions() -> None:
    players = {1: player(1, "Lena", "Mira"), 2: player(2, "James", is_gm=True)}
    utterances = [
        utterance(872_000, "We are NOT opening the sarcophagus.", player_id=1),
        utterance(901_000, "Roll initiative.", player_id=2),
    ]
    events = [
        marker(880_000, "combat starts"),
        speaking(872_500),  # speaking events must be excluded from the fused timeline
    ]
    text = build_fused_text(utterances, events, players)
    lines = text.strip().split("\n")

    assert lines == [
        "[00:14:32] Mira (Lena): We are NOT opening the sarcophagus.",
        "[00:14:40] >>> MARKER: combat starts",
        "[00:15:01] GM (James): Roll initiative.",
    ]
    assert "speaking" not in text.lower()


def test_two_markers_present_and_ordered() -> None:
    players = {1: player(1, "Lena", "Mira")}
    utterances = [utterance(10_000, "hello", player_id=1)]
    events = [marker(60_000, "combat starts"), marker(120_000, "treasure room discovered")]
    text = build_fused_text(utterances, events, players)
    assert ">>> MARKER: combat starts" in text
    assert ">>> MARKER: treasure room discovered" in text
    assert text.index("combat starts") < text.index("treasure room discovered")
