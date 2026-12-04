"""FFmpeg camera motion, parallel scene-chunked rendering, preview still extraction, fast patching, and post-render audit."""
import concurrent.futures
import json
import platform
import subprocess
import time
from pathlib import Path

from .audio import measure_audio
from .timeline import probe_video


def detect_encoder(spec: dict) -> tuple[str, list[str]]:
    """Probe hardware encoders (VideoToolbox/NVENC) on 1 frame and fall back to libx264."""
    ocfg = spec.get("output") or {}
    crf = str(ocfg.get("crf", 18))
    bitrate = str(ocfg.get("bitrate", "10M"))
    candidates = []
    if platform.system() == "Darwin":
        candidates.append(("h264_videotoolbox", ["-c:v", "h264_videotoolbox", "-b:v", bitrate, "-maxrate", "14M", "-bufsize", "20M"]))
    else:
        candidates.append(("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p4", "-b:v", bitrate]))

    for name, args in candidates:
        p = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.04:r=30",
             "-frames:v", "1", *args, "-pix_fmt", "yuv420p", "-f", "null", "-"],
            capture_output=True, text=True,
        )
        if p.returncode == 0:
            return name, args
    return "libx264", ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf, "-profile:v", "high", "-level", "4.1"]


def _ease_expr(u: str, mode: str) -> str:
    """Return an FFmpeg zoompan easing expression mapping u in [0, 1] to [0, 1]."""
    m = str(mode or "smooth").lower().strip()
    if m == "linear":
        return f"({u})"
    if m in ("snap_in", "ease_out"):
        return f"(1-pow(1-({u}),3))"
    if m in ("snap_out", "ease_in"):
        return f"(pow(({u}),3))"
    if m == "punch":
        v = f"max(0,(({u})-0.25)/0.75)"
        return f"if(lte({u},0.25),1-pow(1-min(1,({u})*4),3),1-({v})*({v})*(3-2*({v})))"
    return f"(({u})*({u})*(3-2*({u})))"


def _zoom_map(spec: dict, timeline: dict) -> tuple[dict, dict]:
    W, H = timeline["width"], timeline["height"]
    cam = spec.get("camera") or {}
    hh_px = float(cam.get("handheld_px", 0.0))
    default_base = 1.04 if hh_px > 0.01 else 1.0
    base_scale = float(cam.get("base_scale", default_base))
    eye = cam.get("eye") or cam.get("anchor") or [W / 2.0, H * 0.40]
    max_scale = float(cam.get("max_scale", 1.5))
    zmap = {}
    default_crop_x = float(cam.get("crop_x", 0.5))
    for z in cam.get("zooms") or []:
        z0 = min(max_scale, float(z.get("z0", base_scale)))
        z1 = min(max_scale, float(z.get("z1", base_scale)))
        zmap[int(z["seg"])] = {
            "z0": z0,
            "z1": z1,
            "t0": float(z.get("t0", 0.0)),
            "t1": float(z.get("t1", 1.0)),
            "ease": str(z.get("ease") or "smooth").lower(),
            "eye": z.get("eye") or eye,
            "crop_x": float(z.get("crop_x", default_crop_x)),
            "desc": z.get("desc") or "",
        }

    # Optional micro punch-in alternation on consecutive hard jump-cuts (locked on eye)
    raw_punch = cam.get("jump_cut_punch", 0.0)
    if raw_punch is True:
        punch_mul = 1.07
    elif raw_punch in (False, None):
        punch_mul = 0.0
    else:
        punch_mul = float(raw_punch)
    punch_same_scene = bool(cam.get("jump_cut_punch_same_scene_only", True))
    seg_scales = {}
    eff_base = min(max_scale, base_scale)
    if punch_mul > 1.001:
        punched = False
        segs = timeline.get("segs") or []
        for i, s in enumerate(segs):
            idx = s["idx"]
            if i == 0 or idx in zmap or s.get("overlap_prev", 0) > 0:
                punched = False
                continue
            if punch_same_scene and s.get("scene") != segs[i - 1].get("scene"):
                punched = False
                continue
            punched = not punched
            if punched:
                seg_scales[idx] = min(max_scale, eff_base * punch_mul)

    meta = {
        "base_scale": eff_base,
        "seg_scales": seg_scales,
        "handheld_px": hh_px,
        "eye": eye,
        "max_scale": max_scale,
        "crop_x": default_crop_x,
        "video_height": int(cam["video_height"]) if cam.get("video_height") else None,
        "video_y": int(cam.get("video_y", 0)),
        "canvas_bg": str(cam.get("canvas_bg") or "#0E1014"),
    }
    return meta, zmap


def _seg_video_filter(seg: dict, cam_meta: dict, zmap: dict, timeline: dict, label_in: str, label_out: str) -> str:
    W, H, FPS = timeline["width"], timeline["height"], timeline["fps"]
    sa = seg["src_fa"] / FPS
    dur_src = (seg["src_fb"] - seg["src_fa"]) / FPS
    n_out_fr = seg["out_fb"] - seg["out_fa"]
    speed = seg["speed"]
    t_off = seg["out_a"]
    hh = cam_meta["handheld_px"]
    pts_expr = f"(PTS-STARTPTS)/{speed:.5f}" if abs(speed - 1.0) > 1e-3 else "PTS-STARTPTS"

    # Trim segment and normalize frame timestamps
    pre_chain = (
        f"[{label_in}]trim=start={sa:.6f}:duration={dur_src + 0.12:.6f},setpts={pts_expr},"
        f"fps={FPS},trim=start_frame=0:end_frame={n_out_fr},setpts=PTS-STARTPTS"
    )

    VH = cam_meta.get("video_height") or H
    VY = max(0, min(H - VH, cam_meta.get("video_y", 0))) if VH < H else 0
    BG = cam_meta.get("canvas_bg", "#0E1014")
    pad_tail = f",pad={W}:{H}:0:{VY}:color={BG}" if VH < H else ""

    # Cap oversampling working canvas at 4K long-edge (3840px) so 2K outputs stay fast and memory-safe
    ov = min(2.0, max(1.25, 3840.0 / max(W, VH)))
    ow = int(round(W * ov / 2)) * 2
    oh = int(round(VH * ov / 2)) * 2

    if seg["idx"] in zmap:
        z = zmap[seg["idx"]]
        z0, z1, t0, t1 = z["z0"], z["z1"], z["t0"], z["t1"]
        ex, ey = z["eye"]
        span = max(0.05, t1 - t0)
        u = f"min(1,max(0,(in/{FPS}-{t0:.3f})/{span:.3f}))"
        ease = _ease_expr(u, z.get("ease") or "smooth")
        z_expr = f"({z0:.4f}+({z1 - z0:.4f})*{ease})"
        ex2, ey2 = ex * (ow / W), ey * (oh / VH)
        if hh > 0.01:
            hh_x = f"({hh * ov:.1f}*sin(0.85*(in/{FPS}+{t_off:.2f}))+{hh * 0.45 * ov:.1f}*sin(1.65*(in/{FPS}+{t_off:.2f})+1.1))"
            hh_y = f"({hh * 0.8 * ov:.1f}*sin(0.70*(in/{FPS}+{t_off:.2f})+0.6)+{hh * 0.35 * ov:.1f}*sin(1.45*(in/{FPS}+{t_off:.2f})+2.3))"
        else:
            hh_x = hh_y = "0"
        x_expr = f"max(0,min(iw-iw/zoom,{ex2:.1f}-{ex2:.1f}/zoom+{hh_x}))"
        y_expr = f"max(0,min(ih-ih/zoom,{ey2:.1f}-{ey2:.1f}/zoom+{hh_y}))"
        cx_ratio = max(0.0, min(1.0, float(z.get("crop_x", 0.5))))
        return (
            f"{pre_chain},"
            f"scale={ow}:{oh}:force_original_aspect_ratio=increase:flags=bicubic,crop={ow}:{oh}:x='(iw-ow)*{cx_ratio:.4f}',"
            f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d=1:s={W}x{VH}:fps={FPS}{pad_tail},"
            f"setsar=1,setpts=PTS-STARTPTS[{label_out}]"
        )

    bs = cam_meta.get("seg_scales", {}).get(seg["idx"], cam_meta["base_scale"])
    ex, ey = cam_meta["eye"]
    cx_ratio = max(0.0, min(1.0, float(cam_meta.get("crop_x", 0.5))))
    if hh <= 0.01 and abs(bs - 1.0) <= 1e-3:
        return f"{pre_chain},scale={W}:{VH}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{VH}:x='(iw-ow)*{cx_ratio:.4f}'{pad_tail},setsar=1,setpts=PTS-STARTPTS[{label_out}]"

    sw = int(round(ow * bs / 2)) * 2
    sh = int(round(oh * bs / 2)) * 2
    cx0 = (sw - ow) * (ex / W)
    cy0 = (sh - oh) * (ey / VH)
    if hh > 0.01:
        hh_x = f"({hh * ov:.1f}*sin(0.85*(t+{t_off:.2f}))+{hh * 0.45 * ov:.1f}*sin(1.65*(t+{t_off:.2f})+1.1))"
        hh_y = f"({hh * 0.8 * ov:.1f}*sin(0.70*(t+{t_off:.2f})+0.6)+{hh * 0.35 * ov:.1f}*sin(1.45*(t+{t_off:.2f})+2.3))"
    else:
        hh_x = hh_y = "0"
    x_expr = f"max(0,min(iw-ow,{cx0:.1f}+{hh_x}))"
    y_expr = f"max(0,min(ih-oh,{cy0:.1f}+{hh_y}))"
    return (
        f"{pre_chain},"
        f"scale={sw}:{sh}:force_original_aspect_ratio=increase:flags=bicubic,crop={sw}:{sh}:x='(iw-ow)*{cx_ratio:.4f}',"
        f"crop={ow}:{oh}:x='{x_expr}':y='{y_expr}',"
        f"scale={W}:{VH}:flags=lanczos{pad_tail},setsar=1,setpts=PTS-STARTPTS[{label_out}]"
    )


def build_units(timeline: dict) -> list[dict]:
    """Group segments into render units by scene, merging adjacent scenes linked by cross-dissolves."""
    segs = timeline["segs"]
    groups = []
    for seg in segs:
        if not groups:
            groups.append([seg])
        elif seg["scene"] == groups[-1][-1]["scene"] or seg["overlap_prev"] > 0:
            groups[-1].append(seg)
        else:
            groups.append([seg])
    units = []
    for g in groups:
        scenes = []
        for s in g:
            if s["scene"] not in scenes:
                scenes.append(s["scene"])
        uid = "_".join(f"{sc:02d}" for sc in scenes)
        units.append({"id": uid, "scenes": scenes, "segs": g})
    return units


def render_unit(unit: dict, spec: dict, timeline: dict, caps: dict, cam_meta: dict, zmap: dict, enc_args: list[str], chunks_dir: Path) -> dict:
    uid = unit["id"]
    segs = unit["segs"]
    FPS = timeline["fps"]
    out_path = chunks_dir / f"unit_{uid}.mp4"
    unit_start = segs[0]["out_a"]
    unit_end = segs[-1]["out_b"]
    expected_frames = round((unit_end - unit_start) * FPS)

    ovrs = []
    for s in caps["subs"]:
        if s["b"] > unit_start + 0.01 and s["a"] < unit_end - 0.01:
            ovrs.append({
                "png": s["png"],
                "a": max(0.0, s["a"] - unit_start),
                "b": min(unit_end - unit_start, s["b"] - unit_start),
                "fade": 0.14 if s["style"] == "center_big" else 0.0,
            })
    for e in caps["extras"]:
        if e["b"] > unit_start + 0.01 and e["a"] < unit_end - 0.01:
            ovrs.append({
                "png": e["png"],
                "a": max(0.0, e["a"] - unit_start),
                "b": min(unit_end - unit_start, e["b"] - unit_start),
                "fade": float(e.get("fade", 0.0)),
            })

    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-i", str(spec["source"])]
    for ov in ovrs:
        if ov["fade"] > 0:
            cmd += ["-loop", "1", "-t", f"{unit_end - unit_start + 0.1:.3f}", "-i", ov["png"]]
        else:
            cmd += ["-i", ov["png"]]

    fc = []
    if len(segs) == 1:
        fc.append(_seg_video_filter(segs[0], cam_meta, zmap, timeline, "0:v", "base"))
    else:
        split_outs = "".join(f"[sp{i}]" for i in range(len(segs)))
        fc.append(f"[0:v]split={len(segs)}{split_outs}")
        for i, seg in enumerate(segs):
            fc.append(_seg_video_filter(seg, cam_meta, zmap, timeline, f"sp{i}", f"sg{i}"))

        # Join consecutive segments, applying xfade only at dissolve boundaries
        cur_lbl = "sg0"
        cur_frames = segs[0]["out_fb"] - segs[0]["out_fa"]
        # Concatenate hard-cut runs first, then xfade between runs
        runs = [[0]]
        for i in range(1, len(segs)):
            if segs[i]["overlap_prev"] > 0:
                runs.append([i])
            else:
                runs[-1].append(i)
        run_labels = []
        run_frames = []
        for ri, idxs in enumerate(runs):
            rlbl = f"rn{ri}"
            if len(idxs) == 1:
                fc.append(f"[sg{idxs[0]}]fps={FPS}[{rlbl}]")
            else:
                c_in = "".join(f"[sg{k}]" for k in idxs)
                fc.append(f"{c_in}concat=n={len(idxs)}:v=1:a=0,setpts=PTS-STARTPTS,fps={FPS}[{rlbl}]")
            run_labels.append(rlbl)
            run_frames.append(sum(segs[k]["out_fb"] - segs[k]["out_fa"] for k in idxs))

        cur_lbl = run_labels[0]
        cur_frames = run_frames[0]
        for ri in range(1, len(run_labels)):
            ov_fr = segs[runs[ri][0]]["overlap_prev"]
            off_sec = (cur_frames - ov_fr) / FPS
            xf_dur = ov_fr / FPS
            nxt_lbl = f"xf{ri}"
            fc.append(f"[{cur_lbl}][{run_labels[ri]}]xfade=transition=fade:duration={xf_dur:.4f}:offset={off_sec:.4f},setpts=PTS-STARTPTS,fps={FPS}[{nxt_lbl}]")
            cur_lbl = nxt_lbl
            cur_frames = cur_frames + run_frames[ri] - ov_fr
        fc.append(f"[{cur_lbl}]copy[base]")

    cur = "base"
    for idx, ov in enumerate(ovrs, 1):
        a, b, fd = ov["a"], ov["b"], ov["fade"]
        nxt = f"ov{idx}"
        if fd > 0:
            ov_lbl = f"fi{idx}"
            st_out = max(a, b - fd)
            fc.append(
                f"[{idx}:v]format=rgba,fade=t=in:st={a:.3f}:d={fd:.3f}:alpha=1,"
                f"fade=t=out:st={st_out:.3f}:d={fd:.3f}:alpha=1[{ov_lbl}]"
            )
            fc.append(f"[{cur}][{ov_lbl}]overlay=0:0:shortest=1:enable='between(t,{a:.3f},{b:.3f})'[{nxt}]")
        else:
            fc.append(f"[{cur}][{idx}:v]overlay=0:0:enable='between(t,{a:.3f},{b:.3f})'[{nxt}]")
        cur = nxt

    fc.append(f"[{cur}]trim=start_frame=0:end_frame={expected_frames},setpts=PTS-STARTPTS,format=yuv420p[vout]")
    fc_path = chunks_dir / f"fc_{uid}.txt"
    fc_path.write_text(";\n".join(fc), encoding="utf-8")

    t0 = time.time()
    cmd += [
        "-filter_complex_script", str(fc_path),
        "-map", "[vout]",
        "-an",
        *enc_args,
        "-r", str(FPS),
        "-g", str(FPS),
        "-video_track_timescale", str(FPS * 1000),
        "-pix_fmt", "yuv420p",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    nb = int(subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
         "-show_entries", "stream=nb_read_packets", "-of", "default=noprint_wrappers=1:nokey=1", str(out_path)],
        text=True,
    ).strip())
    return {"id": uid, "path": str(out_path), "frames": nb, "expected": expected_frames, "sec": round(time.time() - t0, 1), "overlays": len(ovrs)}


def extract_risk_stills(spec: dict, timeline: dict, caps: dict, work_dir: Path) -> list[str]:
    """Extract representative preview stills (auto-selected or spec-defined) before full rendering."""
    W, H = timeline["width"], timeline["height"]
    cam_meta, zmap = _zoom_map(spec, timeline)
    still_dir = work_dir / "stills"
    still_dir.mkdir(parents=True, exist_ok=True)
    segs = timeline["segs"]

    def out_to_src_and_zoom(out_t):
        for s in segs:
            if s["out_a"] - 1e-3 <= out_t <= s["out_b"] + 1e-3:
                dt = max(0.0, out_t - s["out_a"])
                src_t = s["src_a"] + dt * s["speed"]
                z = cam_meta["base_scale"]
                eye = cam_meta["eye"]
                if s["idx"] in zmap:
                    zm = zmap[s["idx"]]
                    u = max(0.0, min(1.0, (dt - zm["t0"]) / max(0.05, zm["t1"] - zm["t0"])))
                    z = zm["z0"] + (zm["z1"] - zm["z0"]) * (u * u * (3 - 2 * u))
                    eye = zm["eye"]
                return src_t, z, eye
        return segs[0]["src_a"], cam_meta["base_scale"], cam_meta["eye"]

    targets = []
    if spec.get("stills"):
        for st in spec["stills"]:
            targets.append((st["name"], float(st["out_t"])))
    else:
        # Auto-select representative moments: widest captions, emphasis, labels, overlays, ending
        picked_t = []

        def add_if_new(name, t):
            if all(abs(t - pt) > 1.2 for pt in picked_t):
                picked_t.append(t)
                targets.append((name, t))

        subs = caps["subs"]
        for rank, wid in enumerate(caps.get("top_widest", [])[:2], 1):
            s = subs[wid["idx"]]
            add_if_new(f"still_widest_{rank}.jpg", (s["a"] + s["b"]) / 2.0)
        for s in subs:
            if s["style"] in ("red", "center_big") and len(targets) < 6:
                add_if_new(f"still_{s['style']}_{s['scene']:02d}.jpg", (s["a"] + s["b"]) / 2.0)
        for s in subs:
            if s.get("label") and len(targets) < 7:
                add_if_new(f"still_label_{s['scene']:02d}.jpg", (s["a"] + s["b"]) / 2.0)
        for e in caps["extras"]:
            if len(targets) < 9:
                add_if_new(f"still_{e['kind']}_{e['id']}.jpg", (e["a"] + e["b"]) / 2.0)
        if subs and len(targets) < 9:
            add_if_new("still_ending.jpg", (subs[-1]["a"] + subs[-1]["b"]) / 2.0)
        targets = targets[:9]

    saved = []
    for fname, out_t in targets:
        src_t, zoom, eye = out_to_src_and_zoom(out_t)
        ovrs = [s["png"] for s in caps["subs"] if s["a"] <= out_t <= s["b"]] + [e["png"] for e in caps["extras"] if e["a"] <= out_t <= e["b"]]
        cw = int(round(W / zoom / 2)) * 2
        ch = int(round(H / zoom / 2)) * 2
        cx = max(0, min(W - cw, int(round(eye[0] - eye[0] / zoom))))
        cy = max(0, min(H - ch, int(round(eye[1] - eye[1] / zoom))))
        out_jpg = still_dir / fname
        cmd = ["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{src_t:.3f}", "-i", str(spec["source"])]
        for p in ovrs:
            cmd += ["-i", p]
        fc = [f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase:flags=bicubic,crop={W}:{H},crop={cw}:{ch}:{cx}:{cy},scale={W}:{H}:flags=lanczos[v0]"]
        cur = "v0"
        for idx, _ in enumerate(ovrs, 1):
            nxt = f"v{idx}"
            fc.append(f"[{cur}][{idx}:v]overlay=0:0:format=auto[{nxt}]")
            cur = nxt
        cmd += ["-filter_complex", ";".join(fc), "-map", f"[{cur}]", "-frames:v", "1", "-q:v", "2", str(out_jpg)]
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        saved.append(str(out_jpg))
    return saved


def mux_chunks(units: list[dict], chunks_dir: Path, master_wav: str, out_mp4: Path, copy_audio_from: str | None = None):
    concat_txt = chunks_dir / "concat.txt"
    with open(concat_txt, "w", encoding="utf-8") as f:
        for u in units:
            p = chunks_dir / f"unit_{u['id']}.mp4"
            f.write(f"file '{p}'\n")
    if copy_audio_from:
        cmd = [
            "ffmpeg", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(copy_audio_from),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "copy",
            "-shortest", "-movflags", "+faststart", str(out_mp4),
        ]
    else:
        cmd = [
            "ffmpeg", "-loglevel", "error", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-i", str(master_wav),
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
            "-shortest", "-movflags", "+faststart", str(out_mp4),
        ]
    subprocess.run(cmd, check=True, capture_output=True, text=True)


def render_all(spec: dict, timeline: dict, caps: dict, master_wav: str, work_dir: Path, out_mp4: Path, only_scenes: set[int] | None = None) -> dict:
    chunks_dir = work_dir / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    cam_meta, zmap = _zoom_map(spec, timeline)
    enc_name, enc_args = detect_encoder(spec)
    units = build_units(timeline)
    workers = int((spec.get("output") or {}).get("workers", 3))

    to_render = [u for u in units if (only_scenes is None or any(sc in only_scenes for sc in u["scenes"]))]
    t0 = time.time()
    unit_results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(render_unit, u, spec, timeline, caps, cam_meta, zmap, enc_args, chunks_dir): u["id"] for u in to_render}
        for fut in concurrent.futures.as_completed(futs):
            res = fut.result()
            unit_results[res["id"]] = res

    # In patch mode, reuse existing audio stream if master_wav was not regenerated
    tmp_out = out_mp4.with_suffix(".tmp.mp4") if (only_scenes and out_mp4.is_file()) else out_mp4
    copy_from = str(out_mp4) if (only_scenes and out_mp4.is_file() and not Path(master_wav).is_file()) else None
    mux_chunks(units, chunks_dir, master_wav, tmp_out, copy_audio_from=copy_from)
    if tmp_out != out_mp4:
        tmp_out.replace(out_mp4)

    # Post-render A/V sync and loudness audit
    meta = probe_video(str(out_mp4))
    am = measure_audio(str(out_mp4))
    sync_diff = round(abs(meta["video_duration"] - meta["audio_duration"]), 4)
    return {
        "encoder": enc_name,
        "elapsed_sec": round(time.time() - t0, 1),
        "rendered_units": [unit_results[u["id"]] for u in to_render],
        "out_mp4": str(out_mp4),
        "duration": round(meta["duration"], 3),
        "size_mb": round(meta["size"] / (1024 * 1024), 2),
        "sync_diff_sec": sync_diff,
        "final_lufs": am["lufs"],
        "final_true_peak": am["true_peak"],
        "final_sample_peak": am["peak"],
        "final_lra": am["lra"],
    }


def patch_audio_only(out_mp4: Path, master_wav: str) -> dict:
    """Replace only the audio track without re-encoding video (-c:v copy)."""
    if not out_mp4.is_file():
        raise FileNotFoundError(f"Existing rendered MP4 not found: {out_mp4}")
    tmp = out_mp4.with_suffix(".audio_patch.mp4")
    t0 = time.time()
    subprocess.check_call([
        "ffmpeg", "-loglevel", "error", "-y",
        "-i", str(out_mp4), "-i", str(master_wav),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
        "-shortest", "-movflags", "+faststart", str(tmp),
    ])
    tmp.replace(out_mp4)
    meta = probe_video(str(out_mp4))
    am = measure_audio(str(out_mp4))
    return {
        "mode": "audio_only",
        "elapsed_sec": round(time.time() - t0, 1),
        "out_mp4": str(out_mp4),
        "duration": round(meta["duration"], 3),
        "sync_diff_sec": round(abs(meta["video_duration"] - meta["audio_duration"]), 4),
        "final_lufs": am["lufs"],
        "final_true_peak": am["true_peak"],
    }
