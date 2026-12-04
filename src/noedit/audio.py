"""Audio assembly and mastering engine: seam fades, pitch-preserving tempo, multi-speaker leveling, BGM ducking/crossfades, SFX relative calibration, and LUFS limiting."""
import array
import math
import os
import re
import subprocess
import wave
from pathlib import Path

from .timeline import load_transcript_events, src_to_out

SR = 48000


def _zeros_f32(n: int) -> array.array:
    buf = array.array("f")
    if n > 0:
        buf.frombytes(bytes(4 * n))
    return buf


def read_wav_stereo_f32(path: str):
    L = array.array("f")
    R = array.array("f")
    inv = 1.0 / 32768.0
    chunk_frames = SR * 2
    with wave.open(str(path), "rb") as wf:
        while True:
            raw = wf.readframes(chunk_frames)
            if not raw:
                break
            a = array.array("h")
            a.frombytes(raw)
            L.extend(x * inv for x in a[0::2])
            R.extend(x * inv for x in a[1::2])
    return L, R


def decode_audio_f32(path: str, work_dir: Path, dur_limit: float | None = None, atempo: float = 1.0, start_sec: float = 0.0):
    tmp = work_dir / f"_dec_{os.getpid()}_{abs(hash((path, start_sec, dur_limit, atempo)))}.wav"
    cmd = ["ffmpeg", "-loglevel", "error", "-y"]
    if start_sec > 0:
        cmd += ["-ss", f"{start_sec:.4f}"]
    cmd += ["-i", str(path)]
    if dur_limit is not None:
        cmd += ["-t", f"{dur_limit:.4f}"]
    if abs(atempo - 1.0) > 1e-3:
        # Pitch-preserving tempo adjustment via chained atempo filters (0.5-2.0)
        filters = []
        r = atempo
        while r > 2.0:
            filters.append("atempo=2.0")
            r /= 2.0
        while r < 0.5:
            filters.append("atempo=0.5")
            r /= 0.5
        filters.append(f"atempo={r:.4f}")
        cmd += ["-af", ",".join(filters)]
    cmd += ["-vn", "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", str(tmp)]
    subprocess.check_call(cmd)
    L, R = read_wav_stereo_f32(str(tmp))
    tmp.unlink(missing_ok=True)
    return L, R


def write_wav_stereo_f32(path: str, L, R):
    n = len(L)
    chunk = SR
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        for off in range(0, n, chunk):
            end = min(n, off + chunk)
            m = end - off
            out = array.array("h", [0] * (2 * m))
            for i in range(m):
                vl = L[off + i]
                vr = R[off + i]
                if vl > 1.0:
                    vl = 1.0
                elif vl < -1.0:
                    vl = -1.0
                if vr > 1.0:
                    vr = 1.0
                elif vr < -1.0:
                    vr = -1.0
                out[2 * i] = int(round(vl * 32767.0))
                out[2 * i + 1] = int(round(vr * 32767.0))
            wf.writeframes(out.tobytes())


def measure_audio(path: str) -> dict:
    pr = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true,volumedetect", "-f", "null", "-"],
        capture_output=True, text=True,
    ).stderr
    sum_p = pr.split("Summary:")[-1] if "Summary:" in pr else pr
    mi = re.search(r"I:\s*(-?[\d.]+)\s*LUFS", sum_p)
    mlra = re.search(r"LRA:\s*([\d.]+)\s*LU", sum_p)
    mtpk = re.search(r"Peak:\s*(-?[\d.]+)\s*dBFS", sum_p)
    mmax = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", pr)
    mom = [(float(t), float(m)) for t, m in re.findall(r"\bt:\s*([\d.]+)\s+TARGET:[^\n]*?\bM:\s*(-?[\d.]+)", pr)]
    return {
        "lufs": float(mi.group(1)) if mi else None,
        "lra": float(mlra.group(1)) if mlra else None,
        "true_peak": float(mtpk.group(1)) if mtpk else None,
        "peak": float(mmax.group(1)) if mmax else None,
        "mom": mom,
    }


def _loop_with_xfade(L, R, need_samp: int, xfade_sec: float = 2.0):
    if not L or len(L) >= need_samp:
        return L, R
    xf = min(int(xfade_sec * SR), len(L) // 4)
    oL, oR = array.array("f", L), array.array("f", R)
    while len(oL) < need_samp:
        start_at = max(0, len(oL) - xf)
        for k in range(xf):
            w = k / max(1, xf)
            oL[start_at + k] = oL[start_at + k] * (1.0 - w) + L[k] * w
            oR[start_at + k] = oR[start_at + k] * (1.0 - w) + R[k] * w
        oL.extend(L[xf:])
        oR.extend(R[xf:])
    return oL[:need_samp], oR[:need_samp]


def _apply_multi_speaker_leveling(vL, vR, voice_wav_path, timeline, words):
    """Balance loudness across multiple speakers when diarized word timestamps are available."""
    speakers = sorted({w["speaker"] for w in words})
    if len(speakers) < 2:
        return []
    vm = measure_audio(str(voice_wav_path))
    mom = vm["mom"]
    if not mom:
        return []

    # Map speaker activity spans onto the output timeline
    by_sp = {sp: [] for sp in speakers}
    for w in words:
        oa = src_to_out(timeline, w["start"])
        ob = src_to_out(timeline, w["end"])
        if oa is None or ob is None or ob <= oa:
            continue
        spans = by_sp[w["speaker"]]
        if spans and oa - spans[-1][1] <= 0.3:
            spans[-1] = (spans[-1][0], max(spans[-1][1], ob))
        else:
            spans.append((oa, ob))

    sp_lufs = {}
    for sp, spans in by_sp.items():
        if not spans:
            continue
        vals = []
        idx = 0
        for t, m in mom:
            if m <= -60.0:
                continue
            while idx < len(spans) and spans[idx][1] < t - 0.05:
                idx += 1
            if idx < len(spans) and spans[idx][0] - 0.05 <= t <= spans[idx][1] + 0.05:
                vals.append(m)
        if vals:
            sp_lufs[sp] = 10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in vals) / len(vals))

    if len(sp_lufs) < 2:
        return []
    loudest = max(sp_lufs.values())
    adjustments = []
    ramp = int(0.03 * SR)
    total_samp = len(vL)

    for sp, avg in sp_lufs.items():
        diff = loudest - avg
        if diff < 1.5:
            continue
        gain_db = min(10.0, diff - 1.0) if diff <= 11.0 else min(10.0, diff - 2.5)
        gain = 10.0 ** (gain_db / 20.0)
        for a, b in by_sp[sp]:
            i0 = max(0, int(a * SR))
            i1 = min(total_samp, int(b * SR))
            for i in range(i0, i1):
                w = 1.0
                if i - i0 < ramp:
                    w = (i - i0) / max(1, ramp)
                elif i1 - 1 - i < ramp:
                    w = (i1 - 1 - i) / max(1, ramp)
                g = 1.0 + w * (gain - 1.0)
                vL[i] *= g
                vR[i] *= g
        adjustments.append({"speaker": sp, "orig_lufs": round(avg, 1), "gain_db": round(gain_db, 1)})
    return adjustments


def _compute_cut_seams(segs: list[dict], acfg: dict, words: list[dict], fps: int, src_total_samp: int | None) -> list[dict]:
    """Compute per-boundary audio pre-roll (J-cut) and post-roll (L-cut) samples with optional word-overlap guarding."""
    seam_overlap_sec = max(0.0, float(acfg.get("seam_overlap_sec", 0.10)))
    half_seam_sec = seam_overlap_sec / 2.0
    default_j = max(0.0, float(acfg.get("j_cut_sec", 0.0)))
    default_l = max(0.0, float(acfg.get("l_cut_sec", 0.0)))
    scene_j = max(0.0, float(acfg.get("scene_j_cut_sec", 0.0)))
    scene_l = max(0.0, float(acfg.get("scene_l_cut_sec", 0.0)))
    word_guard = bool(acfg.get("overlap_word_guard", True))
    guard_margin = max(0.0, float(acfg.get("overlap_guard_margin_sec", 0.02)))
    src_dur = (src_total_samp / SR) if src_total_samp else None

    word_starts = sorted(w["start"] for w in words) if words else []
    word_ends = sorted(w["end"] for w in words) if words else []

    def _safe_pre_limit(src_a: float) -> float:
        lim = src_a
        if word_guard and word_ends:
            prev_end = None
            for we in word_ends:
                if we <= src_a + 0.02:
                    prev_end = we
                else:
                    break
            if prev_end is not None:
                lim = min(lim, max(0.0, src_a - prev_end - guard_margin))
        return max(0.0, lim)

    def _safe_post_limit(src_b: float) -> float:
        lim = (src_dur - src_b) if src_dur is not None else 10.0
        if word_guard and word_starts:
            next_start = None
            for ws in word_starts:
                if ws >= src_b - 0.02:
                    next_start = ws
                    break
            if next_start is not None:
                lim = min(lim, max(0.0, next_start - src_b - guard_margin))
        return max(0.0, lim)

    # boundaries[k] describes the cut between segs[k-1] and segs[k] for k in 1..len(segs)-1
    boundaries = []
    for k in range(1, len(segs)):
        prev_s = segs[k - 1]
        cur_s = segs[k]
        if cur_s["overlap_prev"] > 0:
            boundaries.append({"idx": k, "mode": "dissolve", "pre_sec": 0.0, "post_sec": 0.0, "half_sec": 0.0})
            continue

        is_scene_change = (cur_s["scene"] != prev_s["scene"])
        req_j = cur_s.get("j_cut_sec")
        if req_j is None:
            req_j = scene_j if (is_scene_change and scene_j > 0) else default_j
        req_l = prev_s.get("l_cut_sec")
        if req_l is None:
            req_l = scene_l if (is_scene_change and scene_l > 0) else default_l

        want_pre = max(half_seam_sec, max(0.0, float(req_j)))
        want_post = max(half_seam_sec, max(0.0, float(req_l)))

        prev_out_dur = (prev_s["out_fb"] - prev_s["out_fa"]) / fps
        cur_out_dur = (cur_s["out_fb"] - cur_s["out_fa"]) / fps
        max_pre_out = prev_out_dur * 0.45
        max_post_out = cur_out_dur * 0.45

        eff_pre = min(want_pre, max_pre_out, _safe_pre_limit(cur_s["src_a"]) / max(0.25, cur_s["speed"]))
        eff_post = min(want_post, max_post_out, _safe_post_limit(prev_s["src_b"]) / max(0.25, prev_s["speed"]))
        eff_half = min(half_seam_sec, max_pre_out, max_post_out)

        if eff_pre > half_seam_sec + 1e-3 and eff_post > half_seam_sec + 1e-3:
            mode = "jl_cut"
        elif eff_pre > half_seam_sec + 1e-3:
            mode = "j_cut"
        elif eff_post > half_seam_sec + 1e-3:
            mode = "l_cut"
        elif eff_pre > 1e-4 or eff_post > 1e-4:
            mode = "seam_overlap"
        else:
            mode = "hard"

        boundaries.append({
            "idx": k,
            "out_t": round(cur_s["out_a"], 3),
            "scene_change": is_scene_change,
            "mode": mode,
            "pre_sec": round(eff_pre, 4),
            "post_sec": round(eff_post, 4),
            "half_sec": round(eff_half, 4),
        })
    return boundaries


_MOUTH_EVENT_KEYWORDS = (
    "swallow", "gulp", "lip smack", "smack", "click", "mouth", "lick", "saliva", "tongue", "wet",
)
_PRESERVE_EVENT_KEYWORDS = (
    "laugh", "cough", "sigh", "chuckle", "giggle", "snicker", "applause", "cheer",
    "cry", "sob", "gasp", "hum", "sing", "whistle", "yawn", "sneeze",
)


def _merge_spans(spans: list[tuple[float, float]], tol: float = 1e-4) -> list[tuple[float, float]]:
    if not spans:
        return []
    ordered = sorted((min(a, b), max(a, b)) for a, b in spans if b > a)
    if not ordered:
        return []
    out = [ordered[0]]
    for a, b in ordered[1:]:
        if a <= out[-1][1] + tol:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _map_src_span_all(timeline: dict, sa: float, sb: float) -> list[tuple[float, float]]:
    """Map source interval [sa, sb] onto every overlapping output segment (handles repeated highlight/callback cuts)."""
    if sb <= sa:
        return []
    mapped = []
    for seg in timeline["segs"]:
        ca = max(sa, seg["src_a"])
        cb = min(sb, seg["src_b"])
        if cb <= ca + 1e-4:
            continue
        oa = seg["out_a"] + (ca - seg["src_a"]) / seg["speed"]
        ob = seg["out_a"] + (cb - seg["src_a"]) / seg["speed"]
        if ob > oa + 1e-4:
            mapped.append((oa, ob))
    return mapped


def _subtract_spans(base: list[tuple[float, float]], mask: list[tuple[float, float]], min_len: float = 0.025) -> list[tuple[float, float]]:
    if not base:
        return []
    merged_mask = _merge_spans(mask)
    if not merged_mask:
        return [(a, b) for a, b in base if b - a >= min_len]
    out = []
    for a, b in base:
        cur = a
        for ma, mb in merged_mask:
            if mb <= cur:
                continue
            if ma >= b:
                break
            if ma > cur and ma - cur >= min_len:
                out.append((cur, ma))
            cur = max(cur, mb)
        if b > cur and b - cur >= min_len:
            out.append((cur, b))
    return out


def _spans_overlap(a: float, b: float, spans: list[tuple[float, float]]) -> bool:
    for sa, sb in spans:
        if sb > a and sa < b:
            return True
    return False


def _percentile(vals: list[float], pct: float, default: float) -> float:
    if not vals:
        return default
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * pct))))
    return s[idx]


def _frame_rms_peak_db(arr: array.array, f_idx: int, hop: int) -> tuple[float, float]:
    i0 = f_idx * hop
    i1 = min(len(arr), i0 + hop)
    if i1 <= i0:
        return -96.0, -96.0
    acc = 0.0
    pk = 0
    for i in range(i0, i1):
        v = arr[i]
        av = -v if v < 0 else v
        if av > pk:
            pk = av
        acc += v * v
    inv = 1.0 / 32768.0
    rms = math.sqrt(acc / (i1 - i0)) * inv
    peak = pk * inv
    rms_db = 20.0 * math.log10(max(rms, 1e-6))
    peak_db = 20.0 * math.log10(max(peak, 1e-6))
    return rms_db, peak_db


def _is_periodic_voiced(raw: array.array, f0: int, f1: int, hop: int) -> bool:
    """Estimate pitch periodicity via normalized autocorrelation (60-320 Hz @ 16kHz) to protect un-transcribed voiced fillers."""
    mid = (f0 + f1) // 2
    half_win = min(640, max(320, ((f1 - f0 + 1) * hop) // 2))
    c0 = max(0, mid * hop - half_win)
    c1 = min(len(raw), c0 + half_win * 2)
    n = c1 - c0
    if n < 400:
        return False
    # Check lags 50..266 (~60-320 Hz at 16 kHz), strided for speed
    e0 = sum(raw[i] * raw[i] for i in range(c0, c1, 2))
    if e0 < 1e4:
        return False
    best = 0.0
    for lag in range(50, min(267, n // 2), 4):
        m = n - lag
        num = 0.0
        ea = 0.0
        eb = 0.0
        for j in range(0, m, 2):
            a = raw[c0 + j]
            b = raw[c0 + j + lag]
            num += a * b
            ea += a * a
            eb += b * b
        denom = math.sqrt(ea * eb)
        if denom > 1e-6:
            r = num / denom
            if r > best:
                best = r
                if best > 0.65:
                    return True
    return best > 0.62


def _group_frames(idxs: list[int], max_gap: int = 1) -> list[tuple[int, int]]:
    if not idxs:
        return []
    groups = []
    start = prev = idxs[0]
    for f in idxs[1:]:
        if f - prev <= max_gap + 1:
            prev = f
        else:
            groups.append((start, prev))
            start = prev = f
    groups.append((start, prev))
    return groups


def _apply_mouth_noise_and_debreath(
    vL: array.array,
    vR: array.array,
    voice_wav_path: Path,
    timeline: dict,
    words: list[dict],
    audio_events: list[dict],
    acfg: dict,
    work_dir: Path,
) -> dict:
    """Micro-duck lip clicks, swallows, and optionally harsh inhales strictly inside non-speech gaps."""
    enabled = bool(acfg.get("mouth_noise_cleanup", False))
    duck_db = max(-32.0, min(-12.0, float(acfg.get("mouth_noise_duck_db", -24.0))))
    debreath_db = max(-18.0, min(0.0, float(acfg.get("debreath_db", 0.0))))
    if not enabled and debreath_db >= -0.1:
        return {
            "enabled": False,
            "debreath_db": debreath_db,
            "mouth_noise_events_suppressed": 0,
            "debreath_suppressed": 0,
            "by_kind": {},
            "samples": [],
        }

    total_sec = timeline["total_sec"]
    total_samp = len(vL)

    # 1. Build absolute protection masks: words (+/-25ms), explicit protect_spans, and emotional audio_events
    protect_out: list[tuple[float, float]] = []
    for sp in acfg.get("protect_spans") or []:
        if isinstance(sp, (list, tuple)) and len(sp) == 2:
            protect_out.extend(_map_src_span_all(timeline, float(sp[0]), float(sp[1])))
    protect_out = _merge_spans(protect_out)

    word_out: list[tuple[float, float]] = []
    for w in words:
        word_out.extend(_map_src_span_all(timeline, max(0.0, w["start"] - 0.025), w["end"] + 0.025))
    word_out = _merge_spans(word_out)

    keep_ev_out: list[tuple[float, float]] = []
    confirmed_mouth_spans: list[tuple[float, float, str]] = []
    for ev in audio_events or []:
        low = str(ev.get("text") or "").lower()
        is_preserve = any(k in low for k in _PRESERVE_EVENT_KEYWORDS)
        is_mouth = (not is_preserve) and any(k in low for k in _MOUTH_EVENT_KEYWORDS)
        mapped = _map_src_span_all(timeline, float(ev["start"]), float(ev["end"]))
        if is_preserve:
            keep_ev_out.extend(mapped)
        elif is_mouth and enabled:
            for oa, ob in mapped:
                if _spans_overlap(oa, ob, protect_out):
                    continue
                # Trim strictly outside word masks
                for ca, cb in _subtract_spans([(oa, ob)], word_out, min_len=0.015):
                    confirmed_mouth_spans.append((ca, cb, ev.get("text") or "audio_event"))

    keep_ev_out = _merge_spans(keep_ev_out)
    blocked_out = _merge_spans(word_out + protect_out + keep_ev_out)
    gaps_out = _subtract_spans([(0.0, total_sec)], blocked_out, min_len=0.03)

    # Scheduled duck actions: list of dicts {a, b, gap_a, gap_b, duck_db, fade, kind, detail}
    actions: list[dict] = []

    def _find_owning_gap(t0: float, t1: float) -> tuple[float, float]:
        for ga, gb in gaps_out:
            if ga - 1e-3 <= t0 and t1 <= gb + 1e-3:
                return ga, gb
        # Fallback for confirmed transcript events that sit right inside a tiny non-word gap
        return t0, t1

    for oa, ob, ev_txt in confirmed_mouth_spans:
        ga, gb = _find_owning_gap(oa, ob)
        actions.append({
            "a": oa, "b": ob, "gap_a": ga, "gap_b": gb,
            "duck_db": duck_db, "fade": 0.020, "kind": "event_mouth", "detail": ev_txt,
        })

    # 2. Fast single-pass 3-band 16kHz extraction via FFmpeg for DSP detection strictly inside gaps_out
    if gaps_out:
        sr_a = 16000
        hop = 160  # 10ms frames
        pid = os.getpid()
        p_raw = work_dir / f"_dsp_raw_{pid}.s16"
        p_lo = work_dir / f"_dsp_lo_{pid}.s16"
        p_mid = work_dir / f"_dsp_mid_{pid}.s16"
        p_hi = work_dir / f"_dsp_hi_{pid}.s16"
        try:
            subprocess.run(
                [
                    "ffmpeg", "-loglevel", "error", "-y", "-i", str(voice_wav_path),
                    "-filter_complex",
                    (
                        f"[0:a]aresample={sr_a},pan=mono|c0=0.5*c0+0.5*c1,asplit=4[ar][al][am][ah];"
                        "[al]highpass=f=120,lowpass=f=600[blo];"
                        "[am]highpass=f=1000,lowpass=f=4500[bmid];"
                        "[ah]highpass=f=2500,lowpass=f=7800[bhi]"
                    ),
                    "-map", "[ar]", "-f", "s16le", "-acodec", "pcm_s16le", str(p_raw),
                    "-map", "[blo]", "-f", "s16le", "-acodec", "pcm_s16le", str(p_lo),
                    "-map", "[bmid]", "-f", "s16le", "-acodec", "pcm_s16le", str(p_mid),
                    "-map", "[bhi]", "-f", "s16le", "-acodec", "pcm_s16le", str(p_hi),
                ],
                check=True, capture_output=True, text=True,
            )
            raw_a = array.array("h"); raw_a.frombytes(p_raw.read_bytes())
            lo_a = array.array("h"); lo_a.frombytes(p_lo.read_bytes())
            mid_a = array.array("h"); mid_a.frombytes(p_mid.read_bytes())
            hi_a = array.array("h"); hi_a.frombytes(p_hi.read_bytes())
            n_fr = min(len(raw_a), len(lo_a), len(mid_a), len(hi_a)) // hop

            # Reference speech level from word frames
            speech_vals = []
            for wa, wb in word_out:
                f0 = max(0, int(wa * 100))
                f1 = min(n_fr, int(wb * 100))
                for f in range(f0, f1, 5):
                    rdb, _ = _frame_rms_peak_db(raw_a, f, hop)
                    if rdb > -50.0:
                        speech_vals.append(rdb)
            speech_rms_db = _percentile(speech_vals, 0.50, -24.0)

            # Analyze only frames inside non-speech gaps
            gap_frame_data: dict[int, tuple[float, float, float, float]] = {}
            lo_vals, mid_vals, hi_vals = [], [], []
            gap_fr_ranges: list[tuple[float, float, int, int]] = []
            for ga, gb in gaps_out:
                f0 = max(0, int(math.ceil(ga * 100.0)))
                f1 = min(n_fr, int(math.floor(gb * 100.0)))
                if f1 <= f0:
                    continue
                gap_fr_ranges.append((ga, gb, f0, f1))
                for f in range(f0, f1):
                    ldb, _ = _frame_rms_peak_db(lo_a, f, hop)
                    mdb, _ = _frame_rms_peak_db(mid_a, f, hop)
                    hdb, hpk = _frame_rms_peak_db(hi_a, f, hop)
                    gap_frame_data[f] = (ldb, mdb, hdb, hpk)
                    lo_vals.append(ldb)
                    mid_vals.append(mdb)
                    hi_vals.append(hdb)

            floor_lo = max(-72.0, min(-38.0, _percentile(lo_vals, 0.25, -58.0)))
            floor_mid = max(-72.0, min(-38.0, _percentile(mid_vals, 0.25, -58.0)))
            floor_hi = max(-74.0, min(-42.0, _percentile(hi_vals, 0.25, -62.0)))

            used_spans = [(ac["a"], ac["b"]) for ac in actions]

            for ga, gb, f0, f1 in gap_fr_ranges:
                # 2A. Swallow / gulp (100-380ms low-mid dominant dull thump + wet high component, non-periodic)
                # Run before click detector so a swallow's sharp onset is not fragmented into a tiny click
                if enabled:
                    sw_th = max(-48.0, floor_lo + 10.0)
                    sw_fs = [
                        f for f in range(f0, f1)
                        if gap_frame_data[f][0] >= sw_th and gap_frame_data[f][0] >= gap_frame_data[f][1]
                    ]
                    for g0, g1 in _group_frames(sw_fs, max_gap=2):
                        n_c = g1 - g0 + 1
                        if not (10 <= n_c <= 38):
                            continue
                        t0 = max(ga, g0 * 0.01)
                        t1 = min(gb, (g1 + 1) * 0.01)
                        if _spans_overlap(t0, t1, used_spans):
                            continue
                        wet_hi = max(
                            (gap_frame_data[nf][2] for nf in range(max(f0, g0 - 3), min(f1, g1 + 4))),
                            default=-96.0,
                        )
                        if wet_hi < max(-56.0, floor_hi + 6.0):
                            continue
                        if _is_periodic_voiced(raw_a, g0, g1, hop):
                            continue
                        peak_lo = max(gap_frame_data[f][0] for f in range(g0, g1 + 1))
                        used_spans.append((t0, t1))
                        actions.append({
                            "a": t0, "b": t1, "gap_a": ga, "gap_b": gb,
                            "duck_db": duck_db, "fade": 0.025, "kind": "dsp_swallow",
                            "detail": f"lo={peak_lo:.1f}dB",
                        })

                # 2B. Lip smack / click (short 10-90ms high-band impulse, high-dominant)
                if enabled:
                    click_th = max(-52.0, floor_hi + 12.0)
                    click_fs = [
                        f for f in range(f0, f1)
                        if gap_frame_data[f][2] >= click_th and gap_frame_data[f][2] >= gap_frame_data[f][0] + 3.0
                    ]
                    for g0, g1 in _group_frames(click_fs, max_gap=1):
                        n_c = g1 - g0 + 1
                        if not (1 <= n_c <= 9):
                            continue
                        peak_hi = max(gap_frame_data[f][2] for f in range(g0, g1 + 1))
                        max_crest = max(gap_frame_data[f][3] - gap_frame_data[f][2] for f in range(g0, g1 + 1))
                        # Check contrast against immediate neighbors inside gap
                        nbrs = [
                            gap_frame_data[nf][2]
                            for nf in (g0 - 3, g0 - 2, g1 + 2, g1 + 3)
                            if nf in gap_frame_data
                        ]
                        edge_contrast = (peak_hi - min(nbrs)) if nbrs else (peak_hi - floor_hi)
                        if edge_contrast < 6.0 and max_crest < 7.0:
                            continue
                        t0 = max(ga, g0 * 0.01 - 0.005)
                        t1 = min(gb, (g1 + 1) * 0.01 + 0.005)
                        if _spans_overlap(t0, t1, used_spans):
                            continue
                        used_spans.append((t0, t1))
                        actions.append({
                            "a": t0, "b": t1, "gap_a": ga, "gap_b": gb,
                            "duck_db": duck_db, "fade": 0.014, "kind": "dsp_click",
                            "detail": f"hi={peak_hi:.1f}dB",
                        })

                # 2C. Harsh inhale / debreath (140-550ms broadband 1-4.5kHz aperiodic breath)
                if debreath_db < -0.1:
                    br_th = max(-46.0, floor_mid + 10.0, speech_rms_db - 22.0)
                    br_fs = [
                        f for f in range(f0, f1)
                        if gap_frame_data[f][1] >= br_th and gap_frame_data[f][1] >= gap_frame_data[f][0] + 2.0
                    ]
                    for g0, g1 in _group_frames(br_fs, max_gap=2):
                        n_c = g1 - g0 + 1
                        if not (14 <= n_c <= 55):
                            continue
                        t0 = max(ga, g0 * 0.01)
                        t1 = min(gb, (g1 + 1) * 0.01)
                        if _spans_overlap(t0, t1, used_spans):
                            continue
                        if _is_periodic_voiced(raw_a, g0, g1, hop):
                            continue
                        peak_mid = max(gap_frame_data[f][1] for f in range(g0, g1 + 1))
                        used_spans.append((t0, t1))
                        actions.append({
                            "a": t0, "b": t1, "gap_a": ga, "gap_b": gb,
                            "duck_db": debreath_db, "fade": 0.030, "kind": "dsp_breath",
                            "detail": f"mid={peak_mid:.1f}dB",
                        })
        finally:
            for pf in (p_raw, p_lo, p_mid, p_hi):
                pf.unlink(missing_ok=True)

    # 3. Apply smooth raised-cosine micro-ducking envelope in-place on vL/vR, strictly clamped inside gaps
    by_gap: dict[tuple[float, float], list[dict]] = {}
    for ac in actions:
        by_gap.setdefault((ac["gap_a"], ac["gap_b"]), []).append(ac)

    for (ga, gb), g_actions in by_gap.items():
        gi0 = max(0, int(round(ga * SR)))
        gi1 = min(total_samp, int(round(gb * SR)))
        glen = gi1 - gi0
        if glen <= 0:
            continue
        env = array.array("f", [1.0]) * glen
        for ac in g_actions:
            gain_lin = 10.0 ** (ac["duck_db"] / 20.0)
            i_a = max(gi0, int(round(ac["a"] * SR)))
            i_b = min(gi1, int(round(ac["b"] * SR)))
            if i_b <= i_a:
                continue
            fade_n = int(round(ac["fade"] * SR))
            fi_start = max(gi0, i_a - fade_n)
            fo_end = min(gi1, i_b + fade_n)
            # Fade down
            dn = i_a - fi_start
            for k in range(dn):
                u = k / max(1, dn)
                g = gain_lin + (1.0 - gain_lin) * 0.5 * (1.0 + math.cos(math.pi * u))
                idx = (fi_start + k) - gi0
                if g < env[idx]:
                    env[idx] = g
            # Hold
            for i in range(i_a, i_b):
                idx = i - gi0
                if gain_lin < env[idx]:
                    env[idx] = gain_lin
            # Fade up
            un = fo_end - i_b
            for k in range(un):
                u = k / max(1, un)
                g = gain_lin + (1.0 - gain_lin) * 0.5 * (1.0 - math.cos(math.pi * u))
                idx = (i_b + k) - gi0
                if g < env[idx]:
                    env[idx] = g
        for k in range(glen):
            g = env[k]
            if g < 0.9999:
                vL[gi0 + k] *= g
                vR[gi0 + k] *= g

    actions.sort(key=lambda x: x["a"])
    by_kind: dict[str, int] = {}
    for ac in actions:
        by_kind[ac["kind"]] = by_kind.get(ac["kind"], 0) + 1
    n_breath = by_kind.get("dsp_breath", 0)
    n_mouth = len(actions) - n_breath
    samples = [
        {
            "kind": ac["kind"],
            "out_a": round(ac["a"], 3),
            "out_b": round(ac["b"], 3),
            "duck_db": round(ac["duck_db"], 1),
            "detail": ac["detail"],
        }
        for ac in actions[:15]
    ]
    return {
        "enabled": enabled,
        "debreath_db": debreath_db,
        "mouth_noise_events_suppressed": n_mouth,
        "debreath_suppressed": n_breath,
        "by_kind": by_kind,
        "samples": samples,
    }


def master_audio(spec: dict, timeline: dict, words: list[dict], work_dir: Path, audio_events: list[dict] | None = None) -> dict:
    """Assemble cut audio, balance speakers, mix BGM/SFX, and apply loudness normalization."""
    acfg = spec.get("audio") or {}
    fps = timeline["fps"]
    segs = timeline["segs"]
    total_frames = timeline["total_frames"]
    total_sec = timeline["total_sec"]
    total_samp = int(round(total_frames * SR / fps))
    seam_fade_n = int(float(acfg.get("seam_fade_sec", 0.03)) * SR)

    src_path = spec["source"]
    # Decode source audio once if any segment plays at 1.0x speed
    has_1x = any(abs(s["speed"] - 1.0) <= 1e-3 for s in segs)
    src_L = src_R = None
    if has_1x:
        src_L, src_R = decode_audio_f32(src_path, work_dir)

    boundaries = _compute_cut_seams(segs, acfg, words, fps, len(src_L) if src_L is not None else None)
    vL = _zeros_f32(total_samp)
    vR = _zeros_f32(total_samp)

    for seg in segs:
        idx = seg["idx"]
        oa = int(round(seg["out_fa"] * SR / fps))
        n_target = int(round((seg["out_fb"] - seg["out_fa"]) * SR / fps))

        prev_b = boundaries[idx - 1] if idx > 0 else None
        next_b = boundaries[idx] if idx < len(segs) - 1 else None

        pre_n = int(round(prev_b["pre_sec"] * SR)) if (prev_b and prev_b["mode"] != "dissolve") else 0
        post_n = int(round(next_b["post_sec"] * SR)) if (next_b and next_b["mode"] != "dissolve") else 0
        pre_n = min(pre_n, oa)
        post_n = min(post_n, max(0, total_samp - (oa + n_target)))

        if abs(seg["speed"] - 1.0) <= 1e-3:
            sa = int(round(seg["src_fa"] * SR / fps))
            src_start = max(0, sa - pre_n)
            actual_pre = sa - src_start
            src_end = min(len(src_L), sa + n_target + post_n)
            seg_L = src_L[src_start:src_end]
            seg_R = src_R[src_start:src_end]
        else:
            pre_src = (pre_n / SR) * seg["speed"]
            post_src = (post_n / SR) * seg["speed"]
            src_start_sec = max(0.0, seg["src_a"] - pre_src)
            actual_pre = int(round((seg["src_a"] - src_start_sec) / seg["speed"] * SR))
            dur_src = (seg["src_fb"] - seg["src_fa"]) / fps + (seg["src_a"] - src_start_sec) + post_src
            seg_L, seg_R = decode_audio_f32(src_path, work_dir, dur_limit=dur_src, atempo=seg["speed"], start_sec=src_start_sec)

        out_start = oa - actual_pre
        n = min(len(seg_L), total_samp - out_start)
        if n <= 0:
            continue

        # Equal-power fade-in / fade-out windows:
        # - Dissolve: fade across overlap_prev frames
        # - True seam / J-cut / L-cut: fade-in spans [C - pre, C + min(post_prev, half)],
        #   fade-out spans [C_next - min(pre_next, half), C_next + post]
        # - Legacy (seam_overlap_sec == 0) or first/last edge: short seam_fade_n
        if seg["overlap_prev"] > 0:
            in_fade = int(seg["overlap_prev"] * SR / fps)
            in_cos = True
        elif prev_b and (prev_b["pre_sec"] > 0 or prev_b["post_sec"] > 0):
            in_fade = actual_pre + int(round(min(prev_b["post_sec"], prev_b["half_sec"]) * SR))
            in_cos = True
        else:
            in_fade = seam_fade_n
            in_cos = False

        nxt = segs[idx + 1] if idx + 1 < len(segs) else None
        if nxt and nxt["overlap_prev"] > 0:
            out_fade = int(nxt["overlap_prev"] * SR / fps)
            out_cos = True
        elif next_b and (next_b["pre_sec"] > 0 or next_b["post_sec"] > 0):
            actual_post = max(0, n - actual_pre - n_target)
            out_fade = int(round(min(next_b["pre_sec"], next_b["half_sec"]) * SR)) + actual_post
            out_cos = True
        else:
            out_fade = seam_fade_n
            out_cos = False

        half_pi = math.pi * 0.5
        for i in range(n):
            g = 1.0
            if in_fade > 0 and i < in_fade:
                u = i / max(1, in_fade)
                g *= math.sin(u * half_pi) if in_cos else u
            if out_fade > 0 and i >= n - out_fade:
                u = (n - 1 - i) / max(1, out_fade)
                g *= math.sin(u * half_pi) if out_cos else u
            vL[out_start + i] += seg_L[i] * g
            vR[out_start + i] += seg_R[i] * g

    # Free full-source decoded audio immediately after assembling voice timeline
    src_L = src_R = None

    # Multi-speaker loudness leveling
    speaker_adj = []
    voice_tmp = work_dir / "_voice_tmp.wav"
    if acfg.get("multi_speaker", True) and len({w["speaker"] for w in words}) >= 2:
        write_wav_stereo_f32(str(voice_tmp), vL, vR)
        speaker_adj = _apply_multi_speaker_leveling(vL, vR, voice_tmp, timeline, words)

    # Pre-mix voice peak normalization
    target_voice_peak_db = float(acfg.get("voice_peak_db", -6.0))
    raw_peak = max(
        abs(min(vL, default=0.0)), abs(max(vL, default=0.0)),
        abs(min(vR, default=0.0)), abs(max(vR, default=0.0)),
        1e-9,
    )
    v_gain = (10.0 ** (target_voice_peak_db / 20.0)) / raw_peak
    v_gain_db = 20.0 * math.log10(v_gain)
    for i in range(total_samp):
        vL[i] *= v_gain
        vR[i] *= v_gain

    write_wav_stereo_f32(str(voice_tmp), vL, vR)

    # Optional non-speech mouth noise (lip click, swallow) and harsh breath micro-ducking
    if audio_events is None:
        audio_events = load_transcript_events(spec.get("transcript"))
    mouth_rep = _apply_mouth_noise_and_debreath(vL, vR, voice_tmp, timeline, words, audio_events, acfg, work_dir)
    if mouth_rep["mouth_noise_events_suppressed"] or mouth_rep["debreath_suppressed"]:
        write_wav_stereo_f32(str(voice_tmp), vL, vR)

    vm = measure_audio(str(voice_tmp))
    voice_lufs = vm["lufs"] if vm["lufs"] is not None else -26.0

    bgm_list = acfg.get("bgm") or []
    sfx_list = acfg.get("sfx") or []
    bgm_report = []

    if bgm_list:
        # Speech activity detection for BGM ducking
        step = SR // 10
        n_steps = (total_samp + step - 1) // step
        spoken = [False] * n_steps
        for k in range(n_steps):
            i0 = k * step
            i1 = min(total_samp, i0 + step)
            acc = 0.0
            for j in range(i0, i1, 4):
                acc += vL[j] * vL[j] + vR[j] * vR[j]
            rms = math.sqrt(acc / max(1, (i1 - i0) / 2) + 1e-12)
            if 20.0 * math.log10(rms) > -42.0:
                spoken[k] = True
        min_pause_steps = max(1, int(round(float(acfg.get("bgm_duck_min_pause_sec", 1.0)) * 10)))
        k = 0
        while k < n_steps:
            if not spoken[k]:
                j = k
                while j < n_steps and not spoken[j]:
                    j += 1
                if (j - k) < min_pause_steps:
                    for m in range(k, j):
                        spoken[m] = True
                k = j
            else:
                k += 1

        lift_db = float(acfg.get("bgm_duck_lift_db", 6.0))
        lift_lin = 10.0 ** (lift_db / 20.0)
        target_env = [1.0 if spoken[idx] else lift_lin for idx in range(n_steps)]
        smooth_env = [1.0] * n_steps
        cur_e = target_env[0]
        rel_steps = max(1.0, float(acfg.get("bgm_duck_release_ms", 800.0)) / 100.0)
        att_steps = max(1.0, float(acfg.get("bgm_duck_attack_ms", 600.0)) / 100.0)
        up_step = (lift_lin - 1.0) / rel_steps
        dn_step = (lift_lin - 1.0) / att_steps
        for idx in range(n_steps):
            tgt = target_env[idx]
            cur_e = min(tgt, cur_e + up_step) if tgt > cur_e else max(tgt, cur_e - dn_step)
            smooth_env[idx] = cur_e

        xf = float(acfg.get("bgm_xfade_sec", 1.5))
        fi_sec = float(acfg.get("bgm_fade_in_sec", 0.5))
        fo_sec = float(acfg.get("bgm_fade_out_sec", 1.5))
        spans_map = timeline["scene_spans"]

        # Resolve per-track [t_start, t_end]
        tracks = []
        for bi, b in enumerate(bgm_list):
            bpath = b["path"]
            if not Path(bpath).is_file():
                raise FileNotFoundError(f"BGM file not found: {bpath}")
            sc_range = b.get("scenes")
            if sc_range and len(sc_range) == 2:
                ta = spans_map[str(sc_range[0])][0]
                tb = spans_map[str(sc_range[1])][1]
            else:
                ta, tb = float(b.get("out_a", 0.0)), float(b.get("out_b", total_sec))
            off = float(b.get("offset_sec", 0.0))
            rel_lufs = float(b.get("rel_lufs", -18.0))
            need_dur = (tb - ta) + xf + 2.0
            tL, tR = decode_audio_f32(bpath, work_dir, dur_limit=need_dur + off)
            off_s = int(off * SR)
            if off_s < len(tL):
                tL, tR = tL[off_s:], tR[off_s:]
            tL, tR = _loop_with_xfade(tL, tR, int((tb - ta + xf + 1.0) * SR))
            bm = measure_audio(bpath)
            cur_lufs = bm["lufs"] if bm["lufs"] is not None else -15.0
            g = 10.0 ** ((voice_lufs + rel_lufs - cur_lufs) / 20.0)
            for ti in range(len(tL)):
                tL[ti] *= g
                tR[ti] *= g
            moods = []
            for md in b.get("mood_adjust") or []:
                msc = str(md["scene"])
                if msc in spans_map:
                    moods.append((spans_map[msc][0], spans_map[msc][1], float(md["db"])))
            tracks.append({"ta": ta, "tb": tb, "L": tL, "R": tR, "moods": moods, "first": bi == 0, "last": bi == len(bgm_list) - 1})
            bgm_report.append({
                "track": Path(bpath).name,
                "range": [round(ta, 2), round(tb, 2)],
                "orig_lufs": cur_lufs,
                "rel_lufs": rel_lufs,
                "mood_adjust": b.get("mood_adjust") or [],
            })

        # Mix BGM directly into vL/vR in-place to avoid allocating a second full-length buffer
        for i in range(total_samp):
            t = i / SR
            fk = t * 10.0
            k0 = min(n_steps - 1, int(fk))
            k1 = min(n_steps - 1, k0 + 1)
            duck = smooth_env[k0] * (1.0 - (fk - k0)) + smooth_env[k1] * (fk - k0)

            env_global = 1.0
            if fi_sec > 0 and t < fi_sec:
                env_global *= t / fi_sec
            if fo_sec > 0 and t > total_sec - fo_sec:
                env_global *= max(0.0, (total_sec - t) / fo_sec)

            sl = sr_v = 0.0
            for tr in tracks:
                a_ext = tr["ta"] if tr["first"] else tr["ta"] - xf / 2.0
                b_ext = tr["tb"] if tr["last"] else tr["tb"] + xf / 2.0
                if t < a_ext or t > b_ext:
                    continue
                w = 1.0
                if not tr["first"] and t < tr["ta"] + xf / 2.0:
                    w *= max(0.0, min(1.0, (t - a_ext) / max(0.05, xf)))
                if not tr["last"] and t > tr["tb"] - xf / 2.0:
                    w *= max(0.0, min(1.0, (b_ext - t) / max(0.05, xf)))
                for ma, mb, mdb in tr["moods"]:
                    if ma <= t <= mb:
                        r = min(1.0, (t - ma) / 0.8, (mb - t) / 0.8 if mb < total_sec - 0.1 else 1.0)
                        w *= 1.0 + r * (10.0 ** (mdb / 20.0) - 1.0)
                j = i - int(a_ext * SR)
                if 0 <= j < len(tr["L"]):
                    sl += tr["L"][j] * w
                    sr_v += tr["R"][j] * w

            vL[i] += sl * duck * env_global
            vR[i] += sr_v * duck * env_global
        tracks.clear()

    # SFX placement calibrated against local voice loudness (ebur128 momentary), mixed in-place
    sfx_report = []

    def local_voice_lufs(t_c):
        vals = [m for t, m in vm["mom"] if (t_c - 2.5 <= t <= t_c + 2.5) and m > -55.0]
        if not vals:
            return voice_lufs
        return 10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in vals) / len(vals))

    for sp in sfx_list:
        spath = sp["path"]
        if not Path(spath).is_file():
            raise FileNotFoundError(f"SFX file not found: {spath}")
        out_t = float(sp["out_t"]) if sp.get("out_t") is not None else src_to_out(timeline, float(sp["src_t"]))
        if out_t is None:
            continue
        sm = measure_audio(spath)
        mmax = max([m for _, m in sm["mom"] if m > -65.0], default=sm["lufs"] or -20.0)
        lv = local_voice_lufs(out_t)
        target_rel = float(sp.get("target_rel_lu", -6.0))
        peak_cap = float(sp.get("peak_cap_db", -3.0))
        gain_db = (lv + target_rel) - mmax
        if sm["peak"] is not None and sm["peak"] + gain_db > peak_cap:
            gain_db = peak_cap - sm["peak"]
        g = 10.0 ** (gain_db / 20.0)
        xL, xR = decode_audio_f32(spath, work_dir, dur_limit=sp.get("trim_sec"))
        fo = min(len(xL), int(0.2 * SR))
        for k in range(fo):
            fac = (fo - 1 - k) / max(1, fo)
            xL[len(xL) - fo + k] *= fac
            xR[len(xR) - fo + k] *= fac
        idx0 = int(round(out_t * SR))
        for k in range(len(xL)):
            if 0 <= idx0 + k < total_samp:
                vL[idx0 + k] += xL[k] * g
                vR[idx0 + k] += xR[k] * g
        sfx_report.append({
            "name": sp.get("name") or Path(spath).stem,
            "file": Path(spath).name,
            "out_t": round(out_t, 2),
            "local_voice_lufs": round(lv, 1),
            "orig_mmax": round(mmax, 1),
            "gain_db": round(gain_db, 1),
            "applied_mmax": round(mmax + gain_db, 1),
        })

    # Final mix and loudness limiting
    pre_wav = work_dir / "_premix.wav"
    if bgm_list or sfx_list:
        write_wav_stereo_f32(str(pre_wav), vL, vR)
        vL = vR = None
        pm = measure_audio(str(pre_wav))
        mix_src = pre_wav
    else:
        vL = vR = None
        pm = vm
        mix_src = voice_tmp
    target_master = float(acfg.get("master_lufs", -14.0))
    lim = float(acfg.get("master_peak_limit", 0.89))
    master_gain_db = target_master - (pm["lufs"] if pm["lufs"] is not None else -26.0)

    master_wav = work_dir / "master_audio.wav"
    subprocess.check_call([
        "ffmpeg", "-loglevel", "error", "-y", "-i", str(mix_src),
        "-af", f"volume={master_gain_db:.2f}dB,alimiter=limit={lim:.3f}:attack=5:release=50:level=false",
        "-ac", "2", "-ar", str(SR), "-c:a", "pcm_s16le", str(master_wav),
    ])
    mm = measure_audio(str(master_wav))

    # Post-master SFX loudness audit
    for sr_item in sfx_report:
        t0 = sr_item["out_t"]
        around = [m for t, m in mm["mom"] if (t0 - 2.5 <= t <= t0 + 2.5) and not (t0 - 0.1 <= t <= t0 + 0.6) and m > -55.0]
        at_sfx = [m for t, m in mm["mom"] if t0 <= t <= t0 + 0.6 and m > -55.0]
        avg_ar = 10.0 * math.log10(sum(10.0 ** (v / 10.0) for v in around) / len(around)) if around else target_master
        mx_s = max(at_sfx) if at_sfx else -99.0
        sr_item["post_local_avg"] = round(avg_ar, 1)
        sr_item["post_at_sfx_max"] = round(mx_s, 1)

    pre_wav.unlink(missing_ok=True)
    voice_tmp.unlink(missing_ok=True)

    return {
        "master_wav": str(master_wav),
        "voice_norm_gain_db": round(v_gain_db, 2),
        "voice_lufs_before_master": vm["lufs"],
        "speaker_adjustments": speaker_adj,
        "master_gain_db": round(master_gain_db, 2),
        "master_lufs": mm["lufs"],
        "master_true_peak": mm["true_peak"],
        "master_sample_peak": mm["peak"],
        "master_lra": mm["lra"],
        "lufs_ok": mm["lufs"] is not None and (target_master - 1.5 <= mm["lufs"] <= target_master + 1.5),
        "peak_ok": mm["true_peak"] is not None and mm["true_peak"] <= -1.0,
        "cut_seams": boundaries,
        "mouth_noise": mouth_rep,
        "mouth_noise_events_suppressed": mouth_rep["mouth_noise_events_suppressed"],
        "debreath_suppressed": mouth_rep["debreath_suppressed"],
        "bgm": bgm_report,
        "sfx": sfx_report,
    }
