"""Recap stage: prompt build, Anthropic call, chunking fallback.

If the rendered timeline exceeds RECAP_MAX_INPUT_TOKENS (estimated at 4 chars
per token), the timeline is chunked at marker boundaries or 30-minute
boundaries, each chunk is summarized with the map prompt, and the final recap
is produced from the chunk summaries with the reduce prompt.
"""

import re
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from tablescribe.config import Settings
from tablescribe.models import Campaign, Player, Recap, Session
from tablescribe.pipeline.fusion import fused_path

PROMPT_VERSION = 1

RECAP_PROMPT_TEMPLATE = """\
You are writing the session recap for a tabletop RPG campaign.

CAMPAIGN: {campaign_name}
ROSTER:
{roster_lines}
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
## Loose Ends & Next-Session Prep
A DM-facing checklist: unresolved hooks to follow up, NPCs or factions likely
to react, questions the players raised that need answers, and anything the GM
should prepare before the next session. Bullet points, practical and specific.

Do not invent events that are not supported by the timeline. If attribution
of an important line is uncertain, phrase around it rather than guessing.
"""

PLAYER_HANDOUT_TEMPLATE = """\
Below is a full session recap for a tabletop RPG campaign, written for the GM
and containing GM-facing prep notes.

CAMPAIGN: {campaign_name}

FULL RECAP:
{recap}

Rewrite this as a short, spoiler-free recap to hand to the players. Keep it in
past tense and in-world. Requirements:
- Start with the heading "# {session_title} - Player Recap".
- Include a "## The Story So Far" narrative (150 to 350 words) and a
  "## Where We Left Off" section of 2 to 4 bullets.
- Refer to characters by character name.
- Remove anything GM-only: drop the "Loose Ends & Next-Session Prep" section
  entirely, and omit secrets, unrevealed NPC motives, or hidden information the
  players have not learned in the fiction.
- Do not invent anything not present in the recap.
"""

MAP_PROMPT_TEMPLATE = """\
You are summarizing one chunk of a tabletop RPG session timeline as part of a
map-reduce recap pipeline.

CAMPAIGN: {campaign_name}
GLOSSARY (names and terms that appear in this campaign):
{glossary}

Below is one contiguous chunk of the session's fused timeline.

TIMELINE CHUNK:
{timeline}

Write a dense, factual summary of this chunk. Preserve every proper name,
every party decision, every combat beat and outcome, and any quotable lines
verbatim with their timestamps and speaker attribution. Do not editorialize
and do not omit names or numbers.
"""

STORY_PROMPT_TEMPLATE = """\
You are maintaining the running "story so far" for a tabletop RPG campaign.

CAMPAIGN: {campaign_name}
GLOSSARY (names and terms that appear in this campaign):
{glossary}

Below are the session recaps in chronological order.

SESSION RECAPS:
{recaps}

Write a cohesive "Story So Far" for the whole campaign to date, in past tense
and in-world voice, 200 to 500 words, that a returning player could read to
remember everything important across all sessions. End with a short
"## Current Situation" paragraph describing where things stand right now. Do
not invent events that are not supported by the recaps.
"""

THIRTY_MINUTES_MS = 30 * 60 * 1000
TIMESTAMP_RE = re.compile(r"^\[(\d{2}):(\d{2}):(\d{2})\]")
MARKER_RE = re.compile(r"^\[\d{2}:\d{2}:\d{2}\] >>> MARKER:")


def get_client(settings: Settings) -> Any:
    import anthropic

    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


def estimate_tokens(text: str) -> int:
    return len(text) // 4


def build_roster_lines(players: list[Player]) -> str:
    lines = []
    for player in players:
        if player.is_gm:
            lines.append(f"{player.display_name} is the GM.")
        elif player.character_name:
            lines.append(f"{player.display_name} plays {player.character_name}.")
        else:
            lines.append(f"{player.display_name} plays themselves.")
    return "\n".join(lines)


def build_recap_prompt(
    campaign: Campaign, players: list[Player], session: Session, timeline: str
) -> str:
    return RECAP_PROMPT_TEMPLATE.format(
        campaign_name=campaign.name,
        roster_lines=build_roster_lines(players),
        glossary=campaign.glossary_text,
        notes=session.notes_text,
        timeline=timeline,
        session_title=session.title,
    )


def line_ts_ms(line: str) -> int | None:
    match = TIMESTAMP_RE.match(line)
    if match is None:
        return None
    hours, minutes, seconds = (int(g) for g in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000


def chunk_timeline(timeline: str, max_chars: int) -> list[str]:
    """Split the rendered timeline into chunks of at most max_chars, breaking
    at marker boundaries or 30-minute boundaries."""
    lines = timeline.splitlines()
    chunks: list[list[str]] = []
    current: list[str] = []
    current_chars = 0
    chunk_start_ms = 0
    for line in lines:
        ts_ms = line_ts_ms(line)
        boundary = bool(current) and (
            MARKER_RE.match(line) is not None
            or (ts_ms is not None and ts_ms - chunk_start_ms >= THIRTY_MINUTES_MS)
        )
        if current and (boundary and current_chars + len(line) > max_chars):
            pass  # boundary exists but chunk still has room; keep filling
        if current and current_chars + len(line) > max_chars:
            chunks.append(current)
            current, current_chars = [], 0
        elif boundary and current_chars + len(line) > max_chars // 2:
            # Prefer clean boundaries once a chunk is reasonably full.
            chunks.append(current)
            current, current_chars = [], 0
        if not current and ts_ms is not None:
            chunk_start_ms = ts_ms
        current.append(line)
        current_chars += len(line) + 1
    if current:
        chunks.append(current)
    return ["\n".join(chunk) for chunk in chunks]


def call_model(client: Any, model: str, prompt: str) -> tuple[str, dict[str, int]]:
    response = client.messages.create(
        model=model,
        max_tokens=8192,
        messages=[{"role": "user", "content": prompt}],
    )
    usage = {
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }
    return response.content[0].text, usage


def generate_recap(
    client: Any,
    settings: Settings,
    campaign: Campaign,
    players: list[Player],
    session: Session,
    timeline: str,
) -> tuple[str, str, dict[str, Any]]:
    """Return (full_recap_markdown, player_handout_markdown, token_usage)."""
    total_usage = {"input_tokens": 0, "output_tokens": 0, "map_calls": 0}

    def account(usage: dict[str, int]) -> None:
        total_usage["input_tokens"] += usage["input_tokens"]
        total_usage["output_tokens"] += usage["output_tokens"]

    if estimate_tokens(timeline) > settings.recap_max_input_tokens:
        max_chars = settings.recap_max_input_tokens * 4
        summaries: list[str] = []
        for chunk in chunk_timeline(timeline, max_chars):
            map_prompt = MAP_PROMPT_TEMPLATE.format(
                campaign_name=campaign.name, glossary=campaign.glossary_text, timeline=chunk
            )
            summary, usage = call_model(client, settings.recap_model, map_prompt)
            summaries.append(summary)
            account(usage)
            total_usage["map_calls"] += 1
        timeline = "\n\n".join(summaries)

    prompt = build_recap_prompt(campaign, players, session, timeline)
    markdown, usage = call_model(client, settings.recap_model, prompt)
    account(usage)

    # Derive the spoiler-free player handout from the full recap (one extra call).
    handout_prompt = PLAYER_HANDOUT_TEMPLATE.format(
        campaign_name=campaign.name, session_title=session.title, recap=markdown
    )
    handout, usage = call_model(client, settings.recap_model, handout_prompt)
    account(usage)

    total_usage["prompt_version"] = PROMPT_VERSION
    return markdown, handout, total_usage


def generate_story(
    client: Any, settings: Settings, campaign: Campaign, recap_markdowns: list[str]
) -> tuple[str, dict[str, int]]:
    """Produce a campaign-level 'story so far' from the per-session recaps."""
    joined = "\n\n---\n\n".join(recap_markdowns)
    prompt = STORY_PROMPT_TEMPLATE.format(
        campaign_name=campaign.name, glossary=campaign.glossary_text, recaps=joined
    )
    markdown, usage = call_model(client, settings.recap_model, prompt)
    return markdown, usage


def run(db: DbSession, session_id: int, settings: Settings) -> None:
    session = db.get(Session, session_id)
    campaign = db.get(Campaign, session.campaign_id)
    players = list(db.scalars(select(Player).where(Player.campaign_id == campaign.id)).all())
    timeline = fused_path(settings.tablescribe_data_dir, session_id).read_text(encoding="utf-8")

    client = get_client(settings)
    markdown, handout, token_usage = generate_recap(
        client, settings, campaign, players, session, timeline
    )

    latest = db.scalar(select(func.max(Recap.version)).where(Recap.session_id == session_id))
    db.add(
        Recap(
            session_id=session_id,
            version=(latest or 0) + 1,
            markdown=markdown,
            player_markdown=handout,
            model=settings.recap_model,
            token_usage=token_usage,
        )
    )
