# Bangla Cartoon Voice Studio

Local, open-source Bengali voice production. The studio uses **AI4Bharat IndicF5** as
its primary engine, conditions it on your own reference audio + exact transcript, and
applies real FFmpeg audio processing for cartoon character styles. No paid API is used
and nothing is generated at application startup.

## Install (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# Local IndicF5 engine (large; install only when you will use it):
pip install git+https://github.com/AI4Bharat/IndicF5.git
# Accept the model conditions at https://huggingface.co/ai4bharat/IndicF5
huggingface-cli login
```

Linux/macOS: `source .venv/bin/activate`, same pip commands.

`requirements.txt` deliberately does **not** include `torch`/`transformers` so the
existing app still starts with no model installed.

## Model download

Weights are downloaded lazily the first time you press **Load model** in the Voice
Studio or generate audio. Configure with `.env`:

```dotenv
BSVF_TTS_PROVIDER=indicf5
BSVF_INDICF5_MODEL=ai4bharat/IndicF5
BSVF_INDICF5_DEVICE=auto          # auto | cpu | cuda
BSVF_INDICF5_CACHE_DIR=            # optional; empty = ~/.cache/huggingface/hub
BSVF_INDICF5_LOCAL_ONLY=0         # 1 = never download
BSVF_VOICE_SAMPLE_RATE=24000      # official IndicF5 output rate
BSVF_VOICE_BATCH_SIZE=4
```

Pre-download manually if preferred:

```bash
huggingface-cli download ai4bharat/IndicF5 --local-dir C:\bsvf\models\IndicF5
# then set BSVF_INDICF5_CACHE_DIR and BSVF_INDICF5_LOCAL_ONLY=1
```

Never commit cache directories or credentials.

## Hardware

IndicF5 is a ~0.4B-parameter model. CUDA is strongly recommended for batches; CPU
inference works but is slow. The Studio shows CPU count, RAM, CUDA availability, GPU
name, dependency status and a recommendation. Keep one model loaded and batch
conservatively (default 1 concurrent inference job) to avoid OOM. No real-time
performance is claimed.

## Create a reusable character voice

1. Open **Voice Studio → Voice characters**.
2. Create a profile: name, character name, voice identity, processing preset
   (e.g. `excited_hero`), speed, pitch and volume.
3. Upload a **reference WAV/MP3/FLAC** (≤50 MB) and type its **exact transcript**.
   IndicF5 requires both; without them generation refuses with a clear error.
4. Press **Generate test sample** — this is queued, not run in the UI thread.
5. Set the profile active. Profiles with no project id are reusable across projects.

Voice direction text is descriptive. IndicF5 has **no native emotion tags** and does
not guarantee identical speaker identity across takes.

## Cartoon processing presets

Presets map to distinct, independently adjustable FFmpeg DSP settings (pitch in
semitones via `asetrate`+`aresample`+compensating `atempo`, speed via `atempo`, volume,
`loudnorm`, `afftdn` denoise, `aecho` space):

Normal Narrator, Funny Cartoon, Cute Character, Deep Character, Elderly Character,
Dramatic Villain, Excited Hero, Whispering Character, Angry Character, Surprised
Character. Use **Take editor → Create processed take** to A/B an effect chain against
the original; this always writes a new take.

## Dialogue workflow

1. Open an existing project with a generated script.
2. **Dialogue & batches → Import dialogue from script.** Narration and dialogue are
   extracted from scenes/shots; original text is stored untouched and a prepared copy
   (NFC, whitespace, optional digit conversion, user dictionary) is shown separately.
3. Correct speakers and assign voice profiles per line.
4. **Generate** one line or **Generate all missing**. Work runs in the persistent job
   queue with real progress, retry/cancel after restart recovery, and idempotency keys
   to prevent duplicate output.
5. Preview, **Approve** or reject takes; approved audio is never overwritten.
6. **Assemble project audio** writes a measured 48 kHz voice track compatible with the
   existing FFmpeg timeline; **Sync subtitles to voice** rebuilds SRT/ASS from the
   measured layout. Word-level timestamps are not available and are not invented.
7. Render the video from the existing Timeline tab — the voice track is picked up
   automatically.

## API

`/docs` lists all endpoints. Prefix `/api/voice-studio`. Key routes:
`providers`, `hardware`, `model/status`, `model/load`, `model/unload`, `model/test`,
`projects/{id}/profiles`, `profiles/{id}/reference`, `projects/{id}/lines/extract`,
`projects/{id}/lines`, `lines/{id}/generate`, `projects/{id}/generate-batch`,
`projects/{id}/jobs`, `projects/{id}/takes`, `takes/{id}/approve`,
`projects/{id}/assemble/project`, `projects/{id}/subtitles/sync`,
`projects/{id}/export`.

## Licence and consent

- IndicF5 model card: **MIT**. Hugging Face access is gated; you must accept its conditions.
- Model terms: **only clone voices for which you have explicit permission.**
- Training data: Rasa, IndicTTS, LIMMITS and IndicVoices-R; check those dataset terms for
  your jurisdiction before commercial voice cloning.
- ChatterBox-Bangla (investigated, not integrated): MIT model card, base ChatterBox
  toolkit; requires a patched vocabulary loader. Not installed automatically.
- Bundled Noto Sans Bengali: SIL OFL.

## Troubleshooting

- `IndicF5 local TTS needs transformers, torch, numpy` → install the Git package above.
- `model could not be loaded` → accept HF model conditions, run `huggingface-cli login`,
  or pre-download and set `BSVF_INDICF5_LOCAL_ONLY=1`.
- `requires a reference audio file and its exact transcript` → upload both on the profile.
- Slow CPU generation → shorten lines, set `BSVF_VOICE_BATCH_SIZE=1`, or use CUDA.
- `format mismatch in take_001.wav` → assembly resamples studio takes to 48 kHz
  automatically; if you imported a custom file, convert it first.
