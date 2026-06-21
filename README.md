# TableScribe

**Turn recordings of your tabletop RPG sessions into polished, character-attributed recaps.**

TableScribe ingests session audio (plus optional metadata about who spoke and what
happened), transcribes it, attributes speech to your players and their characters,
and generates a structured D&D-style recap with an LLM — TL;DR, What Happened,
Combat, NPCs, Loot, Open Threads, Memorable Quotes, and DM prep notes, plus a
spoiler-free player handout you can share with a link.

Works for **one** person (record a single mic and let TableScribe diarize the
voices) and scales to a whole table (each player uploads their own track).

---

## Quick start (Docker — recommended)

```bash
cp .env.example .env          # then edit TABLESCRIBE_TOKEN and ANTHROPIC_API_KEY
make up                       # builds + starts api + worker
```

Open **http://localhost:8000**, log in with your `TABLESCRIBE_TOKEN`, and (optionally):

```bash
make seed                     # creates a demo campaign + roster so it isn't empty
make logs                     # tail logs
make down                     # stop
```

`docker compose up --build` (what `make up` runs) starts two services that share a
`./data` volume:

| Service | Role |
|---|---|
| `api`    | FastAPI web app + UI (port 8000) |
| `worker` | Pulls jobs and runs the pipeline (transcribe → attribute → fuse → recap) |

## Quick start (local, no Docker)

Requires Python 3.12, [uv](https://docs.astral.sh/uv/), `ffmpeg`, and (for fixtures)
`espeak-ng` on PATH.

```bash
cp .env.example .env
uv sync
uv run uvicorn tablescribe.app:create_app --factory --reload      # the API + UI
uv run python -m tablescribe.pipeline.runner                       # the worker (2nd terminal)
```

## How a session flows

1. **Create a campaign** and add your roster (player + character names; mark the GM;
   add Discord user IDs if you'll use Discord voice intervals; add a glossary of
   fantasy names so transcription gets them right).
2. **New session** → upload audio. Three modes, pick whatever fits:
   - **Per-speaker tracks** — one clean file per person (e.g. a Craig export). Trivial, accurate.
   - **Mixed + Discord intervals** — one mixed file plus a speaking-events log.
   - **Solo / in-person** — one mixed file, nothing else. TableScribe **diarizes**
     the voices into Speaker 1/2/3 which you map to your roster in one click.
3. **Finalize** → the worker transcribes, attributes, fuses a timeline, and writes the recap.
4. **Read & share** — view the DM recap and the player handout, fix any attribution
   in the transcript, regenerate if you like, and create a read-only **share link**
   for your players. Roll session recaps into a campaign **“story so far.”**

## Desktop helper (Windows session host)

`helper/` is a small CLI for capturing audio on the night:

```bash
# Discord-free: record system audio to one mixed track, then diarize
tablescribe-helper record-local --server http://HOST:8000 --token TOKEN --campaign 1

# Replay a fixture directory through the real upload path (used by CI too)
tablescribe-helper simulate --server URL --token TOKEN --campaign 1 --fixture DIR
```

Audio capture needs the Windows extra: `pip install -e "helper[windows]"`. The
helper only ever uses Discord's **local RPC** — never your auth token or the gateway.

## Development

```bash
make check      # ruff + ruff format + pytest  (must pass before committing)
make fixtures   # synthesize the espeak-ng test session
make fmt        # auto-format + autofix
```

See `SPEC.md` for the full build specification and `HELPER_NOTES.md` for
runtime-verify items (Discord RPC handshake, Windows capture, diarization model tuning).

## Deploying to a real host

The image is plain `python:3.12-slim` + ffmpeg, CPU-only (no GPU required). Any host
that runs `docker compose` works (a small Ubuntu VM is plenty):

1. Copy the repo, set a strong `TABLESCRIBE_TOKEN` and your `ANTHROPIC_API_KEY` in `.env`.
2. `make up`.
3. Put it behind a TLS reverse proxy (Caddy/nginx) — the bearer token and the
   signed login cookie are the only auth, so HTTPS is important in the open.

The `./data` volume holds the SQLite DB, uploaded audio, transcripts, and the
downloaded diarization model — back it up to keep your campaigns.
