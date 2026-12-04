"""Declarative edit_spec.json schema, capabilities manifest, and input validation."""
from . import __version__

CAPABILITIES = {
    "engine": "noedit",
    "by": "vTomito",
    "version": __version__,
    "commands": ["schema", "preview", "render", "patch"],
    "features": {
        "cuts": ["frame_accurate_trim", "speed_preserve_pitch", "cross_dissolve", "j_cut_l_cut", "word_clip_check", "duration_tolerance_check"],
        "audio": ["true_seam_overlap", "j_cut_l_cut_word_guard", "mouth_noise_cleanup", "debreath_micro_ducking", "multi_speaker_leveling", "voice_peak_norm", "bgm_segments_xfade_ducking", "sfx_ebur128_relative", "master_lufs_limiter"],
        "camera": ["anchor_zoom", "oversampled_smooth_zoom", "snap_punch_zoom_easing", "jump_cut_punch", "handheld_motion", "vertical_crop_x_letterbox", "max_scale_guard"],
        "captions": ["normal", "bold", "red", "center_big", "speaker_colors", "visual_lead", "multi_cut_src_mapping", "top_label", "headline", "emotion", "quote_card", "editorial_card", "chapter_title", "repeat_counter", "stretch", "typing", "enumerate"],
        "qa": ["overlap_check", "cut_boundary_check", "width_guard", "smart_period_check", "ban_chars_check", "preview_stills", "post_render_sync_lufs"],
        "render": ["chunked_scene_parallel", "hw_accel_auto_fallback", "concat_stream_copy", "patch_scene", "patch_audio_only"],
    },
}

SPEC_SCHEMA = {
    "version": "1.0",
    "description": "NoEdit declarative assembly spec (edit_spec.json). Timestamps accept source seconds (src_a, src_b, src_t) or output seconds (out_a, out_b, out_t); source seconds are recommended.",
    "fields": {
        "title": "Optional project title for the render report",
        "source": "Path to the source video file (required)",
        "transcript": "Optional word-level transcript JSON path with a `words` array ({text, start, end, speaker})",
        "outDir": "Output directory path (default: ./out)",
        "outName": "Final MP4 filename (default: edited.mp4)",
        "targetSec": "Optional target duration in seconds for tolerance checking",
        "maxDiffPct": "Allowed duration tolerance percentage when targetSec is set (default: 10.0)",
        "output": {
            "width": "Output width in px (default: source width)",
            "height": "Output height in px (default: source height)",
            "fps": "Output frame rate (default: 30)",
            "crf": "libx264 quality factor when software fallback is used (default: 18)",
            "bitrate": "Hardware encoder target bitrate (default: 10M)",
            "workers": "Parallel scene render worker count (default: 3)",
        },
        "fonts": {
            "main": "Path to regular font file (auto-detected if omitted)",
            "medium": "Path to medium weight font file (optional)",
            "bold": "Path to bold font file (optional)",
            "hand": "Path to display/handwriting font file (optional)",
        },
        "cuts": [
            {
                "scene": "Scene number (integer, starting at 1)",
                "src_a": "Source start time in seconds (float)",
                "src_b": "Source end time in seconds (float)",
                "speed": "Playback speed multiplier (optional, default: 1.0)",
                "transition": "Transition from previous segment: 'cut' (default) or 'dissolve'",
                "dissolve_sec": "Cross-dissolve duration in seconds (default: 0.4)",
                "j_cut_sec": "Optional incoming audio pre-roll before visual cut in seconds (0s video duration change)",
                "l_cut_sec": "Optional outgoing audio post-roll after visual cut in seconds (0s video duration change)",
            }
        ],
        "audio": {
            "seam_overlap_sec": "True equal-power audio crossfade overlap across every hard cut in seconds (default: 0.10; set 0 for legacy fade-to-zero)",
            "seam_fade_sec": "Edge fade duration for first/last cut or when seam_overlap_sec is 0 (default: 0.03)",
            "j_cut_sec": "Optional default J-cut audio pre-roll on hard cuts in seconds (default: 0.0)",
            "l_cut_sec": "Optional default L-cut audio post-roll on hard cuts in seconds (default: 0.0)",
            "scene_j_cut_sec": "Optional automatic J-cut audio pre-roll at scene changes in seconds (default: 0.0)",
            "scene_l_cut_sec": "Optional automatic L-cut audio post-roll at scene changes in seconds (default: 0.0)",
            "overlap_word_guard": "Clamp audio seam/J/L-cut extensions against transcript word boundaries to prevent bleeding discarded speech (default: true)",
            "overlap_guard_margin_sec": "Safety gap from adjacent discarded words when overlap_word_guard is enabled (default: 0.02)",
            "mouth_noise_cleanup": "Micro-duck lip clicks, swallows, and transcript audio_event mouth noises strictly inside non-speech gaps (default: false)",
            "mouth_noise_duck_db": "Target attenuation in dB for mouth noise cleanup, clamped to [-32.0, -12.0] to preserve room tone (default: -24.0)",
            "debreath_db": "Optional gentle attenuation in dB for harsh inhales inside non-speech gaps (default: 0.0 off; -6.0 to -12.0 recommended)",
            "protect_spans": "Optional list of [src_a, src_b] source spans protected from mouth noise and breath ducking (e.g. laughs, coughs, emotional sighs)",
            "voice_peak_db": "Pre-mix voice peak target in dB (default: -6.0)",
            "master_lufs": "Target integrated loudness in LUFS (default: -14.0)",
            "master_peak_limit": "Linear limiter ceiling (default: 0.89)",
            "multi_speaker": "Enable automatic multi-speaker loudness leveling (default: true)",
            "bgm": [
                {
                    "path": "Path to BGM audio file",
                    "scenes": "Optional [start_scene, end_scene] span",
                    "out_a": "Optional output start time in seconds (used if scenes omitted)",
                    "out_b": "Optional output end time in seconds (used if scenes omitted)",
                    "offset_sec": "Start offset inside the BGM track in seconds (default: 0.0)",
                    "rel_lufs": "BGM loudness relative to voice LUFS during speech (default: -18.0)",
                    "mood_adjust": [
                        {"scene": "Scene number", "db": "Additional gain offset in dB for that scene"}
                    ],
                }
            ],
            "bgm_xfade_sec": "Crossfade duration between BGM tracks in seconds (default: 1.5)",
            "bgm_duck_lift_db": "BGM gain boost during pauses in dB (default: 6.0)",
            "bgm_duck_attack_ms": "Ducking attack time in ms (default: 600)",
            "bgm_duck_release_ms": "Ducking release time in ms (default: 800)",
            "bgm_duck_min_pause_sec": "Minimum non-speech pause before lifting BGM in seconds (default: 1.0)",
            "bgm_fade_in_sec": "Global BGM fade-in duration in seconds (default: 0.5)",
            "bgm_fade_out_sec": "Global BGM fade-out duration in seconds (default: 1.5)",
            "sfx": [
                {
                    "name": "Label for the SFX event",
                    "path": "Path to SFX audio file",
                    "src_t": "Trigger time in source seconds (auto-mapped to output timeline)",
                    "out_t": "Trigger time in output seconds (used when src_t is omitted)",
                    "target_rel_lu": "Target momentary loudness relative to local voice LUFS (default: -6.0)",
                    "peak_cap_db": "Peak cap in dB to prevent clipping (default: -3.0)",
                    "trim_sec": "Optional maximum SFX duration in seconds",
                }
            ],
        },
        "camera": {
            "base_scale": "Base zoom multiplier (default: 1.0, or 1.04 when handheld_px > 0)",
            "handheld_px": "Optional handheld motion amplitude in px (default: 0.0)",
            "anchor": "[x, y] zoom anchor point in output coordinates (alias: `eye`)",
            "max_scale": "Maximum allowed zoom multiplier (default: 1.5)",
            "jump_cut_punch": "Optional micro punch-in scale alternation on consecutive hard cuts (false/0 disables; true uses 1.07; float > 1.0 sets multiplier)",
            "jump_cut_punch_same_scene_only": "Reset jump_cut_punch alternation on scene boundaries (default: true)",
            "crop_x": "Horizontal crop ratio 0.0..1.0 when cropping landscape to vertical (default: 0.5)",
            "video_height": "Optional letterbox video height in px for vertical layouts",
            "video_y": "Optional vertical offset in px when video_height < output.height",
            "canvas_bg": "Background fill hex color for vertical letterbox padding (default: #0E1014)",
            "zooms": [
                {
                    "seg": "Zero-based index into cuts[]",
                    "z0": "Start zoom multiplier",
                    "z1": "End zoom multiplier",
                    "t0": "Segment-local start time in seconds",
                    "t1": "Segment-local end time in seconds",
                    "ease": "Easing curve: 'smooth' (default), 'linear', 'snap_in' ('ease_out'), 'snap_out' ('ease_in'), or 'punch'",
                    "eye": "Optional segment-specific [x, y] anchor point",
                    "crop_x": "Optional segment-specific horizontal crop ratio 0.0..1.0",
                    "desc": "Optional note",
                }
            ],
        },
        "captions": {
            "y_center": "Vertical center of main captions in px (auto-computed if omitted)",
            "max_width_px": "Maximum rendered caption width in px (default: width * 0.84)",
            "font_scale": "Optional font scale multiplier (auto-scaled by min(W, H) / 1080 across resolutions)",
            "box_style": "'auto' (flat box for normal/bold, boxless for red, default), 'box' (all boxed), or 'clean' (all boxless)",
            "red_color": "Accent red hex color for emphasis styles (default: #FF4F42)",
            "speaker_colors": "Optional map of speaker ID to hex text color (e.g. {'speaker_0': '#FFFFFF', 'speaker_1': '#FFE58F'})",
            "lead_sec": "Visual lead-in time before speech start in seconds, clamped inside cut boundaries (default: 0.05)",
            "match_all_segs": "When true (default), src_a/src_b captions and overlays automatically map to every cut containing that source span (for intro highlights and callbacks)",
            "allow_period": "Allow sentence-ending periods in main captions (default: true; decimals, versions, ellipsis, domains, and Q./A. prefixes are always allowed)",
            "single_line": "Enforce single-line main captions (default: true)",
            "min_dwell_sec": "Minimum caption display duration in seconds (default: 0.45)",
            "ban_chars": "Optional list of disallowed characters to reject during validation",
            "emphasis_range": "Optional [min_pct, max_pct] target ratio for emphasis captions",
            "items": [
                {
                    "src_a": "Source start seconds (or out_a)",
                    "src_b": "Source end seconds (or out_b)",
                    "text": "Caption text",
                    "style": "'normal' | 'bold' | 'red' | 'center_big'",
                    "highlight": "Optional substring to highlight",
                    "highlight_color": "Optional hex color override for highlight span",
                    "color": "Optional per-caption text hex color (e.g. for multi-speaker distinction)",
                    "speaker": "Optional speaker ID mapped via captions.speaker_colors",
                    "seg": "Optional zero-based cuts[] index to pin a src_a/src_b caption to one specific cut",
                    "match_all_segs": "Optional per-item override for multi-cut src_a/src_b mapping",
                    "label": "Optional top badge text",
                }
            ],
            "extras": [
                {
                    "id": "Unique overlay id",
                    "kind": "'emotion' | 'quote_card' | 'editorial_card' | 'chapter_title' | 'repeat_counter' | 'stretch' | 'typing' | 'enumerate'",
                    "src_a": "Source start seconds (or out_a)",
                    "src_b": "Source end seconds (or out_b)",
                    "seg": "Optional zero-based cuts[] index to pin a src_a/src_b overlay to one specific cut",
                    "match_all_segs": "Optional per-overlay override for multi-cut src_a/src_b mapping",
                    "text": "Text payload for emotion, typing, counter, or chapter_title",
                    "number": "Optional chapter index string for chapter_title (e.g. '02')",
                    "title": "Chapter heading text for chapter_title",
                    "mode": "Layout mode for chapter_title: 'persistent' (top-left subtle, default), 'brief' (top-left crisp), or 'bridge' (centered dim)",
                    "header": "Card header for quote_card or single editorial_card",
                    "lines": "List of body lines for quote_card or single editorial_card",
                    "cards": "List of {header, lines, tone, color, src_t|out_t} for stacked editorial_card comparisons",
                    "tone": "Header tone for editorial_card: 'neutral' | 'bad' | 'good' | 'accent'",
                    "theme": "Preset theme for quote_card ('white'|'gold'|'cream'|'black_dark'|'black_light'|'outline_dark'|'outline_gold'|'outline_light') or editorial_card ('light'|'dark')",
                    "frame": "Frame style for quote_card: 'corners' (thin L-corners), 'outline' (sharp 1px border), or 'none' (boxless footnote)",
                    "header_style": "Header separation for quote_card: 'micro' (default), 'rule' (1px divider), 'accent' (short underline), or 'space'",
                    "dim": "Optional dimmed backdrop behind editorial_card (default: false)",
                    "corner_color": "Optional corner bracket hex color override for quote_card",
                    "pos": "[x, y] position for emotion or quote_card",
                    "color": "Accent color hex (default: #A3D5FF)",
                    "steps": "List of {src_t|out_t, text} items for repeat_counter or enumerate",
                    "scale_step": "Per-step scale multiplier for repeat_counter (default: 1.12)",
                    "max_scale": "Max scale multiplier for repeat_counter (default: 1.35)",
                    "hold_sec": "End hold margin in seconds for stretch or typing (default: 0.3)",
                }
            ],
        },
        "stills": [
            {
                "name": "Output still filename (e.g. still_01.jpg)",
                "out_t": "Output timestamp in seconds (auto-selected when omitted)",
            }
        ],
        "notes": ["Optional list of notes to include in out/edit-report.md"],
    },
}


def validate_spec(spec: dict) -> list[str]:
    errs = []
    if not isinstance(spec, dict):
        return ["Spec root must be a JSON object"]
    if not spec.get("source"):
        errs.append("Missing required field: source")
    cuts = spec.get("cuts")
    if not isinstance(cuts, list) or not cuts:
        errs.append("Missing or empty required field: cuts")
    else:
        for i, c in enumerate(cuts):
            if not isinstance(c, dict) or "src_a" not in c or "src_b" not in c:
                errs.append(f"cuts[{i}] requires src_a and src_b")
            elif float(c["src_b"]) <= float(c["src_a"]):
                errs.append(f"cuts[{i}] has src_b ({c['src_b']}) <= src_a ({c['src_a']})")
    return errs
