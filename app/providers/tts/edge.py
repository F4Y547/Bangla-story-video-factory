"""Microsoft Edge neural TTS adapter (Bangla bn-BD voices).

Uses the public `edge-tts` package. It needs network access but no API key, which
makes real Bengali audio available in the MVP. Google Cloud TTS can be added
later behind the same interface.

Synthesis is batched: one event loop, several concurrent requests, per-item
retry. A full script is 40-80 short lines, so serial requests would take far too
long.
"""
from __future__ import annotations

import asyncio
import logging
import re
import threading
from pathlib import Path

from ...editor.media import MediaError, concat_wavs, to_wav, wav_duration
from .base import TTSError, TTSProvider, TTSSpec

log = logging.getLogger(__name__)

_MAX_CHUNK = 320


def _run_async(coro_factory):
    """Run a coroutine on a private loop in a worker thread.

    edge-tts is async; the pipeline is synchronous and may already be inside an
    event loop (NiceGUI), so we never touch the caller's loop.
    """
    box: dict = {}

    def runner() -> None:
        loop = asyncio.new_event_loop()
        try:
            box["value"] = loop.run_until_complete(coro_factory())
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            box["error"] = exc
        finally:
            loop.close()

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def _split_for_tts(text: str, limit: int = _MAX_CHUNK) -> list[str]:
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
    sentences = [s.strip() for s in re.split(r"(?<=[।!?])\s*", text) if s.strip()]
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if len(current) + len(sentence) + 1 <= limit:
            current = f"{current} {sentence}".strip()
        else:
            if current:
                chunks.append(current)
            current = sentence[:limit]
    if current:
        chunks.append(current)
    return chunks


class EdgeTTS(TTSProvider):
    name = "edge_tts"

    def available(self) -> bool:
        try:
            import edge_tts  # noqa: F401
        except ImportError:
            return False
        return True

    # ------------------------------------------------------------------
    def synthesize(
        self,
        text: str,
        out_path: Path,
        voice: str = "",
        rate: str = "+0%",
        pitch: str = "+0Hz",
    ) -> Path:
        spec = TTSSpec(text=text, out_path=Path(out_path), voice=voice, rate=rate, pitch=pitch)
        self.synthesize_many([spec])
        return spec.out_path

    def synthesize_many(self, specs: list[TTSSpec], concurrency: int = 4, progress=None) -> list[TTSSpec]:
        if not specs:
            return []
        try:
            import edge_tts
        except ImportError as exc:  # pragma: no cover
            raise TTSError("edge-tts is not installed") from exc

        for spec in specs:
            if not spec.text.strip():
                raise TTSError(f"empty text for {spec.out_path.name}")
            spec.voice = spec.voice or self.resolve_voice("male")
            spec.out_path = Path(spec.out_path)
            spec.out_path.parent.mkdir(parents=True, exist_ok=True)

        _run_async(lambda: self._gather(edge_tts, specs, concurrency, progress))

        # Convert to 48k mono PCM wav for sample-exact timeline assembly.
        for spec in specs:
            mp3 = spec.tmp_mp3
            wav = spec.out_path
            if not mp3.exists() or mp3.stat().st_size < 512:
                raise TTSError(f"edge-tts produced no audio for {wav.name}")
            try:
                to_wav(mp3, wav)
            except MediaError as exc:
                raise TTSError(f"could not convert {mp3.name}: {exc}") from exc
            finally:
                mp3.unlink(missing_ok=True)
        return specs

    async def _gather(self, edge_tts, specs: list[TTSSpec], concurrency: int, progress) -> None:
        sem = asyncio.Semaphore(max(1, concurrency))
        done = {"n": 0}

        async def one(spec: TTSSpec) -> None:
            async with sem:
                last: Exception | None = None
                for attempt in range(3):
                    try:
                        await edge_tts.Communicate(
                            spec.text, spec.voice, rate=spec.rate, pitch=spec.pitch
                        ).save(str(spec.tmp_mp3))
                        if spec.tmp_mp3.exists() and spec.tmp_mp3.stat().st_size > 512:
                            break
                        last = TTSError("empty output")
                    except Exception as exc:  # noqa: BLE001 - network flakiness
                        last = exc
                    await asyncio.sleep(1.2 * (attempt + 1))
                else:
                    raise TTSError(f"TTS failed for {spec.out_path.name}: {last}") from last
                done["n"] += 1
                if progress:
                    progress(done["n"], len(specs))

        await asyncio.gather(*(one(s) for s in specs))

    def duration(self, path: Path) -> float:
        try:
            return wav_duration(Path(path))
        except (OSError, EOFError, MediaError) as exc:
            raise TTSError(f"cannot read synthesized audio: {exc}") from exc
