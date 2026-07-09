# Transcript Navigator

Local transcription workflow for long videos using NVIDIA Parakeet-TDT through NeMo, plus a browser UI for navigating the transcript, source video, tagged sections, and quick clip-export commands.

This project was built and tested on Windows. The scripts and paths have been made macOS-friendly where practical, but MacBook support is still TBD until it is tested on real hardware.

## What This Does

- Extracts 16 kHz mono WAV audio from media files.
- Splits long recordings into chunks so transcription can resume from cache.
- Writes timestamped transcript outputs: `.txt`, `.md`, `.srt`, `.vtt`, `.segments.json`, `.words.json`, and `.chars.json`.
- Combines multiple recordings into one continuous timeline.
- Serves a local web UI with:
  - source video playback,
  - searchable timestamped transcript,
  - AI-authored section navigation,
  - transcript/video sync,
  - clip range selection,
  - generated `ffmpeg` commands for cutting clips from the original MP4s.

## Repository Layout

Tracked source files:

- `src/transcribe_parakeet.py`: transcribes one or more media files.
- `src/combine_parts.py`: combines multiple transcript outputs into a single timeline.
- `src/serve_ui.py`: local HTTP server for the transcript/video UI.
- `web/`: static UI files.
- `scripts/run_transcribe.ps1` / `scripts/serve_ui.ps1`: Windows helpers.
- `scripts/run_transcribe.sh` / `scripts/serve_ui.sh`: macOS/Linux helpers.

Generated/local files are intentionally ignored by Git:

- `inputs/` or `videos/`: local source media.
- `audio/`: extracted WAVs and audio chunks.
- `outputs/`: transcripts, combined outputs, section tags, and clip exports.
- `.venv/`, `.uv-python/`, `python/`, `bin/`: local Python/uv environments.
- `logs/`: local server/transcription logs.

## Setup

Install `uv` first:

- Windows: `winget install astral-sh.uv`
- macOS: `brew install uv`

Then install dependencies from the project root:

```powershell
uv sync
```

On Windows with NVIDIA CUDA, you may want to install CUDA-enabled PyTorch separately according to the current PyTorch instructions. The default `pyproject.toml` is intentionally cross-platform and does not force a Windows/CUDA wheel index.

## 1. Add Source Media

Put source videos in either:

- `inputs/`
- `videos/`
- or any folder you pass to the UI with `--media-dir`

Example:

```text
inputs/
  part-1.mp4
  part-2.mp4
```

The UI only streams video from known media directories or paths explicitly listed in the media map. This avoids accidentally exposing arbitrary local files.

## 2. Generate Transcripts

Windows PowerShell:

```powershell
.\scripts\run_transcribe.ps1 .\inputs\part-1.mp4 .\inputs\part-2.mp4
```

macOS/Linux:

```bash
./scripts/run_transcribe.sh ./inputs/part-1.mp4 ./inputs/part-2.mp4
```

Direct `uv` form:

```bash
uv run --managed-python --python 3.12 python src/transcribe_parakeet.py ./inputs/part-1.mp4 ./inputs/part-2.mp4
```

Outputs are written under `outputs/` using each source filename stem:

```text
outputs/
  part-1.segments.json
  part-1.words.json
  part-1.txt
  part-1.srt
  part-1.vtt
```

Long recordings are split into chunks. Chunk transcript caches live under `outputs/<stem>.chunk-cache/`, so interrupted or partial runs can resume.

Useful flags:

```bash
--chunk-seconds 300
--device auto
--device cpu
--force-audio
--force-chunks
--force-transcribe
```

## 3. Combine Multi-Part Recordings

If your recording spans multiple source files, combine their transcript outputs into one continuous timeline:

```bash
uv run --managed-python --python 3.12 python src/combine_parts.py ./inputs/part-1.mp4 ./inputs/part-2.mp4 --output-stem stream_combined --title "My Stream"
```

This writes:

```text
outputs/stream_combined.segments.json
outputs/stream_combined.words.json
outputs/stream_combined.txt
outputs/stream_combined.md
outputs/stream_combined.srt
outputs/stream_combined.vtt
outputs/stream_combined.media.json
```

The media map tells the UI which source videos make up the combined timeline:

```json
{
  "id": "stream_combined",
  "title": "My Stream",
  "parts": [
    {
      "id": "part-1",
      "label": "Part 1",
      "filename": "part-1.mp4",
      "offset": 0.0,
      "duration": 1234.5
    }
  ]
}
```

If your videos are not in `inputs/` or `videos/`, either run the UI with `--media-dir`, or add an explicit `path` field to each part in `outputs/stream_combined.media.json`.

## 4. Tag Sections With a Local AI Model

The web UI expects a sections file:

```text
outputs/stream_combined.sections.json
```

This is intended to be created after transcription by giving a local AI model the transcript and asking it to identify chapters/sections. You can use any local or private model workflow you like; the important part is producing the JSON shape below.

Required structure:

```json
{
  "id": "stream_combined",
  "title": "My Stream",
  "date": "2026-07-06",
  "description": "Short description of the recording.",
  "duration_seconds": 3600.0,
  "sections": [
    {
      "id": "intro",
      "title": "Intro",
      "summary": "Opening remarks and stream setup.",
      "start": 0.0,
      "end": 120.0,
      "color": "#7c9cff",
      "tags": ["intro", "setup"]
    }
  ]
}
```

Suggested AI prompt:

```text
You are organizing a timestamped stream transcript for a transcript/video browser.

Read the transcript and produce JSON only. Group the recording into useful sections for navigation. Each section needs:
- id: kebab-case stable id
- title: short human-readable title
- summary: one sentence
- start: section start time in seconds
- end: section end time in seconds
- color: accessible hex color
- tags: 2-5 short tags

Use the transcript timestamps to choose boundaries. Keep sections contiguous and ordered. Return exactly the JSON object matching this schema:
{ "id": "...", "title": "...", "date": "...", "description": "...", "duration_seconds": 0, "sections": [...] }
```

The UI can load without sections, but the section rail and section jump behavior depend on this file.

## 5. Run the Local Web UI

The UI is not a static file you open directly. Run the local server so it can serve JSON APIs and stream video with HTTP Range support.

Windows:

```powershell
.\scripts\serve_ui.ps1
```

macOS/Linux:

```bash
./scripts/serve_ui.sh
```

Direct `uv` form:

```bash
uv run --managed-python --python 3.12 python src/serve_ui.py --host 127.0.0.1 --port 8765 --output-stem stream_combined --media-dir ./inputs
```

Then open:

```text
http://127.0.0.1:8765/
```

Useful server flags:

```bash
--output-dir outputs
--audio-dir audio
--output-stem stream_combined
--media-dir ./inputs
--media-dir /path/to/videos
```

## UI Workflow

- Left rail: AI-tagged sections.
- Middle pane: source video and clip builder.
- Right pane: full transcript.
- Click a transcript line to seek the video.
- Use `In` / `Out` buttons beside transcript timestamps to mark a clip range.
- Copy the generated `ffmpeg` command and run it from the project root.
- Clip exports are written under `outputs/clips/`.

The generated clip command resolves `ffmpeg` from the Python dependency `imageio-ffmpeg`, so users do not need a global `ffmpeg` install.

## Publishing Notes

Before pushing to GitHub, do not commit:

- source videos,
- generated WAVs,
- transcript outputs,
- local clip exports,
- `.venv` or bundled Python/uv binaries,
- logs.

The `.gitignore` is set up for that. If you want to publish an example, add a tiny sample transcript/media fixture intentionally rather than committing real stream data by accident.

## Platform Status

- Windows: built and manually tested.
- macOS: scripts and paths have been made portable, but the full workflow has not been tested on a MacBook yet.
- GPU support: CUDA works on the original Windows test machine, but default dependency metadata is cross-platform. Platform-specific PyTorch acceleration may need separate setup.
