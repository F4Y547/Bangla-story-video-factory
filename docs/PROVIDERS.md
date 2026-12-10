# Providers

## LLM (story / script)

- `offline` (default): deterministic beat-sheet composer in `app/engines/offline_brain.py`.
  Works with no network and no key. Every story-creation knob influences the composed
  plan (cast cap, beat density, cultural setting, visual style, tone, ending, idea text).
- `gemini`: set `BSVF_LLM_PROVIDER=gemini` and `GEMINI_API_KEY`. Uses the documented
  `models/{model}:generateContent` endpoint. Model via `GEMINI_MODEL` (default
  `gemini-2.5-flash`). Invalid/failed responses fall back to the offline composer.

## TTS (voice)

- `indicf5`: **local, open-source AI4Bharat IndicF5** (MIT model card, HF gated access).
  Install `pip install git+https://github.com/AI4Bharat/IndicF5.git`; 24 kHz output;
  requires a reference WAV and its exact transcript. Lazy-loaded, cached between calls,
  CPU/CUDA aware. No native emotion tags — cartoon styles come from the real FFmpeg
  effects layer. Terms forbid cloning voices without explicit permission. Full details:
  `docs/VOICE_STUDIO.md`.
- `edge`: Microsoft neural Bengali voices via `edge-tts`. Needs network.
  `BSVF_TTS_VOICE_MALE` and `BSVF_TTS_VOICE_FEMALE` select the voices.
- `none`: disable voice generation (useful in offline tests).
- A character's `voice_profile.voice` is used for all its dialogue lines across the
  project, so voices never change randomly between scenes. Values can be `male`,
  `female`, `child` or an explicit Edge voice id. Narrator voice/rate come from the
  project's voice settings (Voice tab).

## Video

- **Flow assisted mode (default).** No API calls, no automation. See `FLOW_WORKFLOW.md`.
- **Official Veo API (optional).** `app/providers/veo/genai.py` uses only the official
  `google-genai` SDK (`client.models.generate_videos`, `client.operations.get/cancel`).
  Enable with:

  ```bash
  pip install google-genai
  # .env
  GEMINI_API_KEY=your_official_key
  BSVF_VIDEO_PROVIDER=veo
  BSVF_VEO_MODEL=veo-3.1-generate-preview
  ```

  The adapter checks SDK availability and credentials, validates model/duration/aspect/
  resolution, tracks asynchronous operations, polls with a bounded loop, records usage
  metadata, handles quota/permission errors, supports cancellation and downloads through
  the documented file-download path. If anything is missing, the UI labels it unavailable
  and Flow remains the default. **No live Veo generation is verified in this repository's
  test suite** — tests use a fake adapter for metadata/validation only.

## Secondary model assessment

- **ChatterBox-Bangla** (`jongy5/chatterbox-bangla`, mirrored by BosonLab): MIT model
  card, based on `ResembleAI/chatterbox` with an extended 2,530-token Bengali vocabulary.
  Requires the separate `chatterbox-finetuning` toolkit plus a one-line upstream patch
  before inference. Not integrated: the repository cannot verify hardware requirements
  or run a real Bengali quality test without installing that toolkit, and the strict rule
  is not to install every model automatically. Documented here for a future opt-in adapter.
- Indic-Speak is noted by AI4Bharat as a newer 22-language successor; not integrated.

## Render

`BSVF_FFMPEG`, `BSVF_FFPROBE` override the executables. Presets: draft/standard/premium
(aliases high/maximum map to premium) → CRF 26/20/17. Profiles: YouTube 1080p, 4K,
Shorts 1080x1920, square 1080x1080, preview 720p.

## Security of secrets

API keys are read from the environment only. `ProviderSettings.config_json` stores
non-secret settings and a list of environment-variable *names*, never values. The UI
never displays a saved key.
