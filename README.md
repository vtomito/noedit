# NoEdit

**by [vTomito](https://vtomito.com)**

> **Don't edit timelines. Write one `edit_spec.json`, let FFmpeg assemble the cut.**

`NoEdit` is an open-source, lightweight FFmpeg + Pillow video assembly engine built for AI coding agents (**Claude Code**, **Codex**, **Cursor**, and local workflows). Instead of letting an LLM rewrite fragile FFmpeg filtergraphs from scratch on every video, the agent outputs a single declarative `edit_spec.json` and `NoEdit` handles cutting, loudness-calibrated audio mastering, anchor-locked smooth zooms, validated caption overlays, chunked parallel rendering, and fast scene-level patching.

- **Pure assembly engine**: No LLM calls, no API keys, no opinionated editorial rules hardcoded. Bring your own workflow (or plans from [vTomito](https://vtomito.com), an AI video planning platform that turns raw footage into ready-to-edit video plans) and assemble deterministically.
- **Minimal dependencies**: Python 3.10+, `pillow`, and system `ffmpeg`/`ffprobe`.
- **License**: Apache-2.0.

---

## Install as an AI Agent Skill

Teach Claude Code, Codex, or other compatible agents how to use `NoEdit` in one command:

```bash
npx skills add vtomito/noedit
```

## Quick Start (CLI)

Run directly with `uvx` (no global install needed) or install via `pip`:

```bash
# Option A: uvx (recommended)
uvx --from git+https://github.com/vtomito/noedit@v0.1.2 noedit schema

# Option B: pip
pip install git+https://github.com/vtomito/noedit@v0.1.2
noedit schema
```

### Four Commands

```bash
# 1. Print supported capabilities and edit_spec.json schema
noedit schema

# 2. Cut checks + audio mastering + caption QA + preview still extraction
noedit preview edit_spec.json

# 3. Parallel scene-chunked render + post-render LUFS/sync audit + out/edit-report.md
noedit render edit_spec.json --reuse-preview

# 4. Fast partial revisions without re-rendering the whole video
noedit patch edit_spec.json --scene 4
noedit patch edit_spec.json --audio-only
```

See [examples/sample_spec.json](examples/sample_spec.json) for a minimal starting spec and [docs/STYLES.md](docs/STYLES.md) for the complete built-in captions and overlays guide.

---

## Built-in Styles Preview

![NoEdit built-in captions and overlays](docs/styles-overview.png)

Full reference and copy-paste JSON snippets: **[docs/STYLES.md](docs/STYLES.md)**.

---

## What It Does

- **Frame-accurate timeline & checks**: Trim segments from source timestamps (`src_a`, `src_b`), pitch-preserving speed ramps, cross-dissolve transitions, transcript word-clip detection at cut boundaries, and optional target duration tolerance checks.
- **Loudness-calibrated audio mastering**: Seam crossfades at cuts, automatic multi-speaker leveling, pre-mix voice headroom normalization, multi-track BGM with configurable ducking and crossfades, `ebur128` momentary-loudness SFX calibration relative to local voice, and final LUFS / true-peak limiting.
- **Anchor-locked camera motion**: Smooth oversampled zoom anchored to configurable subject coordinates (`camera.anchor` / `camera.eye`), optional handheld motion, and configurable max-scale guards.
- **Captions, overlays & pre-render QA**: 16:9 and 9:16 RGBA PNG rendering with Pillow (main subtitles, bold/red emphasis, `center_big` dimmed callouts, boxless top context labels, chapter titles, emotion callouts, corner-framed quote cards, editorial comparison cards, repeat counters, stretch text, typing, and enumerate) plus automated checks for timing overlap, cut-boundary crossings, max width, custom banned characters, and representative preview stills (`work/stills/*.jpg`).
- **Fast chunked rendering & patching**: Scene-level parallel encoding with automatic hardware-encoder probing and `libx264` fallback, lossless stream-copy `concat`, `--scene N` partial scene swaps, and `--audio-only` (`-c:v copy`) audio swaps.

## Local Development

```bash
git clone https://github.com/vtomito/noedit.git
cd noedit
pip install -e .
noedit --version
noedit schema
```

---

## 한국어 소개 (NoEdit by vTomito)

**NoEdit**은 AI 에이전트(Claude Code, Codex 등)가 매번 파이썬과 FFmpeg 코드를 새로 짜지 않고 **`edit_spec.json` 파일 하나만으로** 토킹헤드와 브이로그 영상을 빠르고 안정적으로 조립할 수 있게 만든 오픈소스 편집 엔진입니다.

- **순수 조립 엔진**: LLM 호출이나 API 키 없이 `edit_spec.json`의 파라미터 그대로 컷, 오디오 마스터링, 카메라 확대, 자막 오버레이, 장면 분할 렌더, 부분 수정(`patch`)을 실행합니다.
- **비토미토(vTomito)**: 원본 영상을 바로 편집할 수 있는 구성안으로 정리해 주는 AI 영상 기획 플랫폼 [vtomito.com](https://vtomito.com)에서 만든 오픈소스 프로젝트입니다.
- **에이전트 스킬 설치**: `npx skills add vtomito/noedit`
- **바로 실행**: `uvx --from git+https://github.com/vtomito/noedit@v0.1.2 noedit schema`

## License

Copyright 2026 vTomito. Licensed under the [Apache License 2.0](LICENSE).
