"""Generate test fixtures: a scripted 4-voice RPG session (~3 minutes).

Synthesizes each voice with espeak-ng (distinct variants and speeds), writes
one clean WAV per speaker, mixes three of the four into mixed.wav with ffmpeg
(the fourth is the operator track), and emits speaking_events.jsonl (with
+/-150 ms jitter, mimicking Discord indicator latency), markers.json and
manifest.json. Output goes to tests/fixtures/ and is gitignored.
"""

import json
import random
import shutil
import subprocess
import sys
import tempfile
import wave
from array import array
from pathlib import Path

FIXTURES_DIR = Path(__file__).parent / "fixtures"
JITTER_MS = 150
TAIL_SILENCE_MS = 1500
RNG_SEED = 20260612

SPEAKERS: dict[str, dict] = {
    "lena": {
        "player_name": "Lena",
        "character_name": "Mira Thorn",
        "voice": "en+f2",
        "speed": 165,
        "user_id": "1001",
        "kind": "speaker",
        "is_gm": False,
    },
    "tom": {
        "player_name": "Tom",
        "character_name": "Brutus Ironhide",
        "voice": "en+m3",
        "speed": 150,
        "user_id": "1002",
        "kind": "speaker",
        "is_gm": False,
    },
    "ana": {
        "player_name": "Ana",
        "character_name": "Sage Willow",
        "voice": "en+f4",
        "speed": 175,
        "user_id": "1003",
        "kind": "speaker",
        "is_gm": False,
    },
    "james": {
        "player_name": "James",
        "character_name": "",
        "voice": "en+m1",
        "speed": 145,
        "user_id": None,
        "kind": "operator_mic",
        "is_gm": True,
    },
}

MIXED_SPEAKERS = ["lena", "tom", "ana"]  # james is the operator track, absent from the mix

GLOSSARY = "Duskmere, Vael the Lich, Sunblade, Mira Thorn, Brutus Ironhide, Sage Willow"

# Each entry: (speaker, gap_ms_before_start, text). A negative gap means the
# line deliberately starts before the previous line has finished (overlap).
# marker:<label> entries inject a marker between lines.
SCRIPT: list[tuple[str, int, str]] = [
    ("james", 500, "Welcome back. When we left off, the party stood at the gates of Duskmere."),
    ("lena", 700, "Mira pulls her hood up and checks the alley for watchers."),
    ("james", 600, "The alley is empty, but you spot fresh boot prints leading toward the crypt."),
    ("tom", 700, "Brutus says we follow the prints before the rain washes them out."),
    ("ana", 600, "Sage Willow whispers a light cantrip and follows behind Brutus."),
    ("james", 700, "You reach the crypt entrance. The iron door hangs open."),
    ("lena", 600, "I check the door for traps before anyone touches it."),
    # Rapid back-and-forth exchange.
    ("james", 350, "Roll investigation."),
    ("lena", 300, "Fourteen."),
    ("james", 300, "You find a thin tripwire connected to a bell above the stairs."),
    ("tom", 250, "Nice catch."),
    ("ana", 300, "Can I disarm it with mage hand?"),
    ("james", 300, "Yes. The wire goes slack without a sound."),
    ("tom", 700, "Brutus leads the way down the stairs with his shield raised."),
    (
        "james",
        600,
        "You enter a burial chamber. A stone sarcophagus bears the sigil of Vael the Lich.",
    ),
    ("lena", 600, "We are NOT opening the sarcophagus."),
    ("tom", 500, "Come on, it could be full of treasure and gold for everyone."),
    # Deliberate overlap moment one: Ana talks over the end of Tom's line.
    ("ana", -900, "Do not even think about it, Brutus."),
    ("james", 700, "As you argue, the sigil begins to glow with pale green light."),
    ("marker", 0, "combat starts"),
    ("james", 500, "Skeletal guardians rise from alcoves along the walls. Roll initiative."),
    ("tom", 400, "Twelve for Brutus."),
    ("lena", 300, "Nineteen."),
    ("ana", 300, "Eight, of course."),
    ("james", 400, "Mira acts first."),
    ("lena", 400, "I dash behind the nearest guardian and drive my dagger between its ribs."),
    ("james", 600, "The blade cracks through bone. It staggers but stays standing."),
    ("tom", 500, "Brutus swings his warhammer at the same guardian."),
    # Deliberate overlap moment two: Lena talks over the end of Tom's line.
    ("lena", -800, "Save some for the rest of us."),
    ("james", 700, "The hammer shatters the guardian into dust. Two more close in."),
    ("ana", 600, "Sage hurls a fire bolt at the far guardian, aiming for its skull."),
    ("james", 600, "It collapses in a heap of charred bone. The last one flees."),
    ("tom", 500, "After it! It might lead us to the Sunblade."),
    ("marker", 0, "treasure room discovered"),
    ("james", 600, "You chase it into a vaulted chamber stacked with dusty offering chests."),
    ("lena", 700, "Before anyone gets greedy, Mira scans the floor for pressure plates."),
    ("james", 600, "The floor is safe, but one chest is wrapped in a faint silver chain of runes."),
    (
        "ana",
        700,
        "Sage casts detect magic and studies the runes carefully before we touch anything.",
    ),
    (
        "james",
        700,
        "The chain is an abjuration ward, old and weakening. It was made to keep something in.",
    ),
    ("tom", 800, "I do not like that at all. Brutus backs away from the chained chest slowly."),
    (
        "lena",
        600,
        "We take the unchained chests and leave the creepy one for the church to handle.",
    ),
    (
        "james",
        700,
        "Inside you find four hundred gold pieces, a silvered shortsword, and a sealed letter.",
    ),
    ("ana", 600, "A letter? Sage holds it up to the light. Who is it addressed to?"),
    (
        "james",
        700,
        "It bears the seal of Vael the Lich, and it is addressed to someone in Duskmere.",
    ),
    ("tom", 500, "Well, that is ominous. We should ask around town tomorrow."),
    ("james", 700, "And on that cliffhanger, we will call it a night. Great session, everyone."),
]


def require(binary: str) -> str:
    path = shutil.which(binary)
    if path is None:
        raise SystemExit(f"{binary} not found on PATH; it is required to generate fixtures")
    return path


def synth(text: str, voice: str, speed: int, tmp_dir: Path) -> tuple[array, int]:
    """Synthesize one utterance with espeak-ng, returning trimmed int16 samples."""
    out = tmp_dir / "utt.wav"
    subprocess.run(
        ["espeak-ng", "-v", voice, "-s", str(speed), "-w", str(out), text],
        check=True,
        capture_output=True,
    )
    with wave.open(str(out), "rb") as wav:
        assert wav.getnchannels() == 1 and wav.getsampwidth() == 2
        rate = wav.getframerate()
        samples = array("h")
        samples.frombytes(wav.readframes(wav.getnframes()))
    # Trim leading/trailing near-silence so manifest timings stay tight.
    threshold = 200
    start = 0
    end = len(samples)
    while start < end and abs(samples[start]) < threshold:
        start += 1
    while end > start and abs(samples[end - 1]) < threshold:
        end -= 1
    return samples[start:end], rate


def write_wav(path: Path, samples: array, rate: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.tobytes())


def main() -> None:
    require("espeak-ng")
    require("ffmpeg")
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(RNG_SEED)

    utterances: list[dict] = []
    markers: list[dict] = []
    rate: int | None = None
    cursor_ms = 0  # end of the previous spoken line
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        clips: list[tuple[str, int, array]] = []  # (speaker, t0_ms, samples)
        for speaker, gap_ms, text in SCRIPT:
            if speaker == "marker":
                markers.append({"ts_ms": cursor_ms + 200, "label": text})
                continue
            spec = SPEAKERS[speaker]
            samples, sample_rate = synth(text, spec["voice"], spec["speed"], tmp_dir)
            if rate is None:
                rate = sample_rate
            assert rate == sample_rate, "espeak produced inconsistent sample rates"
            t0_ms = max(0, cursor_ms + gap_ms)
            t1_ms = t0_ms + round(len(samples) / rate * 1000)
            clips.append((speaker, t0_ms, samples))
            utterances.append({"speaker": speaker, "t0_ms": t0_ms, "t1_ms": t1_ms, "text": text})
            cursor_ms = max(cursor_ms, t1_ms)

    assert rate is not None
    total_ms = cursor_ms + TAIL_SILENCE_MS
    total_samples = round(total_ms / 1000 * rate)

    # Lay each speaker's clips onto a full-length silent track.
    for speaker in SPEAKERS:
        track = array("h", bytes(2 * total_samples))
        for clip_speaker, t0_ms, samples in clips:
            if clip_speaker != speaker:
                continue
            offset = round(t0_ms / 1000 * rate)
            track[offset : offset + len(samples)] = samples
        write_wav(FIXTURES_DIR / f"{speaker}.wav", track, rate)

    # Mix the three remote speakers into mixed.wav with ffmpeg.
    inputs: list[str] = []
    for speaker in MIXED_SPEAKERS:
        inputs += ["-i", str(FIXTURES_DIR / f"{speaker}.wav")]
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs]
        + ["-filter_complex", f"amix=inputs={len(MIXED_SPEAKERS)}:normalize=0"]
        + ["-c:a", "pcm_s16le", str(FIXTURES_DIR / "mixed.wav")],
        check=True,
    )

    # Speaking events with +/-150 ms jitter, mimicking Discord indicator latency.
    events: list[dict] = []
    for utterance in utterances:
        user_id = SPEAKERS[utterance["speaker"]]["user_id"]
        if user_id is None:
            continue
        start = max(0, utterance["t0_ms"] + rng.randint(-JITTER_MS, JITTER_MS))
        stop = max(start + 1, utterance["t1_ms"] + rng.randint(-JITTER_MS, JITTER_MS))
        for ts_ms, state in ((start, "start"), (stop, "stop")):
            events.append(
                {
                    "ts_ms": ts_ms,
                    "source": "discord_rpc",
                    "type": "speaking",
                    "payload": {"user_id": user_id, "state": state},
                }
            )
    events.sort(key=lambda e: e["ts_ms"])
    with (FIXTURES_DIR / "speaking_events.jsonl").open("w", encoding="utf-8") as out:
        for event in events:
            out.write(json.dumps(event) + "\n")

    (FIXTURES_DIR / "markers.json").write_text(json.dumps(markers, indent=1), encoding="utf-8")

    # Overlap windows among the speakers present in the mix (for M3 thresholds).
    overlaps: list[dict] = []
    remote = [u for u in utterances if u["speaker"] in MIXED_SPEAKERS]
    for i, a in enumerate(remote):
        for b in remote[i + 1 :]:
            t0 = max(a["t0_ms"], b["t0_ms"])
            t1 = min(a["t1_ms"], b["t1_ms"])
            if t1 > t0:
                overlaps.append(
                    {"t0_ms": t0, "t1_ms": t1, "speakers": [a["speaker"], b["speaker"]]}
                )

    manifest = {
        "sample_rate": rate,
        "glossary": GLOSSARY,
        "speakers": [{"key": key, "track": f"{key}.wav", **spec} for key, spec in SPEAKERS.items()],
        "mixed_speakers": MIXED_SPEAKERS,
        "utterances": utterances,
        "overlaps": overlaps,
        "markers": markers,
    }
    (FIXTURES_DIR / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    seconds = total_ms / 1000
    print(f"Wrote fixtures for {len(utterances)} utterances ({seconds:.1f}s) to {FIXTURES_DIR}")


if __name__ == "__main__":
    sys.exit(main())
