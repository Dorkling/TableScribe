# TableScribe, RPG Session Recap Tool. Build Specification (v0 to v1)

This document is the complete specification for an autonomous coding agent. Follow it milestone by milestone. Where the spec makes a decision, do not substitute your own preference. Where real-world details cannot be verified from inside this environment (marked VERIFY-AT-RUNTIME), isolate the code behind an interface, ship a simulation implementation, and record open questions in `HELPER_NOTES.md` instead of guessing silently.

## 1. Project overview

TableScribe turns recordings of tabletop RPG sessions (D&D and similar) into polished session recaps. It ingests audio plus optional metadata about who was speaking and what happened in-game, transcribes it, attributes speech to players and their characters, fuses speech with game events, and generates a structured recap with an LLM.

Core design principle, hub and adapters. The pipeline consumes one neutral session format (roster + audio tracks + timestamped event log) and never depends on any specific capture source. Discord, Foundry VTT, file uploads and future sources are all thin adapters that emit this format.

Two speech attribution modes must both work:

- **Per-speaker tracks mode.** One audio file per person (e.g. Craig bot exports). Attribution is trivial, each track belongs to a known player.
- **Mixed plus intervals mode.** One mixed audio file of all remote participants, plus a log of speaking intervals per user (e.g. from Discord local RPC SPEAKING_START/STOP events), plus optionally a separate clean track for the operator's own microphone. Attribution aligns transcript word timestamps with speaking intervals.

## 2. Non-goals (do not build these)

- Payments, user accounts, multi-tenancy. Single shared-secret auth only.
- Chrome extension for VTT scraping (the event schema must support it, the extension itself is v2).
- Phone capture clients.
- Real-time or live transcription. Everything is batch, post-session.
- ML diarization (pyannote) and speaker-embedding tiebreakers. Leave a clearly named hook (`attribution/embeddings.py` stub with docstring) but do not implement.
- macOS or Linux audio capture in the desktop helper. Windows only, and even that is smoke-tested manually by the owner, not in CI.
- Any Discord bot, any reading of Discord auth tokens, any gateway connection as a user account. The only permitted Discord surface is the local RPC websocket.

## 3. Tech stack (locked decisions)

- Python 3.12. Package management with `uv`, project defined in `pyproject.toml`, all deps pinned.
- API server, FastAPI + uvicorn. Server-rendered UI with Jinja2 templates plus minimal vanilla JS. No SPA framework.
- DB, SQLite via SQLAlchemy 2.0 (declarative models) + Pydantic v2 for API schemas. DB file lives in the data dir.
- Job processing, a separate worker process that polls a `job` table. No Redis, no Celery.
- Audio, ffmpeg (system package) for conversion and mixing. All transcription input normalized to 16 kHz mono WAV.
- Transcription, `faster-whisper` with `vad_filter=True` and `word_timestamps=True`. Model name from env, default `small`, `compute_type=int8`. CPU only.
- Recap LLM, Anthropic API via the official `anthropic` Python SDK. Model from env, default `claude-sonnet-4-6`.
- Tests, pytest. Lint/format, ruff. `make check` runs ruff + pytest and must pass before every commit.
- Deployment, Docker. `docker compose up` brings up `api` and `worker` sharing a `./data` volume. Base image `python:3.12-slim` with ffmpeg and espeak-ng installed (espeak-ng is needed to generate test fixtures).
- Target host is Ubuntu 24.04 on a CPU-only Xeon box. Nothing may require a GPU.

## 4. Repository layout

```
tablescribe/
  pyproject.toml
  Makefile                  # check, test, fixtures, dev, fmt
  docker-compose.yml
  Dockerfile
  .env.example
  SPEC.md                   # this file
  HELPER_NOTES.md           # agent-maintained open questions / runtime-verify items
  src/tablescribe/
    config.py               # pydantic-settings, all env vars
    db.py                   # engine, session, migrations (Alembic)
    models.py               # SQLAlchemy models
    schemas.py              # Pydantic API schemas
    api/                    # FastAPI routers
      campaigns.py
      sessions.py
      uploads.py
      recaps.py
      ui.py                 # Jinja page routes
    pipeline/
      runner.py             # worker loop, job state machine
      preprocess.py         # ffmpeg normalization, chunk assembly
      transcribe.py         # faster-whisper wrapper
      attribution/
        intervals.py        # speaking-event log -> per-player intervals
        assign.py           # word -> player assignment algorithm
        embeddings.py       # v2 stub, not implemented
      fusion.py             # utterances + events -> fused timeline
      recap.py              # prompt build, Anthropic call, chunking fallback
    templates/              # Jinja2
    static/
  helper/                   # desktop helper, separate small package
    pyproject.toml
    src/tablescribe_helper/
      main.py               # CLI entry: devices, record, simulate
      rpc.py                # RPCSource interface, DiscordRPC impl, SimRPC impl
      capture.py            # AudioCapture interface, WindowsLoopback impl, SimAudio impl
      uploader.py           # chunked upload client
  tests/
    fixtures/               # generated, gitignored except generator script
    make_fixtures.py
    test_*.py
```

## 5. Data model

SQLAlchemy models. All timestamps relative to session start are integer milliseconds (`*_ms`). Wall-clock columns are UTC datetimes.

```
Campaign(id, name, glossary_text, created_at)
Player(id, campaign_id FK, display_name, character_name,
       discord_user_id nullable str, vtt_username nullable str,
       is_gm bool default false, ignore bool default false)
       # ignore=true is for music bots / non-player voice users
Session(id, campaign_id FK, title, status enum[draft, uploading, processing, ready, failed],
        started_at nullable datetime, notes_text, created_at)
Track(id, session_id FK, kind enum[speaker, mixed, operator_mic],
      player_id nullable FK,    # required when kind=speaker or operator_mic
      file_path, duration_ms nullable, created_at)
Event(id, session_id FK, ts_ms, source str, type str,
      actor_ref nullable str, payload JSON)
      # types in v0/v1: speaking (payload {user_id, state: "start"|"stop"}),
      #                 marker  (payload {label})
      # schema must accept arbitrary future types: chat, roll, scene, turn
Utterance(id, session_id FK, t0_ms, t1_ms, player_id nullable FK,
          speaker_label str,    # resolved display fallback when player unknown
          text, confidence float, alternates JSON nullable, source_track_id FK)
Job(id, session_id FK, stage enum[preprocess, transcribe, attribute, fuse, recap],
    status enum[queued, running, done, failed], attempts int, log text,
    created_at, updated_at)
Recap(id, session_id FK, version int, markdown text, model str,
      token_usage JSON, created_at)
```

Pipeline is a linear state machine per session, preprocess -> transcribe -> attribute -> fuse -> recap. Each stage is idempotent and resumable. A failed stage stores the traceback in `Job.log` and sets session status to `failed` with the ability to retry from the failed stage via the UI.

## 6. API surface (v0)

All `/api/*` routes require `Authorization: Bearer $TABLESCRIBE_TOKEN`. UI routes use a login form that sets a signed cookie after checking the same token.

```
POST /api/campaigns                     create
GET  /api/campaigns/{id}                detail incl. players
POST /api/campaigns/{id}/players        add/update roster entries
POST /api/sessions                      create draft session for a campaign
POST /api/sessions/{id}/tracks          multipart upload: file + kind + optional player_id
POST /api/sessions/{id}/events          JSON array of events (speaking logs, markers)
POST /api/sessions/{id}/chunks          v1, chunked upload from helper:
                                        fields track_key, seq, t0_ms, audio blob (webm/opus or wav)
POST /api/sessions/{id}/finalize        validates inputs, enqueues pipeline
GET  /api/sessions/{id}                 status incl. job states
GET  /api/sessions/{id}/transcript      utterances JSON
PATCH /api/utterances/{id}              manual speaker reassignment {player_id}
POST /api/sessions/{id}/recap           (re)generate recap
GET  /api/sessions/{id}/recap.md        download latest recap markdown
```

Validation at finalize, a session must contain either (a) one or more `speaker`/`operator_mic` tracks, or (b) exactly one `mixed` track plus at least one `speaking` event, otherwise return 422 with a human-readable reason.

## 7. Pipeline stages

### 7.1 Preprocess

- Convert every track to 16 kHz mono WAV with ffmpeg, stored alongside the original.
- v1 chunk assembly, concatenate uploaded chunks per `track_key` ordered by `seq` into a single file before conversion. Tolerate missing trailing chunks, log gaps.
- Compute and store `duration_ms`.

### 7.2 Transcribe

- Run faster-whisper per track with `vad_filter=True`, `word_timestamps=True`, `language="en"`.
- Build `initial_prompt` from the campaign glossary, a comma-separated list of character names, player names and glossary terms, truncated to 200 tokens. This materially improves fantasy-name accuracy.
- Persist raw segments and words as JSON files in the data dir per track (not in the DB) for the attribution stage and for debugging.

### 7.3 Attribution

**Per-speaker tracks mode.** Every word from a `speaker` or `operator_mic` track is assigned to that track's player. Group words into utterances, split on silence gaps > 1200 ms or sentence-final punctuation followed by a gap > 600 ms.

**Mixed plus intervals mode.** Implement exactly this algorithm in `attribution/assign.py`, fully unit-tested:

1. Build per-player speaking intervals from `speaking` events, matching `payload.user_id` to `Player.discord_user_id`. Drop players with `ignore=true`. Unmatched user_ids become synthetic speaker labels `unknown:<user_id>`. Pad each interval start by `PAD_START_MS` (default 200) earlier, leave ends as logged.
2. For each transcribed word from the mixed track, take its midpoint time `t`. Candidates are all players whose padded intervals contain `t`.
3. Exactly one candidate, assign the word to that player. Multiple candidates, mark the word `overlap` carrying the candidate set. Zero candidates, snap to the nearest interval edge within `SNAP_MS` (default 750), else label `unknown`.
4. Smooth, within each whisper segment apply a sliding majority vote (window 3) so isolated single-word flips adopt their neighbours' label. Never smooth across a gap > 1500 ms.
5. Group consecutive same-label words into utterances using the same gap rules as per-speaker mode. For `overlap` runs, assign the candidate with the greatest interval coverage over the run and store the others in `alternates`. Set `confidence` to covered-duration fraction (1.0 for clean single-candidate utterances).
6. Transcribe and convert any `operator_mic` track exactly as per-speaker mode (the operator's voice is absent from the mixed remote audio, so no deduplication is needed).
7. Merge all utterances into one timeline sorted by `t0_ms`.

### 7.4 Fusion

Produce a single fused timeline, utterances interleaved with non-speaking events (`marker` in v0/v1, arbitrary types later) ordered by time. Render to a plain-text intermediate format used by the recap stage and the transcript debug view:

```
[00:14:32] Mira (Lena): We are NOT opening the sarcophagus.
[00:14:40] >>> MARKER: combat starts
[00:15:01] GM (James): Roll initiative.
```

Speaker rendering is `CharacterName (PlayerName)`, or `GM (PlayerName)` when `is_gm`, falling back to the raw speaker label.

### 7.5 Recap generation

- Build the prompt from the template in section 8 with roster, glossary, session notes and the fused timeline.
- Call the Anthropic API. If the rendered timeline exceeds `RECAP_MAX_INPUT_TOKENS` (default 150000, estimate at 4 chars per token), chunk the timeline at marker boundaries or 30-minute boundaries, summarize each chunk with the map prompt, then produce the final recap from the chunk summaries with the reduce prompt.
- Mock the Anthropic client in all tests. Never call the network from pytest.
- Store the result as a new `Recap` row with incremented version. Render in the UI and serve as downloadable markdown.

## 8. Recap prompt template

Store as a versioned string in `pipeline/recap.py`. Placeholders in braces.

```
You are writing the session recap for a tabletop RPG campaign.

CAMPAIGN: {campaign_name}
ROSTER:
{roster_lines}            # "Lena plays Mira Thorn (Rogue). James is the GM." style lines
GLOSSARY (names and terms that appear in this campaign):
{glossary}
SESSION NOTES FROM THE GM (may be empty):
{notes}

Below is the fused timeline of the session, spoken dialogue attributed to
players and characters, interleaved with logged game events and markers.
Transcription is imperfect, infer obvious corrections from the glossary and
context, and silently ignore out-of-game chatter (snacks, scheduling, tech
issues) unless it is genuinely funny, in which case it may appear only in
Memorable Quotes.

TIMELINE:
{timeline}

Write a markdown recap with exactly these sections:

# {session_title}
## TL;DR
3 to 5 bullet sentences covering the whole session.
## What Happened
The narrative recap, written in past tense, in-world voice, referring to
characters by character name. 300 to 700 words depending on session length.
## Key Decisions
The party's significant choices and their stakes.
## Combat and Outcomes
Each fight, who or what was fought, turning points, the outcome, notable
hits or failures. Omit the section if there was no combat.
## NPCs Encountered
Name, one-line description, and what they revealed or wanted. New NPCs first.
## Loot and Rewards
Items, gold, favours, information gained. Omit if none.
## Open Threads
Unresolved hooks, cliffhangers, promises made, places not yet explored.
## Memorable Quotes
Up to 6 short verbatim quotes with speaker attribution in the form
"quote" - Character (Player). Choose genuinely funny or dramatic moments.

Do not invent events that are not supported by the timeline. If attribution
of an important line is uncertain, phrase around it rather than guessing.
```

Map prompt (chunking fallback) asks for a dense factual summary of one chunk preserving names, decisions, combat beats and quotes with timestamps. Reduce prompt is the template above with `{timeline}` replaced by the concatenated chunk summaries.

## 9. Web UI pages (Jinja, minimal styling, one static CSS file)

1. Login (token form).
2. Campaign list + create.
3. Campaign detail, roster table (add/edit players incl. discord_user_id, is_gm, ignore), glossary textarea, sessions list.
4. New session, title, notes, multi-file upload where each file gets a `kind` dropdown and a player dropdown (shown when kind is speaker/operator_mic), plus a textarea to paste a speaking-events JSON file, plus a simple "add marker" widget (label + mm:ss) for manual markers. Finalize button.
5. Session status, per-stage job states, retry button on failure.
6. Transcript view, the fused timeline with a speaker dropdown next to every utterance for manual reassignment (PATCH endpoint), filter by speaker.
7. Recap view, rendered markdown, regenerate button, download .md link.

Plain fetch() calls, no build step. Progressive enhancement is not required, correctness is.

## 10. Desktop helper (v1)

A small CLI package in `helper/` that runs on the session host's Windows PC. CI never exercises real audio or real Discord, both live behind interfaces with simulation implementations, and the simulation path is fully tested on Linux.

Commands:

```
tablescribe-helper devices                      # list audio devices
tablescribe-helper record   --server URL --token T --campaign ID [--operator-mic DEV]
tablescribe-helper simulate --server URL --token T --campaign ID --fixture DIR
```

Behaviour of `record`:

1. Connect to Discord local RPC, a websocket on 127.0.0.1, trying ports 6463 through 6472, query string `?v=1&client_id={CLIENT_ID}&encoding=json`. VERIFY-AT-RUNTIME, the authorize/authenticate handshake and the token exchange used by StreamKit-compatible tools must be confirmed against current open-source implementations when network access is available, do not guess message shapes, put findings and uncertainties in HELPER_NOTES.md. Until verified, DiscordRPC may raise NotImplementedError for the handshake while SimRPC carries all tests.
2. Subscribe to voice channel join/leave and SPEAKING_START / SPEAKING_STOP for the user's current voice channel. On channel join, prompt "Start recording? [y/N]". On yes, create a session via the API and begin.
3. Capture system loopback audio (pyaudiowpatch, WASAPI loopback on the default output device) as the `mixed` track, and optionally the chosen microphone (sounddevice) as the `operator_mic` track.
4. Encode and upload 30-second chunks via `POST /chunks` with monotonic `seq` and `t0_ms` from a shared session clock (helper records its own t0 at start, all speaking events and chunks use offsets from it). WAV chunks are acceptable in v1, opus is an optimization, not a requirement.
5. Stream speaking events to `POST /events` in batches every 10 seconds.
6. On leave or Ctrl-C, flush, finalize the session, print the session URL.

`simulate` replays a fixture directory (wav files plus an events JSONL with relative timestamps) through the exact same uploader code path against a running server. This is the integration test for the entire v1 surface and runs in CI against a server started in a fixture docker compose.

ToS guardrails, hard requirements. The helper must never read Discord's auth token, local storage, or connect to the Discord gateway. Local RPC only. The helper prints a reminder at record start that the host should inform participants they are being recorded, and offers a ready-to-paste notice line.

## 11. Test fixtures and acceptance thresholds

`tests/make_fixtures.py` (invoked by `make fixtures`, outputs gitignored) must:

1. Define a scripted session, 4 voices, around 3 minutes, with a known schedule of utterances (JSON manifest of who says what, when), including at least two deliberate overlap moments and one rapid back-and-forth exchange.
2. Synthesize each voice with espeak-ng using distinct voice variants and speeds, writing one clean WAV per speaker.
3. Mix three of the four into `mixed.wav` with ffmpeg (the fourth is the operator track).
4. Emit `speaking_events.jsonl` derived from the manifest with random jitter of plus or minus 150 ms on starts and stops, to mimic Discord indicator latency.
5. Emit `markers.json` with two markers.

Golden tests (CI-required):

- Per-speaker mode, >= 95 percent of manifest words appear in some utterance assigned to the correct player.
- Mixed mode, >= 90 percent of words in non-overlapping regions attributed to the correct player, overlap regions must carry the true speaker in candidates or alternates >= 80 percent of the time.
- Fusion output contains both markers at the correct positions.
- Recap stage, with the Anthropic client mocked to echo its prompt, assert the prompt contains roster lines, glossary, both markers and a correctly attributed known quote.
- API tests, full happy path for both modes via TestClient, plus finalize validation failures, plus utterance reassignment.

Transcription quality of espeak voices will be imperfect, thresholds above are calibrated for that, judge attribution against words whisper actually emitted (align by timestamp window, not exact string match).

## 12. Milestones

Work strictly in order. After each milestone, run `make check`, ensure green, commit as `M<n>: <summary>`, then continue. If a milestone cannot go green, stop and write the blocker into HELPER_NOTES.md rather than weakening a test.

- **M0** Scaffold. Repo layout, pyproject, Makefile, Dockerfile, compose, config, empty FastAPI app with /health, CI-able `make check` green.
- **M1** Data layer and ingest. Models, Alembic migration, auth, campaign/player/session/track/event endpoints, upload storage, finalize validation, job table and worker loop executing stub stages end to end.
- **M2** Real transcription. Preprocess + transcribe stages, glossary initial_prompt, fixture generator, per-speaker mode golden test green.
- **M3** Attribution. Interval builder and assignment algorithm, mixed-mode golden tests green, operator track merge.
- **M4** Fusion, recap, UI. Fused timeline, recap prompt + mocked-client tests, chunking fallback, all seven UI pages, manual reassignment, recap download.
- **M5** Helper. Helper package, interfaces, Sim implementations, Windows implementations written but excluded from CI, chunked upload endpoints + assembly, `simulate` integration test green in CI.

## 13. Configuration (.env.example must list all of these)

```
TABLESCRIBE_TOKEN=change-me
TABLESCRIBE_DATA_DIR=./data
TABLESCRIBE_DB_URL=sqlite:///./data/tablescribe.db
ANTHROPIC_API_KEY=
RECAP_MODEL=claude-sonnet-4-6
RECAP_MAX_INPUT_TOKENS=150000
WHISPER_MODEL=small
WHISPER_COMPUTE_TYPE=int8
PAD_START_MS=200
SNAP_MS=750
HELPER_DISCORD_CLIENT_ID=          # see HELPER_NOTES.md
```

## 14. Operating instructions for the coding agent

- Make decisions inside the spec's boundaries without asking. Outside them, prefer the simplest option and note it in the commit message.
- Pin every dependency. Do not add dependencies beyond, fastapi, uvicorn, jinja2, sqlalchemy, alembic, pydantic, pydantic-settings, python-multipart, faster-whisper, anthropic, httpx, pytest, ruff, and in helper, websockets, sounddevice, pyaudiowpatch, without recording why in the commit message.
- No network calls in tests. Mock the Anthropic client, run the simulate integration test against the local compose server only.
- Keep stages idempotent, re-running a done stage must be a no-op or a clean overwrite.
- Maintain HELPER_NOTES.md as the single list of VERIFY-AT-RUNTIME items and open questions for the human.
- Never commit secrets, fixtures stay gitignored, generator script is committed.

## 15. Manual smoke checklist for the owner (not for the agent)

1. M2+, upload a real Craig multitrack export of one of your sessions, check transcript quality and recap.
2. M4, paste a hand-made speaking_events.jsonl with a mixed recording, sanity-check attribution, then fix two utterances via the UI and regenerate the recap.
3. M5, on Windows with Discord open, run `tablescribe-helper devices`, then `record` during a real call with consenting friends, verify chunks assemble, events arrive, recap reads correctly.
4. Verify the RPC handshake findings in HELPER_NOTES.md and set HELPER_DISCORD_CLIENT_ID accordingly, or apply to Discord for own RPC scopes before any public release.
