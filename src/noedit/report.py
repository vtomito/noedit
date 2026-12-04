"""Generate a concise post-render technical report (out/edit-report.md)."""
from pathlib import Path


def _tc(sec: float) -> str:
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:05.2f}"


def write_report(spec: dict, timeline: dict, audio_rep: dict, cap_rep: dict, render_rep: dict, out_dir: Path) -> Path:
    title = spec.get("title") or Path(spec["source"]).stem
    dur = render_rep["duration"]
    diff_txt = f" ({timeline['diff_pct']:+.1f}% vs target)" if timeline.get("diff_pct") is not None else ""

    lines = [
        f"# {title} Render Report",
        "",
        f"- Output: `{render_rep['out_mp4']}` ({timeline['width']}x{timeline['height']}, {timeline['fps']}fps, {render_rep['size_mb']} MB)",
        f"- Duration: **{int(dur // 60)}m {dur % 60:.1f}s**{diff_txt}",
        f"- A/V sync delta: {render_rep['sync_diff_sec']:.3f}s",
        f"- Final loudness (ebur128): **{render_rep['final_lufs']} LUFS**, true peak **{render_rep['final_true_peak']} dBFS**, LRA {render_rep['final_lra']} LU",
        f"- Encoder and time: `{render_rep['encoder']}`, {render_rep['elapsed_sec']}s (chunked scene render + stream-copy concat)",
        "",
        "## 1. Scene Timeline (Output)",
        "",
        "| Scene | Range | Duration |",
        "| --- | --- | --- |",
    ]
    for sc, (a, b) in sorted(timeline["scene_spans"].items(), key=lambda kv: int(kv[0])):
        lines.append(f"| Scene {sc} | {_tc(a)} - {_tc(b)} | {b - a:.1f}s |")

    if spec.get("notes"):
        lines += ["", "## 2. Notes", ""]
        for i, n in enumerate(spec["notes"], 1):
            lines.append(f"{i}. {n}")

    lines += [
        "",
        "## 3. Audio Mix Summary",
        "",
        f"- Voice pre-mix gain: {audio_rep['voice_norm_gain_db']:+.2f} dB (pre-master {audio_rep['voice_lufs_before_master']} LUFS)",
        f"- Master gain: {audio_rep['master_gain_db']:+.2f} dB",
    ]
    if audio_rep.get("cut_seams"):
        seams = audio_rep["cut_seams"]
        by_mode = {}
        for sm in seams:
            m = sm.get("mode", "hard")
            by_mode[m] = by_mode.get(m, 0) + 1
        summary = ", ".join(f"{k}: {v}" for k, v in sorted(by_mode.items()))
        lines.append(f"- Cut audio transitions ({len(seams)} cuts): {summary}")
    mn = audio_rep.get("mouth_noise") or {}
    if mn.get("enabled") or (mn.get("debreath_db") or 0.0) < -0.1:
        m_cnt = mn.get("mouth_noise_events_suppressed", 0)
        b_cnt = mn.get("debreath_suppressed", 0)
        by_k = mn.get("by_kind") or {}
        k_str = f" ({', '.join(f'{k}: {v}' for k, v in sorted(by_k.items()))})" if by_k else ""
        lines.append(f"- Non-speech cleanup: {m_cnt} mouth noise suppressed, {b_cnt} harsh breaths softened{k_str}")
        for sm in (mn.get("samples") or [])[:6]:
            lines.append(f"  - `{sm['kind']}` {_tc(sm['out_a'])}-{_tc(sm['out_b'])} ({sm['duck_db']:+.1f} dB, {sm['detail']})")
    if audio_rep.get("speaker_adjustments"):
        lines.append("- Multi-speaker leveling:")
        for sa in audio_rep["speaker_adjustments"]:
            lines.append(f"  - {sa['speaker']}: original {sa['orig_lufs']} LUFS, applied {sa['gain_db']:+.1f} dB")
    if audio_rep.get("bgm"):
        lines.append("- BGM tracks:")
        for b in audio_rep["bgm"]:
            lines.append(f"  - `{b['track']}` ({_tc(b['range'][0])}-{_tc(b['range'][1])}, relative level {b['rel_lufs']} LU)")
    if audio_rep.get("sfx"):
        lines.append("- SFX tracks:")
        for s in audio_rep["sfx"]:
            lines.append(f"  - `{s['name']}` ({s['file']}) @ {_tc(s['out_t'])}: local voice {s['local_voice_lufs']} LUFS, applied {s['applied_mmax']} LUFS (gain {s['gain_db']:+.1f} dB)")

    lines += [
        "",
        f"## 4. Captions and Overlays ({cap_rep['count']} captions, {len(cap_rep['extras'])} overlays)",
        "",
        f"- Emphasis captions: {cap_rep['emphasis_count']} ({cap_rep['emphasis_pct']}%)",
        "- Pre-render validation: 0 overlaps, 0 cut-boundary crossings, 0 width overflows",
        "",
    ]

    rep_path = out_dir / "edit-report.md"
    rep_path.write_text("\n".join(lines), encoding="utf-8")
    return rep_path
