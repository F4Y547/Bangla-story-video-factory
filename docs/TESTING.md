# Testing

```bash
pytest -q
```

Current suite: **71 passing tests, 1 skipped** (the opt-in real IndicF5 inference test).
Fixtures in `tests/conftest.py` isolate the database,
projects, storage *and assets* in a temporary directory, so tests never touch real user
projects. TTS is disabled (`BSVF_TTS_PROVIDER=none`) and the LLM provider is forced to
`offline`, so no paid API is called.

| File | Coverage |
|---|---|
| `test_engines.py` | Offline composer determinism, all genres, script expansion, prompt builders, story persistence |
| `test_services.py` | Story version safety and rewrites; scene/shot CRUD, split/merge, stable reorder; character locking/voice/consistency; environment CRUD; project duplicate/archive/backup/restore; path containment; subtitle style/timing/segments; audio library; real QC checks; Flow package completeness; export chapters; system health; Veo validation with a fake adapter |
| `test_api.py` | Existing production endpoints |
| `test_api_management.py` | Every new management endpoint group, status codes and confirmations |
| `test_media.py` | Clip validation, shot matching, takes, subtitle rebuilding when voice moves |
| `test_render.py` | Real FFmpeg render, probe verification and QC |
| `test_voice_studio.py` | Bengali text preparation, distinct presets, real FFmpeg pitch/speed/fades, profile CRUD, mocked IndicF5 inference, batch generation, take approval/reprocess, scene/project assembly, subtitle sync, management API, and a full voice-to-MP4 render workflow |

## Integration test of the full workflow

`test_render.py::_build_two_shot_project` creates a complete two-shot project with real
fixture clips and measured audio, then renders and runs QC. The management tests layer
story/script/editing services on top. Together they exercise:

```
create → story → approve → script → prompts → imported video fixtures →
audio timing → subtitles → timeline → real MP4 render → QC → export package
```

## Adding tests

Use the `project` fixture for a fresh isolated project. Call services with
`with get_session() as s:` so commits happen on exit. For API tests, build a `FastAPI`
app with both routers as in `tests/test_api_management.py`.

External providers must be mocked. A fake Veo adapter (`_FakeVeo` in `test_services.py`)
and `FakeProvider` in `test_voice_studio.py` demonstrate metadata persistence and real
file writes without calling a network/model API. Never assert a real provider worked
from a mocked response.

### Real IndicF5 inference (opt-in, not executed in the default suite)

The skipped test `test_real_bengali_indicf5_inference` is the documented real check.
It requires the IndicF5 install, HF gated access, downloaded weights, and an operator-
supplied reference WAV plus its exact transcript:

```powershell
$env:BSVF_RUN_REAL_INDICF5_TEST="1"
$env:BSVF_TEST_INDICF5_REFERENCE="C:\path\to\reference.wav"
$env:BSVF_TEST_INDICF5_TRANSCRIPT="এই রেফারেন্সের ঠিক লেখা"
$env:BSVF_TTS_PROVIDER="indicf5"
pytest -q tests/test_voice_studio.py -k real
```

It verifies a non-empty 24 kHz Bengali WAV with measured duration. **It has not been
run in this environment** (IndicF5/torch are not installed), so no claim is made that
live IndicF5 generation was verified here.
