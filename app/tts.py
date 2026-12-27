"""Free neural Text-to-Speech synthesis backed by edge-tts with bounded LRU caching."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import re

from .llm import clean_spoken_text

_NEURAL_VOICE_MAP = {
    "polly.joanna": "en-US-AvaMultilingualNeural",
    "polly.matthew": "en-US-AndrewMultilingualNeural",
    "polly.amy": "en-GB-SoniaNeural",
    "google.en-us-neural2-f": "en-US-EmmaMultilingualNeural",
}
_VALID_NEURAL_RE = re.compile(r"^[A-Za-z0-9-]+$")
_MAX_TTS_CHARS = 700
_MAX_CACHE_ENTRIES = 32

_cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
_cache_lock = asyncio.Lock()


class TTSUnavailableError(RuntimeError):
    """Raised when neural TTS synthesis fails or returns empty audio."""


def resolve_neural_voice(voice: str, language: str = "en-US") -> str:
    """Map configured Twilio/display voice names to free edge-tts neural voices."""
    clean = (voice or "").strip()
    if clean and clean.lower().endswith("neural") and _VALID_NEURAL_RE.fullmatch(clean):
        return clean
    mapped = _NEURAL_VOICE_MAP.get(clean.lower())
    if mapped:
        return mapped
    if (language or "").strip().lower().startswith("en-gb"):
        return "en-GB-SoniaNeural"
    return "en-US-AvaMultilingualNeural"


async def synthesize_speech_mp3(
    text: str,
    voice: str = "Polly.Joanna",
    language: str = "en-US",
) -> bytes:
    """Synthesize spoken MP3 bytes in memory via edge-tts with a bounded LRU cache."""
    cleaned = clean_spoken_text(text)
    if not cleaned:
        raise ValueError("Text is required.")
    if len(cleaned) > _MAX_TTS_CHARS:
        raise ValueError(f"Text exceeds maximum TTS length ({_MAX_TTS_CHARS} chars).")

    neural_voice = resolve_neural_voice(voice, language)
    cache_key = (neural_voice, cleaned)

    async with _cache_lock:
        cached = _cache.get(cache_key)
        if cached is not None:
            _cache.move_to_end(cache_key)
            return cached

    try:
        import edge_tts

        communicate = edge_tts.Communicate(cleaned, neural_voice, rate="+3%")
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        audio_bytes = b"".join(chunks)
    except Exception as exc:
        raise TTSUnavailableError("Neural TTS synthesis unavailable.") from exc

    if not audio_bytes:
        raise TTSUnavailableError("Neural TTS synthesis unavailable.")

    async with _cache_lock:
        _cache[cache_key] = audio_bytes
        _cache.move_to_end(cache_key)
        while len(_cache) > _MAX_CACHE_ENTRIES:
            _cache.popitem(last=False)

    return audio_bytes
