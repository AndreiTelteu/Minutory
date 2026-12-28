# Minutory Worker

This directory contains the shared Windows/Linux ingestion application.
For Linux installation and runtime configuration, see [Linux operations](docs/linux-operations.md).
The Windows runtime setup below is specific to Windows 11. Its PySide6
desktop queue prepares several videos, transcribes them locally on a Radeon RX
7900 XTX, persists every transition in SQLite, and uploads independently
retryable artifacts through the Laravel Worker API.

The worker always owns transcription. Every meeting request sends
`start_transcript_server=false`; there is no GUI setting or fallback that can
delegate ASR to Laravel.

## Windows operator setup

1. Copy `.env.example` to the ignored `.env` and set the Worker API URL and authentication.
   `MINUTORY_API_TOKEN` is sent in `X-Token` and must match the server's
   `WORKER_API_TOKEN`. Optional HTTP Basic credentials
   (`MINUTORY_API_BASIC_AUTH_USERNAME` / `MINUTORY_API_BASIC_AUTH_PASSWORD`)
   are sent independently in `Authorization`, for a proxy that requires Basic
   Auth. Optional arbitrary headers (`MINUTORY_API_CUSTOM_HEADER_KEY` /
   `MINUTORY_API_CUSTOM_HEADER_VALUE`) are also supported. Never commit actual
   secret values. Restart the worker after changing `.env`.
2. Obtain a release-approved `manifests/runtime-assets.local.json` containing
   verified immutable HTTPS URLs, archive SHA-256 values, and normalized
   installed-tree SHA-256 values.
3. Double-click `start.bat`. Every launch runs non-mutating bootstrap verification.
   A missing, partial, stale, or modified runtime triggers a full staged bootstrap;
   only a completely verified venv receives the readiness marker and is launched.

The tracked manifest deliberately contains unresolved values instead of invented
hashes. Bootstrap fails closed until a release workstation verifies those assets.
`bootstrap.ps1 -DryRun` validates the exact schema/archive layout without
downloading or writing and reports unresolved assets as an error.
`bootstrap.ps1 -Verify` performs no downloads and checks expected files,
installed-tree digests, the manifest/requirements/schema readiness fingerprint,
venv dependencies, Python, FFmpeg, ROCm CTranslate2, visible HIP device, RX 7900
XTX, and the declared Large v3 model snapshot.

All downloaded/generated data remains below ignored `.venv/`, `libs/`, `models/`,
`cache/`, `work/`, `state/`, and `logs/`.

## Developer setup

```bash
cd minutory-windows-worker
uv sync --extra dev
QT_QPA_PLATFORM=offscreen uv run pytest
uv run ruff format --check .
uv run ruff check .
uv run mypy src/minutory_worker
```

Tests use fake subprocess, ASR, and HTTP transports. Qt tests use the offscreen
platform and skip explicitly when PySide6 is unavailable; no test requires a GPU,
FFmpeg, model, authenticated server, or network.

Copy `.env.example` to the ignored `.env` only on an operator machine and replace
the placeholder token there. Never paste a real credential into source, issues,
test output, or command history.

Useful diagnostics:

```bash
uv run minutory-worker validate-config
uv run minutory-worker list-state
uv run python -m minutory_worker.runtime_verify
```

`validate-config` always renders the token as `[REDACTED]`. `list-state` is a
read-only diagnostic: it does not require the API token, acquire writer ownership,
migrate the database, or recover running stages. Non-loopback API URLs must use
HTTPS; plain HTTP is accepted only for loopback development endpoints.

## Queue and shutdown behavior

Drop MP4, MOV, AVI, or WebM files, or use **Add files**. Canonical paths are
deduplicated and the queue is restored from SQLite after restart. A newly added
file remains **New** and fully editable: choose a client, review or edit the
suggested title/date, and select a compression preset before pressing **Start
processing**. That explicit action schedules its pipeline; if another item is
already using the GPU lane, this item shows **Scheduled** until it begins.
**Stop**, available while an item is still waiting, takes only that item out of the
queue so it can be edited, for example to correct its language. **Start
processing** then puts it back at the end of the queue. An item that has already
started cannot be stopped this way.
**Preflight unprobed** remains available for an explicit probe-only check.
If the server already has a meeting with the same start time as a queued file
(detected from its name or edited by hand), the card shows a warning that links
to it. The check runs when files are added, when clients are refreshed, and when
the meeting time changes; it never blocks processing. Items already sent to the
server are only rechecked while they show a warning, and queued files are not
compared with each other.
Metadata and presets become immutable as soon as meeting creation is attempted,
because a lost response may hide a committed server row. This preserves the API
idempotency contract.

One long-lived execution lane serializes the complete pipeline and holds one
lazy-loaded FasterWhisper model for the application process lifetime. FFmpeg
compression/audio extraction can be cancelled safely and leaves a retryable
failed stage. Active transcription cannot be cancelled and the application
refuses to close until it finishes, avoiding CTranslate2/HIP teardown during ASR.
Errors are concise; the diagnostics disclosure contains copyable redacted detail.
Failed or reconciliation-reset uploads expose separate video/audio/transcript
retry controls. They reconcile first, never request replacement, upload only the
requested artifact when needed, and finalize when all remote artifacts match.

## Runtime boundary

After WAV conversion, HIP Faster-Whisper transcription and DirectML speaker
diarization begin concurrently in bounded one-item lanes. The worker waits for
both, merges temporal speaker evidence into `transcript.json`, then uploads the
final transcript with `start_transcript_server=false`. The ONNX adapter uses the
RX 7900 XTX `MINUTORY_DML_DEVICE_ID` (normally `0`) through
`DmlExecutionProvider`; if DirectML initialization or inference fails, it
retries the same local ONNX bundle with `CPUExecutionProvider`. If both fail,
the transcript is still uploaded with `speaker: "Unknown"` and failure metadata.

The production ASR backend is `faster-whisper` 1.2.0 Large v3 through the official
CTranslate2 ROCm/HIP Windows wheel pinned to 4.8.1. The CTranslate2 API uses
`device="cuda"` for HIP and `compute_type="float16"`. `faster-whisper` is imported
lazily, and one model object remains alive for the worker process lifetime.
`whisper.cpp` is neither the default nor a fallback.
Production always loads the verified local `models/large-v3` directory. Launchers
force `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`; a missing model is an
actionable startup error, never a network download.

For diarization assets, first accept the gated
`pyannote/speaker-diarization-3.1` terms in Hugging Face. Set
`MINUTORY_DIARIZATION_TOKEN` in the ignored local `.env`, then run
`./resolve-assets.ps1`.
The resolver pins and exports the audited `pyannote-onnx-extended` commit into
`models/pyannote-diarization-3.1-onnx` and builds the offline DirectML wheelhouse.
The resolver reads it only from the ignored local `.env` (or a process
environment override); bootstrap and normal worker startup never read or contact
Hugging Face.
The export step uses an isolated Python 3.11 virtual environment because the
model's compatible `pyannote.audio` version requires the legacy torchaudio API.
Set `MINUTORY_EXPORT_PYTHON` to a Python 3.11 executable only when your default
`python` command is a different version.

`resolve-assets.ps1` caches successful wheelhouse, Large-v3, and ONNX export
builds for the rest of the local calendar day in `cache/resolve/daily/`. A
second run that day reuses the recorded archive and installed-tree SHA-256
values without downloading, extracting, or rehashing the large files. A change
to `requirements-runtime.txt` invalidates only the wheelhouse cache. Delete a
specific daily marker to force an immediate rebuild.

See [Architecture](docs/architecture.md), [Stage 3 notes](docs/stage3-operations.md),
and [Stage 4 Windows operations](docs/stage4-operations.md).
