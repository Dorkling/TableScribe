# HELPER_NOTES

Agent-maintained list of VERIFY-AT-RUNTIME items and open questions for the human owner.

## Open questions / VERIFY-AT-RUNTIME

1. **Discord local RPC handshake (SPEC section 10, VERIFY-AT-RUNTIME).** The
   authorize/authenticate handshake and token exchange used by
   StreamKit-compatible tools must be confirmed against current open-source
   implementations before `DiscordRPC` can be completed. Until verified,
   `DiscordRPC` raises `NotImplementedError` for the handshake and `SimRPC`
   carries all tests. `HELPER_DISCORD_CLIENT_ID` stays unset until then.

2. **Windows audio capture smoke test.** `WindowsLoopback` (pyaudiowpatch
   WASAPI loopback) and the sounddevice operator-mic capture are written but
   excluded from CI; the owner must smoke-test them manually on Windows
   (SPEC section 15, item 3). They live behind the `windows` optional extra in
   `helper/pyproject.toml` (`pip install -e helper[windows]`).

## M5 implementation decisions (simplest-option notes)

- **Chunk endpoint shape.** `POST /api/sessions/{id}/chunks` takes the spec's
  `track_key, seq, t0_ms, audio` plus optional `kind` (default `mixed`) and
  `player_id`. The first chunk for a `track_key` creates the Track row; chunks
  are stored as `sessions/{id}/chunks/{track_key}/part_<seq>.wav`. The preprocess
  stage assembles them (in seq order, tolerating/logging gaps) into the track's
  source WAV before conversion. WAV chunks only for now; opus/webm assembly via
  ffmpeg concat is a later optimization (SPEC section 10 calls opus optional).
- **simulate fixture layout.** A directory with `mixed.wav`, optional
  `operator.wav`, `speaking_events.jsonl`, and optional `markers.json`.
- **simulate integration test.** Runs inside `make check` by driving the real
  ASGI app in-process through Starlette's `TestClient` (a synchronous
  `httpx.Client`) — no network, no docker required. The identical `run_simulate`
  code path also serves a real docker-compose run: point
  `tablescribe-helper simulate --server <url> --token <t> --campaign <id>
  --fixture <dir>` at a running compose server.
