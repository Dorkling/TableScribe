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

## DM-feature additions (post-v1, owner-approved out-of-spec)

- **Speaker-embedding diarization (`embeddings.py`).** Promoted from the spec's
  v2 stub to a real diarizer (ported from the Live Transcriber's
  `SpeakerRegistry`). New deps: `sherpa-onnx`, `numpy` (numpy was already a
  faster-whisper transitive dep; now explicit for embedding math). The WeSpeaker
  model downloads to `data/models/speaker_embedding.onnx` on first use; the URL
  and thresholds are config (`SPEAKER_*`). CI never downloads it: clustering is
  unit-tested with a fake embedder, and the embedder is injected via
  `assign.make_embedder`. **VERIFY-AT-RUNTIME:** confirm the chosen WeSpeaker
  model URL/accuracy on the owner's real recordings and tune
  `SPEAKER_SIMILARITY_THRESHOLD` / `SPEAKER_MAX_SPEAKERS`.
- **Solo diarization mode.** A lone `mixed` track with no speaking events now
  finalizes; attribution diarizes voices into `Speaker N` labels, which the
  operator maps to the roster via `POST /api/sessions/{id}/map-speaker` (and the
  transcript UI's "Map diarized speakers" panel).
- **Discord-free helper recording (`tablescribe-helper record-local`).** Captures
  one device (WASAPI loopback by default) into a single `mixed` track and
  finalizes into diarization mode — no Discord, no per-speaker tracks. The
  capture (`WindowsLoopback`) is Windows-only and **VERIFY-AT-RUNTIME**: smoke
  -test on the owner's machine. CI tests the path with `SimAudio` + an injected
  fake embedder. The shared `run_record_local` is the same uploader code path.
- **Player share links & extras.** `POST /api/sessions/{id}/share` creates a
  public `/shared/{token}` page exposing only the spoiler-free player handout.
  Recaps now include a DM "Loose Ends & Next-Session Prep" section plus a
  derived player handout; campaigns have an LLM "story so far" and heuristic
  glossary suggestions.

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
