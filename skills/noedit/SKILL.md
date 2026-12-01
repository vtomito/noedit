---
name: noedit
description: Assemble talking-head and vlog videos from a single edit_spec.json using NoEdit by vTomito (FFmpeg + Pillow CLI). Use when cutting raw footage, mixing voice/BGM/SFX to target LUFS, applying anchor-locked smooth zooms, rendering validated captions and overlays, or fast-patching individual scenes or audio tracks.
---

# NoEdit by vTomito

`NoEdit` is an open-source, deterministic FFmpeg + Pillow video assembly engine for AI coding agents. Instead of writing ad-hoc Python and FFmpeg filtergraphs from scratch for each video, generate a single `edit_spec.json` and run `noedit`.

- Repository: `https://github.com/vtomito/noedit`
- Best for: talking-head videos, vlogs, interviews, podcasts, reels, and shorts where frame-accurate cuts, loudness-calibrated audio, smooth anchor-locked zoom, and clean captions matter.
- Pair with Remotion or HyperFrames when you also need custom motion graphics, charts, or HTML/CSS animations.

## 1. Run or Install

Prefer `uvx` pinned to a release tag when `uv` is available; otherwise install with `pip`:

```bash
# Run directly with uvx (no global install needed)
uvx --from git+https://github.com/vtomito/noedit@v0.1.0 noedit schema

# Or install via pip
pip install git+https://github.com/vtomito/noedit@v0.1.0
noedit schema
```

Requirements: Python 3.10+, `ffmpeg` and `ffprobe` on `PATH`, and `pillow` (installed automatically by `uvx`/`pip`).

## 2. Standard 4-Step Workflow

Always run `preview` before `render`.

### Step 1: Inspect the schema and capabilities

```bash
noedit schema
```

Read the JSON output for the exact fields supported by `edit_spec.json`. For visual examples and JSON snippets of all built-in caption and overlay styles (`quote_card` themes/frames, `editorial_card` stacks, boxless accents, growing `enumerate` boxes), see `docs/STYLES.md`.

### Step 2: Prepare timestamps and write `edit_spec.json`

- If a word-level transcript JSON is provided, pass it via `"transcript": "/path/to/transcript.json"` so `noedit` can verify cut boundaries against word timestamps and run multi-speaker leveling.
- If no transcript is available, transcribe the source audio locally (for example with `whisper.cpp` or `faster-whisper`) before choosing cut timestamps so words are not clipped.
- Prefer source timestamps (`src_a`, `src_b`, `src_t`) over output timestamps (`out_a`, `out_b`, `out_t`); `noedit` maps source timestamps onto the edited timeline automatically.
- Configure `camera.anchor` (or `camera.eye`) to keep smooth zooms centered on the subject.

### Step 3: Run `preview` and visually inspect the generated stills

```bash
noedit preview edit_spec.json
```

`preview` runs fast pre-render validation before encoding full video:
- Checks optional duration tolerance (`targetSec` / `maxDiffPct`) and detects clipped words at cut boundaries.
- Mixes voice, multi-speaker leveling, BGM ducking/crossfades, and relative-loudness SFX into a mastered WAV (`work/master_audio.wav`).
- Renders all caption and overlay RGBA PNGs and checks for timing overlaps, cut-boundary crossings, width overflows, and any configured character or style constraints.
- Extracts representative preview still frames (`work/stills/*.jpg`) for visual inspection.

Inspect the extracted stills before rendering. Adjust coordinates, wrapping, or styles in `edit_spec.json` and re-run `preview` if anything overlaps the subject.

### Step 4: Render and verify

```bash
noedit render edit_spec.json --reuse-preview
```

`render` encodes scenes in parallel (auto-probing hardware acceleration and falling back to `libx264`), concatenates chunks losslessly (`-c:v copy`), audits final LUFS/true peak and A/V sync, and writes `out/edit-report.md`.

## 3. Fast Partial Revisions (`patch`)

Avoid re-rendering the entire video for targeted changes:

```bash
# Replace only the audio track without re-encoding video (-c:v copy)
noedit patch edit_spec.json --audio-only

# Re-render only specific scenes
noedit patch edit_spec.json --scene 4
noedit patch edit_spec.json --scene 4,5 --remaster-audio
```

## 4. Font Configuration

`noedit` auto-discovers system fonts across macOS, Windows, and Linux. To specify custom fonts, set `fonts` (`main`, `medium`, `bold`, `hand`) inside `edit_spec.json` or set environment variables `NOEDIT_FONT_MAIN`, `NOEDIT_FONT_MEDIUM`, `NOEDIT_FONT_BOLD`, and `NOEDIT_FONT_HAND`.
