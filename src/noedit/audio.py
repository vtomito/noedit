"""Audio assembly and mastering engine: seam fades, pitch-preserving tempo, multi-speaker leveling, BGM ducking/crossfades, SFX relative calibration, and LUFS limiting."""
import array
import math
import os
import re
import subprocess
import wave
from pathlib import Path

from .timeline import src_to_out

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


def master_audio(spec: dict, timeline: dict, words: list[dict], work_dir: Path) -> dict:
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

    vL = _zeros_f32(total_samp)
    vR = _zeros_f32(total_samp)

    for seg in segs:
        oa = int(round(seg["out_fa"] * SR / fps))
        n_target = int(round((seg["out_fb"] - seg["out_fa"]) * SR / fps))
        if abs(seg["speed"] - 1.0) <= 1e-3:
            sa = int(round(seg["src_fa"] * SR / fps))
            seg_L = src_L[sa: sa + n_target]
            seg_R = src_R[sa: sa + n_target]
        else:
            dur_src = (seg["src_fb"] - seg["src_fa"]) / fps
            seg_L, seg_R = decode_audio_f32(src_path, work_dir, dur_limit=dur_src, atempo=seg["speed"], start_sec=seg["src_a"])
        n = min(len(seg_L), n_target, total_samp - oa)
        in_fade = int(seg["overlap_prev"] * SR / fps) if seg["overlap_prev"] > 0 else seam_fade_n
        nxt = segs[seg["idx"] + 1] if seg["idx"] + 1 < len(segs) else None
        out_fade = int(nxt["overlap_prev"] * SR / fps) if (nxt and nxt["overlap_prev"] > 0) else seam_fade_n
        for i in range(n):
            g = 1.0
            if i < in_fade:
                g *= i / max(1, in_fade)
            if i >= n - out_fade:
                g *= (n - 1 - i) / max(1, out_fade)
            vL[oa + i] += seg_L[i] * g
            vR[oa + i] += seg_R[i] * g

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
        "bgm": bgm_report,
        "sfx": sfx_report,
    }
