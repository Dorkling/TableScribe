"""CLI entry point: devices, record, simulate.

`simulate` replays a fixture directory through the exact same uploader code path
as `record`, and is the integration test for the whole v1 helper surface.
"""

import argparse
import json
import sys
from pathlib import Path

from tablescribe_helper.capture import CHUNK_MS, AudioCapture, SimAudio
from tablescribe_helper.rpc import SimRPC
from tablescribe_helper.uploader import Uploader

RECORDING_NOTICE = (
    "This session is being recorded for an automated recap. Please let everyone at the table know."
)


def _load_markers(fixture_dir: Path) -> list[dict]:
    path = fixture_dir / "markers.json"
    if not path.exists():
        return []
    markers = json.loads(path.read_text(encoding="utf-8"))
    return [
        {
            "ts_ms": int(m["ts_ms"]),
            "source": "manual",
            "type": "marker",
            "payload": {"label": m["label"]},
        }
        for m in markers
    ]


def run_simulate(
    uploader: Uploader,
    fixture_dir: Path,
    campaign_id: int,
    *,
    title: str = "Simulated session",
    operator_player_id: int | None = None,
    chunk_ms: int = CHUNK_MS,
) -> int:
    """Replay a fixture dir (mixed.wav [+ operator.wav] + speaking_events.jsonl
    [+ markers.json]) through the uploader. Returns the created session id."""
    fixture_dir = Path(fixture_dir)
    session_id = uploader.create_session(campaign_id, title)

    mixed = fixture_dir / "mixed.wav"
    for chunk in SimAudio(mixed, chunk_ms).chunks():
        uploader.upload_chunk(
            session_id, "mixed", chunk.seq, chunk.t0_ms, chunk.wav_bytes, kind="mixed"
        )

    operator = fixture_dir / "operator.wav"
    if operator.exists() and operator_player_id is not None:
        for chunk in SimAudio(operator, chunk_ms).chunks():
            uploader.upload_chunk(
                session_id,
                "operator_mic",
                chunk.seq,
                chunk.t0_ms,
                chunk.wav_bytes,
                kind="operator_mic",
                player_id=operator_player_id,
            )

    rpc = SimRPC(fixture_dir / "speaking_events.jsonl")
    rpc.connect()
    events = [e.as_speaking_event() for e in rpc.events()]
    rpc.close()
    events.extend(_load_markers(fixture_dir))
    uploader.post_events(session_id, events)

    uploader.finalize(session_id)
    return session_id


def run_record_local(
    uploader: Uploader,
    capture: AudioCapture,
    campaign_id: int,
    *,
    title: str = "Live session",
) -> int:
    """Discord-free single-source recording: capture one device into one mixed
    track and finalize. With no speaking events, the server diarizes speakers
    and the operator maps them to the roster afterwards. Returns the session id."""
    session_id = uploader.create_session(campaign_id, title)
    for chunk in capture.chunks():
        uploader.upload_chunk(
            session_id, "mixed", chunk.seq, chunk.t0_ms, chunk.wav_bytes, kind="mixed"
        )
    uploader.finalize(session_id)
    return session_id


def cmd_devices(_args: argparse.Namespace) -> int:
    from tablescribe_helper.capture import list_devices

    try:
        for i, device in enumerate(list_devices()):
            print(f"[{i}] {device.get('name')}")
    except NotImplementedError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


def cmd_record(args: argparse.Namespace) -> int:  # pragma: no cover - Windows/interactive
    print(RECORDING_NOTICE)
    print(f"Ready-to-paste notice: {RECORDING_NOTICE!r}")
    from tablescribe_helper.rpc import DiscordRPC

    rpc = DiscordRPC(args.client_id or "")
    rpc.connect()  # raises NotImplementedError until the handshake is verified
    return 0


def cmd_record_local(args: argparse.Namespace) -> int:  # pragma: no cover - Windows/audio only
    from tablescribe_helper.capture import WindowsLoopback

    print(RECORDING_NOTICE)
    print(f"Ready-to-paste notice: {RECORDING_NOTICE!r}")
    print("Recording system audio. Press Ctrl-C to stop and finalize.")
    capture = WindowsLoopback(device_index=args.device)
    uploader = Uploader(args.server, args.token)
    try:
        import signal

        signal.signal(signal.SIGINT, lambda *_: capture.stop())
        session_id = run_record_local(uploader, capture, args.campaign, title=args.title)
        print(f"Session ready: {uploader.session_url(session_id)}")
    finally:
        uploader.close()
    return 0


def cmd_simulate(args: argparse.Namespace) -> int:
    uploader = Uploader(args.server, args.token)
    try:
        session_id = run_simulate(
            uploader,
            Path(args.fixture),
            args.campaign,
            operator_player_id=args.operator_player_id,
        )
        print(f"Session ready: {uploader.session_url(session_id)}")
    finally:
        uploader.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tablescribe-helper")
    sub = parser.add_subparsers(dest="command", required=True)

    p_devices = sub.add_parser("devices", help="list audio devices")
    p_devices.set_defaults(func=cmd_devices)

    p_record = sub.add_parser("record", help="record a live session (Windows)")
    p_record.add_argument("--server", required=True)
    p_record.add_argument("--token", required=True)
    p_record.add_argument("--campaign", type=int, required=True)
    p_record.add_argument("--operator-mic", dest="operator_mic", default=None)
    p_record.add_argument("--client-id", dest="client_id", default=None)
    p_record.set_defaults(func=cmd_record)

    p_local = sub.add_parser(
        "record-local",
        help="Discord-free: record one device to a mixed track and diarize",
    )
    p_local.add_argument("--server", required=True)
    p_local.add_argument("--token", required=True)
    p_local.add_argument("--campaign", type=int, required=True)
    p_local.add_argument("--title", default="Live session")
    p_local.add_argument("--device", type=int, default=None, help="loopback device index")
    p_local.set_defaults(func=cmd_record_local)

    p_sim = sub.add_parser("simulate", help="replay a fixture dir through the uploader")
    p_sim.add_argument("--server", required=True)
    p_sim.add_argument("--token", required=True)
    p_sim.add_argument("--campaign", type=int, required=True)
    p_sim.add_argument("--fixture", required=True)
    p_sim.add_argument("--operator-player-id", dest="operator_player_id", type=int, default=None)
    p_sim.set_defaults(func=cmd_simulate)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
