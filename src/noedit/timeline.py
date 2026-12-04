"""Frame-accurate cut timeline calculation, source-to-output timestamp mapping, word-clip detection, and optional duration tolerance checks."""
import json
import subprocess
from pathlib import Path


def probe_video(path: str) -> dict:
    raw = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration,size",
            "-show_entries", "stream=codec_type,codec_name,width,height,avg_frame_rate,duration",
            "-of", "json", str(path),
        ],
        text=True,
    )
    info = json.loads(raw)
    v_st = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    a_st = next((s for s in info.get("streams", []) if s.get("codec_type") == "audio"), {})
    n, _, d = str(v_st.get("avg_frame_rate") or "30/1").partition("/")
    fps = round(float(n) / float(d or 1), 3) if float(d or 1) else 30.0
    return {
        "width": int(v_st.get("width") or 1920),
        "height": int(v_st.get("height") or 1080),
        "fps": fps,
        "duration": float(info.get("format", {}).get("duration") or 0.0),
        "size": int(info.get("format", {}).get("size") or 0),
        "video_duration": float(v_st.get("duration") or 0.0),
        "audio_duration": float(a_st.get("duration") or 0.0) if a_st else 0.0,
        "has_audio": bool(a_st),
    }


def load_transcript_words(path: str | None) -> list[dict]:
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    words = []
    for w in data.get("words") or []:
        wt = w.get("type", "word")
        if wt != "word" or w.get("start") is None or w.get("end") is None:
            continue
        spk = w.get("speaker") or w.get("speaker_id") or "speaker_0"
        words.append({
            "text": str(w.get("text") or ""),
            "start": float(w["start"]),
            "end": float(w["end"]),
            "speaker": str(spk),
        })
    return words


def load_transcript_events(path: str | None) -> list[dict]:
    """Load non-speech audio_event entries (e.g. swallowing, lip smacking, laughs) from transcript JSON."""
    if not path:
        return []
    p = Path(path)
    if not p.is_file():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    raw_items = list(data.get("words") or []) + list(data.get("audio_events") or [])
    events = []
    seen = set()
    for w in raw_items:
        if not isinstance(w, dict):
            continue
        is_explicit_ev = w.get("type") == "audio_event"
        is_from_ev_list = (w in (data.get("audio_events") or [])) and ("type" not in w)
        if not (is_explicit_ev or is_from_ev_list):
            continue
        if w.get("start") is None or w.get("end") is None:
            continue
        st, en = float(w["start"]), float(w["end"])
        txt = str(w.get("text") or "")
        key = (round(st, 3), round(en, 3), txt)
        if key in seen:
            continue
        seen.add(key)
        spk = w.get("speaker") or w.get("speaker_id") or "speaker_0"
        events.append({
            "text": txt,
            "start": st,
            "end": en,
            "speaker": str(spk),
        })
    return events


def build_timeline(spec: dict, vmeta: dict) -> dict:
    out_cfg = spec.get("output") or {}
    fps = int(round(float(out_cfg.get("fps") or 30)))
    width = int(out_cfg.get("width") or vmeta["width"])
    height = int(out_cfg.get("height") or vmeta["height"])

    segs = []
    acc_fr = 0
    for idx, c in enumerate(spec["cuts"]):
        sc = int(c.get("scene") or 1)
        src_a = float(c["src_a"])
        src_b = float(c["src_b"])
        speed = float(c.get("speed") or 1.0)
        fa = round(src_a * fps)
        fb = round(src_b * fps)
        n_src_fr = max(1, fb - fa)
        n_out_fr = max(1, round(n_src_fr / speed))
        is_dissolve = (idx > 0 and str(c.get("transition") or "cut").lower() == "dissolve")
        overlap_fr = round(float(c.get("dissolve_sec") or 0.4) * fps) if is_dissolve else 0
        overlap_fr = min(overlap_fr, n_out_fr // 2, (segs[-1]["out_fb"] - segs[-1]["out_fa"]) // 2) if is_dissolve else 0
        out_fa = acc_fr - overlap_fr
        out_fb = out_fa + n_out_fr
        segs.append({
            "idx": idx,
            "scene": sc,
            "src_fa": fa,
            "src_fb": fb,
            "src_a": round(fa / fps, 4),
            "src_b": round(fb / fps, 4),
            "speed": speed,
            "out_fa": out_fa,
            "out_fb": out_fb,
            "out_a": round(out_fa / fps, 4),
            "out_b": round(out_fb / fps, 4),
            "overlap_prev": overlap_fr,
            "j_cut_sec": float(c["j_cut_sec"]) if c.get("j_cut_sec") is not None else None,
            "l_cut_sec": float(c["l_cut_sec"]) if c.get("l_cut_sec") is not None else None,
        })
        acc_fr = out_fb

    total_frames = acc_fr
    total_sec = round(total_frames / fps, 4)

    scene_spans = {}
    for s in segs:
        key = str(s["scene"])
        if key not in scene_spans:
            scene_spans[key] = [s["out_a"], s["out_b"]]
        else:
            scene_spans[key][1] = s["out_b"]

    target_sec = spec.get("targetSec")
    diff_pct = None
    max_diff = float(spec.get("maxDiffPct") or 10.0)
    fence_ok = True
    if target_sec:
        target_sec = float(target_sec)
        diff_pct = round((total_sec - target_sec) / target_sec * 100.0, 2)
        fence_ok = abs(diff_pct) <= max_diff

    return {
        "fps": fps,
        "width": width,
        "height": height,
        "total_frames": total_frames,
        "total_sec": total_sec,
        "target_sec": target_sec,
        "diff_pct": diff_pct,
        "max_diff_pct": max_diff,
        "fence_ok": fence_ok,
        "segs": segs,
        "scene_spans": scene_spans,
    }


def segs_for_src(timeline: dict, t_src: float) -> list[dict]:
    """Return all output segments containing source timestamp t_src (handles repeated highlight/callback clips)."""
    return [seg for seg in timeline["segs"] if seg["src_a"] - 0.025 <= t_src <= seg["src_b"] + 0.025]


def seg_for_src(timeline: dict, t_src: float):
    matches = segs_for_src(timeline, t_src)
    return matches[0] if matches else None


def src_to_out(timeline: dict, t_src: float, seg: dict | None = None) -> float | None:
    s = seg if seg is not None else seg_for_src(timeline, t_src)
    if s is None:
        return None
    dt = max(0.0, min(t_src - s["src_a"], s["src_b"] - s["src_a"]))
    return round(s["out_a"] + dt / s["speed"], 3)


def check_word_clips(timeline: dict, words: list[dict]) -> list[dict]:
    """Detect words clipped across segment cut boundaries using transcript word timestamps."""
    clipped = []
    if not words:
        return clipped
    for seg in timeline["segs"]:
        a, b = seg["src_a"], seg["src_b"]
        for w in words:
            ws, we = w["start"], w["end"]
            if ws < a - 0.02 and we > a + 0.04:
                clipped.append({"side": "start", "seg": seg["idx"], "cut": a, "word": w["text"], "span": [ws, we]})
            if ws < b - 0.04 and we > b + 0.02:
                clipped.append({"side": "end", "seg": seg["idx"], "cut": b, "word": w["text"], "span": [ws, we]})
    return clipped
