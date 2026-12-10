"""AI4Bharat IndicF5 — local, open-source Bengali TTS provider.

Official interface (AI4Bharat/IndicF5):
    model = AutoModel.from_pretrained("ai4bharat/IndicF5", trust_remote_code=True)
    audio = model(text, ref_audio_path=..., ref_text=...)
Output is 24 kHz. The model is loaded lazily on first synthesis and kept resident.

This provider does NOT claim native emotion tags or arbitrary voice design. Style is
controlled through reference audio conditioning plus the real audio-processing layer in
``app/audio/effects.py``.

Model card: MIT. Hugging Face access is gated — accept the model conditions and log in
before first download. Terms forbid cloning voices without explicit permission.
"""
from __future__ import annotations

import importlib.util
import logging
import os
import threading
import wave
from pathlib import Path
from typing import Any, Optional

from ...config import settings
from .base import TTSError, TTSProvider, TTSSpec

log = logging.getLogger(__name__)


class IndicF5TTS(TTSProvider):
    name = "indicf5_local"

    def __init__(self) -> None:
        self._model: Any = None
        self._device: str = ""
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    @staticmethod
    def dependencies() -> dict[str, bool]:
        return {
            "transformers": importlib.util.find_spec("transformers") is not None,
            "torch": importlib.util.find_spec("torch") is not None,
            "numpy": importlib.util.find_spec("numpy") is not None,
        }

    def available(self) -> bool:
        return all(self.dependencies().values())

    def hardware(self) -> dict:
        """Reported only when explicitly asked; importing torch is expensive."""
        info: dict[str, Any] = {
            "dependencies": self.dependencies(),
            "device_requested": settings.indicf5_device,
            "cuda_available": False,
            "gpu_name": "",
            "model_loaded": self._model is not None,
        }
        if info["dependencies"]["torch"]:
            try:
                import torch
                info["cuda_available"] = bool(torch.cuda.is_available())
                if info["cuda_available"]:
                    info["gpu_name"] = torch.cuda.get_device_name(0)
            except Exception as exc:  # noqa: BLE001
                info["cuda_error"] = str(exc)[:200]
        return info

    def _resolve_device(self) -> str:
        requested = settings.indicf5_device
        if requested in {"cpu", "cuda"}:
            return requested
        try:
            import torch
            return "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:  # noqa: BLE001
            return "cpu"

    def load(self) -> Any:
        """Lazy, thread-safe model load. No download happens at app startup."""
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            deps = self.dependencies()
            if not all(deps.values()):
                missing = ", ".join(k for k, v in deps.items() if not v)
                raise TTSError(
                    f"IndicF5 local TTS needs {missing}. Install with: "
                    "pip install git+https://github.com/AI4Bharat/IndicF5.git"
                )
            try:
                from transformers import AutoModel
            except ImportError as exc:  # pragma: no cover
                raise TTSError(f"transformers could not be imported: {exc}") from exc
            kwargs: dict[str, Any] = {"trust_remote_code": True}
            if settings.indicf5_cache_dir:
                kwargs["cache_dir"] = settings.indicf5_cache_dir
            if settings.indicf5_local_only:
                kwargs["local_files_only"] = True
            self._device = self._resolve_device()
            try:
                model = AutoModel.from_pretrained(settings.indicf5_model, **kwargs)
                if self._device == "cuda" and hasattr(model, "to"):
                    model = model.to("cuda")
                elif hasattr(model, "to"):
                    model = model.to("cpu")
            except Exception as exc:  # noqa: BLE001 - HF gating, network, OOM
                raise TTSError(
                    f"IndicF5 model could not be loaded ({type(exc).__name__}: {str(exc)[:300]}). "
                    "Accept the model conditions on huggingface.co/ai4bharat/IndicF5 and run "
                    "`huggingface-cli login`, or pre-download into the configured cache."
                ) from exc
            self._model = model
            log.info("IndicF5 loaded on %s from %s", self._device, settings.indicf5_model)
            return model

    def unload(self) -> None:
        with self._lock:
            model, self._model = self._model, None
        if model is not None:
            try:
                import torch
                import gc
                del model
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass

    # ------------------------------------------------------------------
    def synthesize(
        self,
        text: str,
        out_path: Path,
        voice: str = "",
        rate: str = "+0%",
        pitch: str = "+0Hz",
    ) -> Path:
        """Backwards-compatible entry point; use ``synthesize_many`` for references."""
        spec = TTSSpec(text=text, out_path=Path(out_path))
        self.synthesize_many([spec])
        return spec.out_path

    def synthesize_many(self, specs: list[TTSSpec], concurrency: int = 1, progress=None) -> list[TTSSpec]:
        if not specs:
            return []
        model = self.load()
        for i, spec in enumerate(specs, start=1):
            if not spec.text.strip():
                raise TTSError(f"empty text for {spec.out_path.name}")
            ref = str(spec.metadata.get("reference_audio") or "")
            ref_text = str(spec.metadata.get("reference_text") or "")
            if not ref or not Path(ref).exists():
                raise TTSError(
                    f"{spec.out_path.name}: IndicF5 requires a reference audio file and its exact transcript"
                )
            if not ref_text.strip():
                raise TTSError(f"{spec.out_path.name}: reference transcript is required")
            try:
                audio = self._call_model(model, spec.text, ref, ref_text)
                self._write_wav(spec.out_path, audio)
            except TTSError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise TTSError(f"IndicF5 inference failed for {spec.out_path.name}: {exc}") from exc
            if progress:
                progress(i, len(specs))
        return specs

    @staticmethod
    def _call_model(model: Any, text: str, ref_path: str, ref_text: str) -> Any:
        """Call the official inference entry point; no alternative endpoint is used."""
        last: Exception | None = None
        for call in (
            lambda: model(text, ref_audio_path=ref_path, ref_text=ref_text),
            lambda: model.inference(text, ref_audio_path=ref_path, ref_text=ref_text),
        ):
            try:
                result = call()
                if result is not None:
                    return result
            except (TypeError, AttributeError) as exc:
                last = exc
        raise TTSError(f"IndicF5 model has no supported inference call: {last}")

    @staticmethod
    def _write_wav(path: Path, audio: Any) -> Path:
        import numpy as np
        arr = audio
        if hasattr(arr, "detach"):
            arr = arr.detach().cpu().numpy()
        arr = np.asarray(arr)
        if arr.ndim == 2:
            arr = arr[0] if arr.shape[0] == 1 else arr[:, 0]
        arr = arr.astype(np.float32)
        if arr.dtype == np.int16 or np.abs(arr).max() > 1.5:
            arr = arr / 32768.0
        peak = float(np.abs(arr).max()) if arr.size else 0.0
        if peak > 1.0:
            arr = arr / peak
        if arr.size < 512:
            raise TTSError("IndicF5 produced an empty or truncated audio buffer")
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(settings.voice_sample_rate or 24000)
            wf.writeframes((arr * 32767.0).astype(np.int16).tobytes())
        return path

    def duration(self, path: Path) -> float:
        with wave.open(str(path), "rb") as wf:
            return wf.getnframes() / float(wf.getframerate())
