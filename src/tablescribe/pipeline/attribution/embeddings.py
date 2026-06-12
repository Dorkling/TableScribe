"""Speaker-embedding tiebreakers for attribution (v2 hook, NOT implemented).

This module is the clearly named hook reserved by the spec for ML diarization
and speaker-embedding tiebreakers (e.g. pyannote). v0/v1 must not implement
it. A future version may use speaker embeddings to break ties on `overlap`
words and to re-score `unknown` utterances; the entry point is expected to
take the mixed-track audio plus candidate intervals and return per-candidate
similarity scores.
"""
