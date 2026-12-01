"""NoEdit CLI entrypoint: schema, preview, render, patch."""
import argparse
import json
from pathlib import Path

from . import __version__
from .audio import master_audio
from .captions import build_and_check_captions
from .render import extract_risk_stills, patch_audio_only, render_all
from .report import write_report
from .schema import CAPABILITIES, SPEC_SCHEMA, validate_spec
from .timeline import build_timeline, check_word_clips, load_transcript_words, probe_video


def _load_spec(path: str) -> tuple[dict, Path, Path, Path]:
    p = Path(path).resolve()
    spec = json.loads(p.read_text(encoding="utf-8"))
    errs = validate_spec(spec)
    if errs:
        raise SystemExit("Spec validation failed:\n- " + "\n- ".join(errs))
    out_dir = Path(spec.get("outDir") or (p.parent / "out")).resolve()
    work_dir = out_dir / "work"
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = out_dir / (spec.get("outName") or "edited.mp4")
    return spec, out_dir, work_dir, out_mp4


def cmd_schema(_args):
    print(json.dumps({"capabilities": CAPABILITIES, "specSchema": SPEC_SCHEMA}, ensure_ascii=False, indent=2))


def cmd_preview(args):
    spec, out_dir, work_dir, _ = _load_spec(args.spec)
    vmeta = probe_video(spec["source"])
    tl = build_timeline(spec, vmeta)
    words = load_transcript_words(spec.get("transcript"))
    clips = check_word_clips(tl, words)

    if not tl["fence_ok"]:
        raise SystemExit(
            f"Duration tolerance exceeded (+/-{tl['max_diff_pct']}%): "
            f"actual {tl['total_sec']}s vs target {tl['target_sec']}s ({tl['diff_pct']:+.1f}%)"
        )
    if clips and not args.allow_word_clips:
        raise SystemExit("Word clipping detected at cut boundaries:\n" + json.dumps(clips[:10], ensure_ascii=False, indent=2))

    audio_rep = master_audio(spec, tl, words, work_dir)
    cap_rep = build_and_check_captions(spec, tl, work_dir)
    if cap_rep["errors"]:
        raise SystemExit("Caption validation failed:\n- " + "\n- ".join(cap_rep["errors"]))

    stills = extract_risk_stills(spec, tl, cap_rep, work_dir)

    state = {"timeline": tl, "audio": audio_rep, "captions": cap_rep, "stills": stills, "word_clips": clips}
    (work_dir / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "ok": True,
        "duration_sec": tl["total_sec"],
        "diff_pct": tl["diff_pct"],
        "word_clips": len(clips),
        "audio": {
            "lufs": audio_rep["master_lufs"],
            "true_peak": audio_rep["master_true_peak"],
            "lra": audio_rep["master_lra"],
            "lufs_ok": audio_rep["lufs_ok"],
            "peak_ok": audio_rep["peak_ok"],
            "sfx": audio_rep["sfx"],
        },
        "captions": {
            "count": cap_rep["count"],
            "emphasis_pct": cap_rep["emphasis_pct"],
            "warnings": cap_rep["warnings"],
            "top_widest": cap_rep["top_widest"][:3],
        },
        "stills": stills,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_render(args):
    spec, out_dir, work_dir, out_mp4 = _load_spec(args.spec)
    state_path = work_dir / "state.json"
    if not args.reuse_preview or not state_path.is_file():
        vmeta = probe_video(spec["source"])
        tl = build_timeline(spec, vmeta)
        words = load_transcript_words(spec.get("transcript"))
        clips = check_word_clips(tl, words)
        if not tl["fence_ok"]:
            raise SystemExit(f"Duration tolerance exceeded: {tl['diff_pct']:+.1f}%")
        if clips and not args.allow_word_clips:
            raise SystemExit("Word clipping detected at cut boundaries. Run `noedit preview` to inspect.")
        audio_rep = master_audio(spec, tl, words, work_dir)
        cap_rep = build_and_check_captions(spec, tl, work_dir)
        if cap_rep["errors"]:
            raise SystemExit("Caption validation failed:\n- " + "\n- ".join(cap_rep["errors"]))
        (work_dir / "state.json").write_text(
            json.dumps({"timeline": tl, "audio": audio_rep, "captions": cap_rep}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    else:
        st = json.loads(state_path.read_text(encoding="utf-8"))
        tl, audio_rep, cap_rep = st["timeline"], st["audio"], st["captions"]

    render_rep = render_all(spec, tl, cap_rep, audio_rep["master_wav"], work_dir, out_mp4)
    rep_path = write_report(spec, tl, audio_rep, cap_rep, render_rep, out_dir)
    print(json.dumps({"ok": True, "render": render_rep, "report": str(rep_path)}, ensure_ascii=False, indent=2))


def cmd_patch(args):
    spec, out_dir, work_dir, out_mp4 = _load_spec(args.spec)
    vmeta = probe_video(spec["source"])
    tl = build_timeline(spec, vmeta)
    words = load_transcript_words(spec.get("transcript"))

    if args.audio_only:
        audio_rep = master_audio(spec, tl, words, work_dir)
        res = patch_audio_only(out_mp4, audio_rep["master_wav"])
        print(json.dumps({"ok": True, "patch": res}, ensure_ascii=False, indent=2))
        return

    if not args.scene:
        raise SystemExit("Specify --audio-only or --scene (for example, --scene 4 or --scene 4,5).")
    only_scenes = {int(x.strip()) for x in args.scene.split(",") if x.strip()}
    cap_rep = build_and_check_captions(spec, tl, work_dir)
    if cap_rep["errors"]:
        raise SystemExit("Caption validation failed:\n- " + "\n- ".join(cap_rep["errors"]))

    master_wav = str(work_dir / "master_audio.wav")
    if args.remaster_audio or not Path(master_wav).is_file():
        audio_rep = master_audio(spec, tl, words, work_dir)
        master_wav = audio_rep["master_wav"]
    else:
        st = json.loads((work_dir / "state.json").read_text(encoding="utf-8")) if (work_dir / "state.json").is_file() else {}
        audio_rep = st.get("audio") or {"master_wav": master_wav, "voice_norm_gain_db": 0, "voice_lufs_before_master": None, "master_gain_db": 0, "bgm": [], "sfx": []}

    render_rep = render_all(spec, tl, cap_rep, master_wav, work_dir, out_mp4, only_scenes=only_scenes)
    rep_path = write_report(spec, tl, audio_rep, cap_rep, render_rep, out_dir)
    print(json.dumps({"ok": True, "patched_scenes": sorted(only_scenes), "render": render_rep, "report": str(rep_path)}, ensure_ascii=False, indent=2))


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="noedit",
        description="NoEdit by vTomito: open-source FFmpeg + Pillow video assembly engine for AI agents",
    )
    ap.add_argument("--version", action="version", version=f"noedit {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_sc = sub.add_parser("schema", help="Print supported capabilities and edit_spec.json schema")
    p_sc.set_defaults(func=cmd_schema)

    p_pr = sub.add_parser("preview", help="Run cut checks, audio mastering, caption QA, and preview still extraction")
    p_pr.add_argument("spec", help="Path to edit_spec.json")
    p_pr.add_argument("--allow-word-clips", action="store_true", help="Do not fail when a cut boundary clips a transcript word")
    p_pr.set_defaults(func=cmd_preview)

    p_rd = sub.add_parser("render", help="Render scenes in parallel, concat losslessly, audit output, and write edit-report.md")
    p_rd.add_argument("spec", help="Path to edit_spec.json")
    p_rd.add_argument("--reuse-preview", action="store_true", help="Reuse audio and caption artifacts from the latest preview run")
    p_rd.add_argument("--allow-word-clips", action="store_true", help="Do not fail when a cut boundary clips a transcript word")
    p_rd.set_defaults(func=cmd_render)

    p_pt = sub.add_parser("patch", help="Re-render only selected scenes or swap audio without video re-encoding")
    p_pt.add_argument("spec", help="Path to edit_spec.json")
    p_pt.add_argument("--scene", help="Comma-separated scene numbers to re-render (e.g. 4 or 4,5)")
    p_pt.add_argument("--audio-only", action="store_true", help="Replace audio track only (-c:v copy)")
    p_pt.add_argument("--remaster-audio", action="store_true", help="Also remaster audio when patching scenes")
    p_pt.set_defaults(func=cmd_patch)

    args = ap.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
