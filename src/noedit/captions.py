"""Caption and overlay RGBA PNG renderer with pre-render automated validation."""
import os
import random
import re
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .timeline import seg_for_src, segs_for_src, src_to_out

HOME = Path.home()
WIN_LOCAL_FONTS = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts" if os.environ.get("LOCALAPPDATA") else None


def _win_user_fonts(names: list[str]) -> list[str]:
    if not WIN_LOCAL_FONTS:
        return []
    return [str(WIN_LOCAL_FONTS / n) for n in names]


FONT_CANDIDATES = {
    "main": [
        # macOS user fonts
        str(HOME / "Library/Fonts/SCDream4.otf"),
        str(HOME / "Library/Fonts/Pretendard-Regular.otf"),
        str(HOME / "Library/Fonts/NanumSquareNeoOTF-Rg.otf"),
        str(HOME / "Library/Fonts/NotoSansKR-Regular.otf"),
        # macOS system fonts
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        # Windows user & system fonts
        *_win_user_fonts(["SCDream4.otf", "Pretendard-Regular.otf", "NanumSquareNeoOTF-Rg.otf", "NotoSansKR-Regular.otf"]),
        "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/NanumGothic.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
        # Linux fonts
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "medium": [
        str(HOME / "Library/Fonts/SCDream5.otf"),
        str(HOME / "Library/Fonts/Pretendard-Medium.otf"),
        str(HOME / "Library/Fonts/NanumSquareNeoOTF-Bd.otf"),
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        *_win_user_fonts(["SCDream5.otf", "Pretendard-Medium.otf", "NanumSquareNeoOTF-Bd.otf"]),
        "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
    "bold": [
        str(HOME / "Library/Fonts/SCDream7.otf"),
        str(HOME / "Library/Fonts/Pretendard-Bold.otf"),
        str(HOME / "Library/Fonts/NanumSquareNeoOTF-Eb.otf"),
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        *_win_user_fonts(["SCDream7.otf", "Pretendard-Bold.otf", "NanumSquareNeoOTF-Eb.otf"]),
        "C:/Windows/Fonts/malgunbd.ttf",
        "C:/Windows/Fonts/NanumGothicBold.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "hand": [
        str(HOME / "Library/Fonts/NanumPen.ttf"),
        str(HOME / "Library/Fonts/SCDream5.otf"),
        str(HOME / "Library/Fonts/Pretendard-Medium.otf"),
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        *_win_user_fonts(["NanumPen.ttf", "SCDream5.otf", "Pretendard-Medium.otf"]),
        "C:/Windows/Fonts/malgun.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/nanum/NanumPen.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
}


def resolve_font(role: str, spec_fonts: dict) -> str:
    explicit = (spec_fonts or {}).get(role)
    if explicit and Path(explicit).is_file():
        return str(explicit)
    env_key = f"NOEDIT_FONT_{role.upper()}"
    env_path = os.environ.get(env_key)
    if env_path and Path(env_path).is_file():
        return env_path
    for cand in FONT_CANDIDATES[role]:
        if Path(cand).is_file():
            return cand
    raise FileNotFoundError(
        f"Could not find a font for '{role}'. Set spec.fonts.{role} or environment variable {env_key} to a valid .ttf/.otf/.ttc path."
    )


def hex_to_rgba(hex_str: str, alpha: int = 255):
    h = str(hex_str or "#A3D5FF").lstrip("#")
    if len(h) == 6:
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)
    return (163, 213, 255, alpha)


DEFAULT_RED_HEX = "#FF4F42"

EDITORIAL_TONES = {
    "bad": (181, 58, 45, 255),
    "good": (61, 139, 64, 255),
    "accent": (37, 99, 235, 255),
    "neutral": (24, 26, 31, 255),
}

QUOTE_THEMES = {
    "white": {
        "bg": (10, 12, 16, 118),
        "corner": (255, 255, 255, 210),
        "header": (255, 255, 255, 255),
        "body": (232, 238, 246, 255),
        "shadow": True,
        "frame": "corners",
    },
    "gold": {
        "bg": (10, 12, 16, 118),
        "corner": (255, 255, 255, 205),
        "header": (255, 210, 125, 255),
        "body": (246, 248, 252, 255),
        "shadow": True,
        "frame": "corners",
    },
    "cream": {
        "bg": (10, 12, 16, 118),
        "corner": (255, 255, 255, 200),
        "header": (245, 230, 200, 255),
        "body": (245, 247, 250, 255),
        "shadow": True,
        "frame": "corners",
    },
    "black_dark": {
        "bg": (10, 12, 16, 118),
        "corner": (0, 0, 0, 245),
        "header": (255, 255, 255, 255),
        "body": (232, 238, 246, 255),
        "shadow": True,
        "frame": "corners",
    },
    "black_light": {
        "bg": (248, 248, 246, 214),
        "corner": (18, 20, 24, 240),
        "header": (18, 20, 24, 255),
        "body": (44, 48, 56, 255),
        "shadow": False,
        "frame": "corners",
    },
    "outline_dark": {
        "bg": (10, 12, 16, 148),
        "corner": (255, 255, 255, 175),
        "header": (255, 255, 255, 255),
        "body": (232, 238, 246, 255),
        "shadow": True,
        "frame": "outline",
    },
    "outline_gold": {
        "bg": (10, 12, 16, 148),
        "corner": (255, 255, 255, 165),
        "header": (255, 210, 125, 255),
        "body": (244, 247, 252, 255),
        "shadow": True,
        "frame": "outline",
    },
    "outline_light": {
        "bg": (252, 252, 250, 224),
        "corner": (24, 26, 30, 215),
        "header": (18, 20, 24, 255),
        "body": (46, 50, 58, 255),
        "shadow": False,
        "frame": "outline",
    },
}
QUOTE_THEMES["black"] = QUOTE_THEMES["black_light"]


def load_fonts(spec_fonts: dict, scale: float = 1.0) -> dict:
    p_main = resolve_font("main", spec_fonts)
    p_med = resolve_font("medium", spec_fonts)
    p_bold = resolve_font("bold", spec_fonts)
    p_hand = resolve_font("hand", spec_fonts)
    return {
        "paths": {"main": p_main, "medium": p_med, "bold": p_bold, "hand": p_hand},
        "main": ImageFont.truetype(p_main, round(48 * scale)),
        "main_bold": ImageFont.truetype(p_bold, round(54 * scale)),
        "red": ImageFont.truetype(p_bold, round(62 * scale)),
        "center": ImageFont.truetype(p_bold, round(76 * scale)),
        "label": ImageFont.truetype(p_bold, round(28 * scale)),
        "hand": ImageFont.truetype(p_hand, round(64 * scale)),
        "card_hd": ImageFont.truetype(p_bold, round(23 * scale)),
        "card_tx": ImageFont.truetype(p_main, round(26 * scale)),
    }


def _text_size(draw, text, font):
    bb = draw.textbbox((0, 0), text, font=font)
    return bb[2] - bb[0], bb[3] - bb[1], bb


def _split_parts(text, base_font, hl_font, hl_word, base_col, hl_col, underline_hl=False):
    parts = []
    if hl_word and hl_word in text:
        idx = text.index(hl_word)
        if idx > 0:
            parts.append((text[:idx], base_font, base_col, False))
        parts.append((hl_word, hl_font, hl_col, underline_hl))
        if idx + len(hl_word) < len(text):
            parts.append((text[idx + len(hl_word):], base_font, base_col, False))
    else:
        parts.append((text, base_font, base_col, False))
    return parts


def _measure_segmented_line(draw, text, base_font, hl_font, hl_word, base_col, hl_col, underline_hl=False):
    parts = _split_parts(text, base_font, hl_font, hl_word, base_col, hl_col, underline_hl)
    advs = []
    min_top = 0.0
    max_bot = 0.0
    for txt, fnt, _, _ in parts:
        bb = draw.textbbox((0, 0), txt, font=fnt, anchor="ls")
        adv = float(draw.textlength(txt, font=fnt))
        advs.append((adv, bb))
        min_top = min(min_top, float(bb[1]))
        max_bot = max(max_bot, float(bb[3]))
    total_w = sum(a for a, _ in advs)
    vis_h = max(1.0, max_bot - min_top)
    return parts, advs, total_w, vis_h, min_top, max_bot


def _draw_segmented_line(
    draw,
    cx,
    cy,
    text,
    base_font,
    hl_font,
    hl_word,
    base_col,
    hl_col,
    underline_hl=False,
    ul_gap=9,
    ul_h=3,
    ul_col=None,
    stroke_width=0,
    stroke_fill=None,
):
    parts, advs, total_w, vis_h, min_top, max_bot = _measure_segmented_line(
        draw, text, base_font, hl_font, hl_word, base_col, hl_col, underline_hl
    )
    baseline_y = cy - (min_top + max_bot) / 2.0
    x = cx - total_w / 2.0
    for (txt, fnt, col, ul), (adv, bb) in zip(parts, advs):
        kw = {"anchor": "ls"}
        if stroke_width > 0 and stroke_fill is not None:
            kw["stroke_width"] = stroke_width
            kw["stroke_fill"] = stroke_fill
        draw.text((x, baseline_y), txt, font=fnt, fill=col, **kw)
        if ul:
            uy = baseline_y + max_bot + ul_gap
            ux0 = x + max(0.0, float(bb[0]))
            ux1 = x + min(adv, float(bb[2])) if bb[2] > bb[0] else x + adv
            draw.rounded_rectangle(
                [ux0, uy, ux1, uy + ul_h],
                radius=max(1, ul_h // 2),
                fill=ul_col or hl_col,
            )
        x += adv
    return total_w, vis_h


def _has_disallowed_period(text: str) -> bool:
    """Return True if text contains a sentence-ending or stray period while allowing decimals, versions, ellipsis, domains, and Q./A. prefixes."""
    if "." not in text:
        return False
    s = re.sub(r"\.{2,}", "", text)
    s = re.sub(r"(?<=\d)\.(?=\d)", "", s)
    s = re.sub(r"(?:^|(?<=\s))(?:[A-Za-z]|Dr|Mr|Mrs|Ms|St|No|vs)\.(?=\s)", "", s)
    s = re.sub(r"(?<=[A-Za-z0-9])\.(?=[A-Za-z]{2,})", "", s)
    return "." in s


def _px(val: float, rs: float, lo: int = 1) -> int:
    return max(lo, int(round(val * rs)))


def _draw_shadow_text(img: Image.Image, x: float, y: float, txt: str, fnt, fill, stroke_w: int = 1, rs: float = 1.0) -> Image.Image:
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sw = _px(stroke_w, rs)
    ImageDraw.Draw(sh).text(
        (x + _px(1, rs), y + _px(2, rs)), txt, font=fnt, fill=(0, 0, 0, 195),
        stroke_width=sw + _px(1, rs), stroke_fill=(0, 0, 0, 175),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 5.0 * rs)))
    img = Image.alpha_composite(img, sh)
    ImageDraw.Draw(img).text(
        (x, y), txt, font=fnt, fill=fill,
        stroke_width=sw, stroke_fill=(10, 12, 16, 175),
    )
    return img


def _draw_quote_header(img: Image.Image, x: float, y: float, text: str, fnt, fnt_star, fill, tracking: float = 0.0, use_shadow: bool = True, rs: float = 1.0):
    """Draw quote_card header with optional leading '*' rendered as a clean top-aligned footnote asterisk."""
    d = ImageDraw.Draw(img)
    cx = x
    rest = text
    if text.startswith("*"):
        _, _, sbb = _text_size(d, "*", fnt_star)
        # Align top of asterisk cleanly near the top shoulder of the header text
        sy = y - sbb[1] - _px(1, rs)
        if use_shadow:
            img = _draw_shadow_text(img, cx - sbb[0], sy, "*", fnt_star, fill, stroke_w=1, rs=rs)
        else:
            ImageDraw.Draw(img).text((cx - sbb[0], sy), "*", font=fnt_star, fill=fill)
        cx += d.textlength("*", font=fnt_star) + _px(2, rs)
        rest = text[1:].lstrip() if text.startswith("* ") else text[1:]

    if not rest:
        return img
    _, _, rbb = _text_size(d, rest, fnt)
    ry = y - rbb[1]
    if tracking > 0.05:
        for ch in rest:
            if use_shadow:
                img = _draw_shadow_text(img, cx, ry, ch, fnt, fill, stroke_w=1, rs=rs)
            else:
                ImageDraw.Draw(img).text((cx, ry), ch, font=fnt, fill=fill)
            cx += d.textlength(ch, font=fnt) + tracking
    else:
        if use_shadow:
            img = _draw_shadow_text(img, cx - rbb[0], ry, rest, fnt, fill, stroke_w=1, rs=rs)
        else:
            ImageDraw.Draw(img).text((cx - rbb[0], ry), rest, font=fnt, fill=fill)
    return img


def _measure_quote_header(draw, text: str, fnt, fnt_star, tracking: float = 0.0) -> tuple[float, float]:
    if not text:
        return 0.0, 0.0
    w = 0.0
    rest = text
    if text.startswith("*"):
        w += draw.textlength("*", font=fnt_star) + 2
        rest = text[1:].lstrip() if text.startswith("* ") else text[1:]
    if rest:
        if tracking > 0.05:
            w += sum(draw.textlength(ch, font=fnt) for ch in rest) + tracking * max(0, len(rest) - 1)
        else:
            w += _text_size(draw, rest, fnt)[0]
    _, h, _ = _text_size(draw, rest or text, fnt)
    return float(w), float(h)


def _render_sub_png(
    sub: dict,
    fonts: dict,
    W: int,
    H: int,
    y_center: int,
    out_path: Path,
    box_style: str = "auto",
    red_rgba=(255, 79, 66, 255),
) -> float:
    rs = min(W, H) / 1080.0
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    st = sub.get("style") or "normal"
    txt = sub["text"]
    hl = sub.get("highlight")
    eff_box = sub.get("box_style") or box_style

    base_text_col = hex_to_rgba(sub["color"], 255) if sub.get("color") else (255, 255, 255, 255)
    hl_override = hex_to_rgba(sub["highlight_color"], 255) if sub.get("highlight_color") else None

    if st == "center_big":
        draw.rectangle([0, 0, W, H], fill=(10, 12, 16, 122))
        big_cy = int(H * 0.62)
        hl_c = hl_override or red_rgba
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        _draw_segmented_line(
            sd, W / 2, big_cy + _px(5, rs), txt,
            fonts["center"], fonts["center"], hl,
            (0, 0, 0, 210), (0, 0, 0, 210),
            underline_hl=bool(hl), ul_gap=_px(13, rs), ul_h=_px(5, rs), ul_col=(0, 0, 0, 180),
        )
        sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 13.0 * rs)))
        img = Image.alpha_composite(img, sh)
        draw = ImageDraw.Draw(img)
        w_used, _ = _draw_segmented_line(
            draw, W / 2, big_cy, txt,
            fonts["center"], fonts["center"], hl,
            base_text_col, hl_c,
            underline_hl=bool(hl), ul_gap=_px(13, rs), ul_h=_px(5, rs), ul_col=hl_c,
        )
        img.save(out_path)
        return float(w_used)

    if st == "red":
        hl_c = hl_override or red_rgba
        if hl and hl in txt:
            bf, hf = fonts["main_bold"], fonts["red"]
            bc, hc = base_text_col, hl_c
        else:
            bf, hf = fonts["red"], fonts["red"]
            bc, hc = hl_c, hl_c
        box_alpha, pad_x, pad_y, ul, ul_col = 210, _px(32, rs), _px(16, rs), False, hl_c
        use_clean = (eff_box in ("auto", "clean"))
    elif st == "bold":
        bf, hf = fonts["main_bold"], fonts["main_bold"]
        bc = base_text_col
        hc = hl_override or base_text_col
        box_alpha, pad_x, pad_y, ul, ul_col = 205, _px(30, rs), _px(16, rs), False, (hc[0], hc[1], hc[2], 230)
        use_clean = (eff_box == "clean")
    else:
        bf = fonts["main"]
        hf = fonts["main_bold"] if hl else fonts["main"]
        bc = base_text_col
        hc = hl_override or base_text_col
        box_alpha, pad_x, pad_y, ul, ul_col = 196, _px(28, rs), _px(15, rs), bool(hl), (hc[0], hc[1], hc[2], 235)
        use_clean = (eff_box == "clean")

    dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
    _, _, tw, vis_h, _, _ = _measure_segmented_line(dummy, txt, bf, hf, hl, bc, hc, underline_hl=ul)
    ul_extra = _px(11, rs) if ul else 0
    x0, x1 = W / 2 - tw / 2 - pad_x, W / 2 + tw / 2 + pad_x
    y0 = y_center - vis_h / 2 - pad_y
    y1 = y_center + vis_h / 2 + pad_y + ul_extra
    text_cy = y_center

    if use_clean:
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        _draw_segmented_line(
            sd, W / 2, text_cy + _px(4, rs), txt, bf, hf, hl,
            (0, 0, 0, 225), (0, 0, 0, 225),
            underline_hl=ul, ul_gap=_px(9, rs), ul_h=_px(3, rs), ul_col=(0, 0, 0, 200),
            stroke_width=_px(5, rs), stroke_fill=(0, 0, 0, 200),
        )
        sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 9.0 * rs)))
        img = Image.alpha_composite(img, sh)
        draw = ImageDraw.Draw(img)
        _draw_segmented_line(
            draw, W / 2, text_cy, txt, bf, hf, hl, bc, hc,
            underline_hl=ul, ul_gap=_px(9, rs), ul_h=_px(3, rs), ul_col=ul_col,
            stroke_width=_px(4, rs), stroke_fill=(10, 12, 16, 230),
        )
    else:
        draw.rounded_rectangle([x0, y0, x1, y1], radius=_px(12, rs), fill=(14, 16, 20, box_alpha))
        _draw_segmented_line(
            draw, W / 2, text_cy, txt, bf, hf, hl, bc, hc,
            underline_hl=ul, ul_gap=_px(8, rs), ul_h=_px(3, rs), ul_col=ul_col,
        )

    if sub.get("label"):
        lb = str(sub["label"])
        lw, lh, lbb = _text_size(draw, lb, fonts["label"])
        ly = (y0 - lh - _px(16, rs)) if not use_clean else (y_center - vis_h / 2 - lh - _px(20, rs))
        lbl_col = (base_text_col[0], base_text_col[1], base_text_col[2], 245) if sub.get("color") else (240, 244, 252, 245)
        img = _draw_shadow_text(
            img,
            W / 2 - lw / 2 - lbb[0],
            ly - lbb[1],
            lb,
            fonts["label"],
            lbl_col,
            stroke_w=2,
            rs=rs,
        )

    img.save(out_path)
    return float(tw)


def _render_extra_items(
    ex: dict,
    fonts: dict,
    W: int,
    H: int,
    y_center: int,
    ovr_dir: Path,
    timeline: dict,
    target_seg: dict | None = None,
    eid_override: str | None = None,
    out_span_override: tuple[float, float] | None = None,
) -> list[dict]:
    """Render secondary overlays (emotion, headline, quote_card, repeat_counter, stretch, typing, enumerate, editorial_card, chapter_title) into timed PNG items."""
    rs = min(W, H) / 1080.0
    kind = ex.get("kind") or "emotion"
    eid = eid_override or ex.get("id") or f"extra_{abs(hash(str(ex))) % 10000}"
    col = hex_to_rgba(ex.get("color") or "#9ED2FF", 255)
    if out_span_override is not None:
        a, b = out_span_override
    elif ex.get("out_a") is not None and ex.get("out_b") is not None:
        a, b = float(ex["out_a"]), float(ex["out_b"])
    elif target_seg is not None:
        a = src_to_out(timeline, max(float(ex["src_a"]), target_seg["src_a"]), target_seg)
        b = src_to_out(timeline, min(float(ex["src_b"]), target_seg["src_b"]), target_seg)
    else:
        a = float(ex["out_a"]) if ex.get("out_a") is not None else src_to_out(timeline, float(ex["src_a"]))
        b = float(ex["out_b"]) if ex.get("out_b") is not None else src_to_out(timeline, float(ex["src_b"]))
    if a is None or b is None or b <= a:
        return []

    if kind == "emotion":
        p = ovr_dir / f"ex_{eid}.png"
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dummy = ImageDraw.Draw(img)
        px, py = ex.get("pos") or [int(W * 0.65), int(H * 0.36)]
        txt = ex["text"]
        tw, th, bb = _text_size(dummy, txt, fonts["hand"])
        px = max(_px(36, rs), min(W - int(tw) - _px(48, rs), int(px)))
        tx, ty = px - bb[0], py - bb[1]
        if ex.get("boxed", False):
            d = ImageDraw.Draw(img)
            bx, by = _px(20, rs), _px(12, rs)
            d.rounded_rectangle([px - bx, py - by, px + tw + bx, py + th + by], radius=_px(12, rs), fill=(14, 16, 20, 190))
            d.text((tx, ty), txt, font=fonts["hand"], fill=col)
        else:
            sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(sh).text((tx + _px(2, rs), ty + _px(4, rs)), txt, font=fonts["hand"], fill=(0, 0, 0, 210), stroke_width=_px(4, rs), stroke_fill=(0, 0, 0, 185))
            sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 8.0 * rs)))
            img = Image.alpha_composite(img, sh)
            ImageDraw.Draw(img).text(
                (tx, ty), txt, font=fonts["hand"], fill=col,
                stroke_width=_px(3, rs), stroke_fill=(10, 13, 20, 215),
            )
        img.save(p)
        return [{"id": eid, "kind": kind, "a": round(a, 3), "b": round(b, 3), "png": str(p), "fade": 0.14, "text": txt}]

    if kind == "headline":
        p = ovr_dir / f"ex_{eid}.png"
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        lines = ex.get("lines") or ([ex["text"]] if ex.get("text") else [])
        if not lines:
            return []
        f_path = ex.get("font") or fonts["paths"]["bold"]
        f_size = int(ex.get("font_size") or _px(64, rs))
        min_f_size = _px(34, rs)
        max_lw = float(ex.get("max_width_px") or (W - _px(110, rs)))
        base_col = hex_to_rgba(ex.get("text_color") or "#FFFFFF", 255)
        hl_col = hex_to_rgba(ex.get("accent_color") or "#FF4F42", 255)
        hl_word = ex.get("highlight")
        dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
        while f_size > min_f_size:
            fnt = ImageFont.truetype(f_path, f_size)
            if all(_text_size(dummy, ln, fnt)[0] <= max_lw for ln in lines):
                break
            f_size -= 2
        fnt = ImageFont.truetype(f_path, f_size)
        line_h = int(round(f_size * 1.28))
        cy_top = int(ex.get("y_center") or int(round(H * (205.0 / 1920.0))))
        total_h = line_h * len(lines)
        start_y = cy_top - total_h / 2.0 + line_h / 2.0
        draw = ImageDraw.Draw(img)
        for i, ln in enumerate(lines):
            yy = start_y + i * line_h
            _draw_segmented_line(draw, W / 2.0, yy, ln, fnt, fnt, hl_word, base_col, hl_col, underline_hl=False)
        img.save(p)
        return [{"id": eid, "kind": kind, "a": round(a, 3), "b": round(b, 3), "png": str(p), "fade": 0.0, "text": " ".join(lines)}]

    if kind == "quote_card":
        p = ovr_dir / f"ex_{eid}.png"
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dummy = ImageDraw.Draw(img)
        px, py = ex.get("pos") or [int(W * 0.66), _px(96, rs)]
        hd = ex.get("header") or ""
        lines = ex.get("lines") or []

        theme_name = str(ex.get("theme") or "white").lower()
        th = QUOTE_THEMES.get(theme_name, QUOTE_THEMES["white"])
        bg_col = th["bg"]
        corner_col = hex_to_rgba(ex["corner_color"], 215) if ex.get("corner_color") else th["corner"]
        hd_col = hex_to_rgba(ex["color"], 255) if ex.get("color") else th["header"]
        body_col = th["body"]
        use_shadow = th["shadow"]
        frame_mode = str(ex.get("frame") or th.get("frame") or "corners").lower()
        header_style = str(ex.get("header_style") or "micro").lower()

        # Auto padding scaled cleanly by content volume (1-line compact, 2-line balanced, 3+ spacious)
        n_lines = len(lines)
        if not hd and n_lines <= 1:
            auto_px, auto_py, auto_lg = 26, 20, 12
        elif n_lines <= 1:
            auto_px, auto_py, auto_lg = 28, 22, 12
        elif n_lines == 2:
            auto_px, auto_py, auto_lg = 32, 26, 13
        else:
            auto_px, auto_py, auto_lg = 36, 28, 14

        pad_x = int(ex.get("pad_x") or _px(auto_px, rs))
        pad_y = int(ex.get("pad_y") or _px(auto_py, rs))
        line_gap = int(ex.get("line_gap") or _px(auto_lg, rs))

        is_vert = H > W
        sc = (0.88 if is_vert else 1.0) * rs
        if header_style == "micro":
            f_hd = ImageFont.truetype(fonts["paths"]["medium"], max(10, round(19 * sc)))
            f_star = ImageFont.truetype(fonts["paths"]["medium"], max(8, round(15 * sc)))
            tracking = 1.2 * rs
            if not ex.get("color") and theme_name in ("white", "black_dark", "outline_dark"):
                hd_col = (214, 222, 234, 215)
            hd_gap, extra_h = _px(13, rs), 0
        elif header_style == "rule":
            f_hd = ImageFont.truetype(fonts["paths"]["bold"], max(10, round(21 * sc)))
            f_star = ImageFont.truetype(fonts["paths"]["bold"], max(8, round(16 * sc)))
            tracking = 0.0
            hd_gap, extra_h = _px(11, rs), _px(14, rs)
        elif header_style == "accent":
            f_hd = ImageFont.truetype(fonts["paths"]["bold"], max(10, round(22 * sc)))
            f_star = ImageFont.truetype(fonts["paths"]["bold"], max(8, round(17 * sc)))
            tracking = 0.0
            hd_gap, extra_h = _px(11, rs), _px(15, rs)
        else:  # space
            f_hd = ImageFont.truetype(fonts["paths"]["bold"], max(10, round(20 * sc)))
            f_star = ImageFont.truetype(fonts["paths"]["bold"], max(8, round(16 * sc)))
            tracking = 0.5 * rs
            hd_gap, extra_h = _px(22, rs), 0

        hw, hh = _measure_quote_header(dummy, hd, f_hd, f_star, tracking) if hd else (0.0, 0.0)
        ln_ms = [_text_size(dummy, ln, fonts["card_tx"]) for ln in lines]
        max_w = max(([hw] if hd else []) + [m[0] for m in ln_ms], default=_px(160, rs))
        cw = int(round(max_w + pad_x * 2))
        margin_r, margin_l = _px(48, rs), _px(36, rs)
        if px + cw > W - margin_r:
            px = max(margin_l, W - margin_r - cw)

        content_h = 0.0
        if hd:
            content_h += hh
            if ln_ms:
                content_h += hd_gap + extra_h
        if ln_ms:
            content_h += sum(m[1] for m in ln_ms) + line_gap * (len(ln_ms) - 1)
        ch = int(round(pad_y * 2 + content_h))

        x0, y0 = px, py
        x1, y1 = px + cw, py + ch
        draw = ImageDraw.Draw(img)
        if frame_mode == "outline":
            draw.rectangle([x0, y0, x1, y1], fill=bg_col, outline=corner_col, width=_px(1, rs))
        elif frame_mode == "corners":
            draw.rectangle([x0, y0, x1, y1], fill=bg_col)
            arm, lw = _px(16, rs), _px(2, rs)
            draw.rectangle([x0, y0, x0 + arm, y0 + lw], fill=corner_col)
            draw.rectangle([x0, y0, x0 + lw, y0 + arm], fill=corner_col)
            draw.rectangle([x1 - arm, y1 - lw, x1, y1], fill=corner_col)
            draw.rectangle([x1 - lw, y1 - arm, x1, y1], fill=corner_col)
        # frame_mode == "none": boxless footnote

        yy = y0 + pad_y
        if hd:
            img = _draw_quote_header(img, x0 + pad_x, yy, hd, f_hd, f_star, hd_col, tracking=tracking, use_shadow=use_shadow, rs=rs)
            yy += hh + (hd_gap if ln_ms else 0)
            if ln_ms and header_style == "rule":
                rule_col = (18, 20, 24, 65) if not use_shadow else (255, 255, 255, 72)
                ImageDraw.Draw(img).line([(x0 + pad_x, yy), (x1 - pad_x, yy)], fill=rule_col, width=_px(1, rs))
                yy += extra_h
            elif ln_ms and header_style == "accent":
                acc_col = (18, 20, 24, 180) if not use_shadow else (hd_col[0], hd_col[1], hd_col[2], 195)
                ImageDraw.Draw(img).rectangle([x0 + pad_x, yy, x0 + pad_x + _px(34, rs), yy + _px(2, rs)], fill=acc_col)
                yy += extra_h
        for ln, m in zip(lines, ln_ms):
            if use_shadow:
                img = _draw_shadow_text(img, x0 + pad_x - m[2][0], yy - m[2][1], ln, fonts["card_tx"], body_col, stroke_w=1, rs=rs)
            else:
                ImageDraw.Draw(img).text((x0 + pad_x - m[2][0], yy - m[2][1]), ln, font=fonts["card_tx"], fill=body_col)
            yy += m[1] + line_gap
        img.save(p)
        return [{"id": eid, "kind": kind, "a": round(a, 3), "b": round(b, 3), "png": str(p), "fade": 0.14, "text": " ".join([hd] + lines)}]

    if kind == "repeat_counter":
        # steps: [{src_t|out_t, text}] -> incremental counter overlay (boxless by default, no box-in-box)
        steps = ex.get("steps") or []
        out_items = []
        base_word = ex.get("word") or ex.get("text") or ""
        scale_step = float(ex.get("scale_step", 1.12))
        max_sc = float(ex.get("max_scale", 1.35))
        boxed = bool(ex.get("boxed", False))
        for idx, st in enumerate(steps):
            sa = float(st["out_t"]) if st.get("out_t") is not None else src_to_out(timeline, float(st["src_t"]), target_seg)
            if sa is None:
                continue
            sb = b
            if idx + 1 < len(steps):
                nxt = steps[idx + 1]
                nt = float(nxt["out_t"]) if nxt.get("out_t") is not None else src_to_out(timeline, float(nxt["src_t"]), target_seg)
                if nt is not None:
                    sb = nt
            scale_mul = min(max_sc, scale_step ** idx)
            fnt_word = ImageFont.truetype(fonts["paths"]["bold"], max(16, round(54 * scale_mul * rs)))
            fnt_cnt = ImageFont.truetype(fonts["paths"]["bold"], max(18, round(64 * scale_mul * rs)))
            p = ovr_dir / f"ex_{eid}_{idx}.png"
            raw_txt = st.get("text") or f"{base_word} x{idx + 1}"
            tag_raw = f"x{idx + 1}"
            if raw_txt.endswith(tag_raw):
                disp_txt = raw_txt[:-len(tag_raw)] + f"×{idx + 1}"
                hl_tag = f"×{idx + 1}"
            elif raw_txt.endswith(f"×{idx + 1}"):
                disp_txt = raw_txt
                hl_tag = f"×{idx + 1}"
            else:
                disp_txt = raw_txt
                hl_tag = None

            img2 = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            if boxed:
                dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
                _, _, tw, vh, _, _ = _measure_segmented_line(dummy, disp_txt, fnt_word, fnt_cnt, hl_tag, (255, 255, 255, 255), col)
                px = _px(28 * scale_mul, rs)
                py = _px(14 * scale_mul, rs)
                d2 = ImageDraw.Draw(img2)
                d2.rounded_rectangle([W / 2 - tw / 2 - px, y_center - vh / 2 - py, W / 2 + tw / 2 + px, y_center + vh / 2 + py], radius=_px(12, rs), fill=(14, 16, 20, 205))
                _draw_segmented_line(d2, W / 2, y_center, disp_txt, fnt_word, fnt_cnt, hl_tag, (255, 255, 255, 255), col)
            else:
                sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                sd = ImageDraw.Draw(sh)
                _draw_segmented_line(
                    sd, W / 2, y_center + _px(4, rs), disp_txt, fnt_word, fnt_cnt, hl_tag,
                    (0, 0, 0, 225), (0, 0, 0, 225), stroke_width=_px(5, rs), stroke_fill=(0, 0, 0, 200),
                )
                sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 9.0 * rs)))
                img2 = Image.alpha_composite(img2, sh)
                d2 = ImageDraw.Draw(img2)
                _draw_segmented_line(
                    d2, W / 2, y_center, disp_txt, fnt_word, fnt_cnt, hl_tag,
                    (255, 255, 255, 255), col, stroke_width=_px(4, rs), stroke_fill=(10, 12, 16, 230),
                )
            img2.save(p)
            out_items.append({"id": f"{eid}_{idx}", "kind": kind, "a": round(sa, 3), "b": round(sb, 3), "png": str(p), "fade": 0.0, "text": raw_txt})
        return out_items

    if kind == "stretch":
        # Progressive repeating character overlay centered horizontally
        head = ex.get("head", "(")
        unit = ex.get("unit", "!")
        tail = ex.get("tail", ")")
        max_n = int(ex.get("count", 10))
        hold_sec = float(ex.get("hold_sec", 0.3))
        grow_dur = max(0.3, (b - a) - hold_sec)
        out_items = []
        rng = random.Random(int(ex.get("seed", 42)))
        _ = rng
        for n in range(1, max_n + 1):
            sa = a + grow_dur * (n - 1) / max_n
            sb = (a + grow_dur * n / max_n) if n < max_n else b
            txt = f"{head}{unit * n}{tail}"
            p = ovr_dir / f"ex_{eid}_{n:02d}.png"
            img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            sd = ImageDraw.Draw(sh)
            tw, th, bb = _text_size(sd, txt, fonts["main_bold"])
            tx, ty = W / 2 - tw / 2 - bb[0], y_center - th / 2 - bb[1]
            sd.text((tx + _px(2, rs), ty + _px(4, rs)), txt, font=fonts["main_bold"], fill=(0, 0, 0, 200))
            sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 8.0 * rs)))
            img = Image.alpha_composite(img, sh)
            ImageDraw.Draw(img).text((tx, ty), txt, font=fonts["main_bold"], fill=(255, 255, 255, 255))
            img.save(p)
            out_items.append({"id": f"{eid}_{n}", "kind": kind, "a": round(sa, 3), "b": round(sb, 3), "png": str(p), "fade": 0.0, "text": txt})
        return out_items

    if kind in ("typing", "enumerate"):
        # Left-anchored text with a flat background box that grows rightward as each step appears
        if kind == "typing":
            full = ex.get("text") or ""
            steps_txt = [full[:i] for i in range(1, len(full) + 1)]
            hold_sec = float(ex.get("hold_sec", 0.3))
            grow_dur = max(0.25, (b - a) - hold_sec)
            times = [a + grow_dur * idx / max(1, len(steps_txt)) for idx in range(len(steps_txt))]
        else:
            raw_steps = ex.get("steps") or []
            steps_txt, times = [], []
            acc = []
            for st in raw_steps:
                t_st = float(st["out_t"]) if st.get("out_t") is not None else src_to_out(timeline, float(st["src_t"]), target_seg)
                if t_st is None:
                    continue
                acc.append(st["text"])
                steps_txt.append(" ".join(acc))
                times.append(t_st)
        if not steps_txt:
            return []
        dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))
        full_w, full_h, full_bb = _text_size(dummy, steps_txt[-1], fonts["main_bold"])
        pad_x = _px(30, rs)
        pad_y = _px(16, rs)
        start_x = W / 2 - full_w / 2
        y0 = y_center - full_h / 2 - pad_y
        y1 = y_center + full_h / 2 + pad_y
        out_items = []
        for idx, (stxt, sa) in enumerate(zip(steps_txt, times)):
            sb = times[idx + 1] if idx + 1 < len(times) else b
            p = ovr_dir / f"ex_{eid}_{idx:02d}.png"
            cur_w, _, cur_bb = _text_size(dummy, stxt, fonts["main_bold"])
            img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle(
                [start_x - pad_x, y0, start_x + cur_w + pad_x, y1],
                radius=_px(12, rs),
                fill=(14, 16, 20, 204),
            )
            d.text((start_x - cur_bb[0], y_center - full_h / 2 - full_bb[1]), stxt, font=fonts["main_bold"], fill=(255, 255, 255, 255))
            img.save(p)
            out_items.append({"id": f"{eid}_{idx}", "kind": kind, "a": round(sa, 3), "b": round(sb, 3), "png": str(p), "fade": 0.0, "text": stxt})
        return out_items

    if kind == "editorial_card":
        # Clean centered editorial / comparison card(s), supporting 1 card or stacked multi-card reveals
        raw_cards = ex.get("cards")
        if not raw_cards:
            raw_cards = [{
                "header": ex.get("header") or "",
                "lines": ex.get("lines") or [],
                "tone": ex.get("tone") or "neutral",
                "color": ex.get("color"),
            }]

        theme_mode = str(ex.get("theme") or "light").lower()
        is_dark = theme_mode == "dark"
        bg_col = (18, 21, 27, 238) if is_dark else (255, 255, 255, 246)
        border_col = (186, 194, 208, 175) if is_dark else (168, 172, 180, 235)
        body_col = (242, 245, 250, 255) if is_dark else (30, 33, 40, 255)
        dim_bg = bool(ex.get("dim", False))

        esc = (0.85 if H > W else 1.0) * rs
        f_ehd = ImageFont.truetype(fonts["paths"]["bold"], max(14, round(30 * esc)))
        f_etx = ImageFont.truetype(fonts["paths"]["main"], max(14, round(32 * esc)))
        dummy = ImageDraw.Draw(Image.new("RGBA", (10, 10)))

        pad_x = int(ex.get("pad_x") or _px(72, rs))
        pad_y = int(ex.get("pad_y") or _px(34, rs))
        hd_gap = _px(16, rs)
        line_gap = _px(12, rs)
        card_gap = int(ex.get("card_gap") or _px(24, rs))
        min_w = int(ex.get("min_width") or min(int(W * 0.46), _px(760, rs)))
        radius = int(ex.get("radius") or 0)
        border_w = int(ex.get("border_width") or _px(1, rs))

        measured = []
        max_cw = min_w
        for c in raw_cards:
            chd = str(c.get("header") or "")
            clines = [str(x) for x in (c.get("lines") or [])]
            hm = _text_size(dummy, chd, f_ehd) if chd else None
            lms = [_text_size(dummy, ln, f_etx) for ln in clines]
            cw_need = max(([hm[0]] if hm else []) + [m[0] for m in lms], default=_px(200, rs)) + pad_x * 2
            max_cw = max(max_cw, cw_need)
            content_h = 0
            if hm:
                content_h += hm[1]
                if lms:
                    content_h += hd_gap
            if lms:
                content_h += sum(m[1] for m in lms) + line_gap * (len(lms) - 1)
            ch = pad_y * 2 + content_h
            tone_key = str(c.get("tone") or "neutral").lower()
            if c.get("color"):
                hcol = hex_to_rgba(c["color"], 255)
            else:
                hcol = EDITORIAL_TONES.get(tone_key, EDITORIAL_TONES["neutral"])
                if is_dark and tone_key == "neutral":
                    hcol = (245, 248, 255, 255)
                elif is_dark and tone_key == "bad":
                    hcol = (255, 110, 98, 255)
                elif is_dark and tone_key == "good":
                    hcol = (114, 214, 128, 255)
            measured.append({
                "header": chd, "hm": hm, "lines": clines, "lms": lms,
                "h": ch, "hcol": hcol, "raw": c,
            })

        cw = min(W - _px(96, rs), max_cw)
        total_h = sum(m["h"] for m in measured) + card_gap * (len(measured) - 1)
        pos = ex.get("pos")
        if pos:
            em = _px(36, rs)
            base_x = max(em, min(W - cw - em, int(pos[0])))
            base_y = max(em, min(H - total_h - em, int(pos[1])))
        else:
            base_x = (W - cw) // 2
            base_y = int(H * 0.44 - total_h / 2)

        # Build sequential reveal steps if individual cards specify src_t/out_t; otherwise render all together
        has_step_times = any((c.get("out_t") is not None or c.get("src_t") is not None) for c in raw_cards)
        if has_step_times:
            step_times = []
            for idx, c in enumerate(raw_cards):
                t_c = float(c["out_t"]) if c.get("out_t") is not None else (src_to_out(timeline, float(c["src_t"]), target_seg) if c.get("src_t") is not None else (a if idx == 0 else None))
                step_times.append(a if t_c is None else t_c)
            stage_counts = list(range(1, len(measured) + 1))
        else:
            step_times = [a]
            stage_counts = [len(measured)]

        out_items = []
        for s_idx, (cnt, sa) in enumerate(zip(stage_counts, step_times)):
            sb = step_times[s_idx + 1] if s_idx + 1 < len(step_times) else b
            if sb <= sa:
                continue
            p = ovr_dir / f"ex_{eid}_{s_idx:02d}.png"
            img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            if dim_bg:
                d.rectangle([0, 0, W, H], fill=(10, 12, 16, 115))
            yy = base_y
            texts_acc = []
            for m in measured[:cnt]:
                x0, y0, x1, y1 = base_x, yy, base_x + cw, yy + m["h"]
                if radius > 0:
                    d.rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=bg_col, outline=border_col, width=border_w)
                else:
                    d.rectangle([x0, y0, x1, y1], fill=bg_col, outline=border_col, width=border_w)
                cy_inner = y0 + pad_y
                if m["hm"]:
                    hw, hh, hbb = m["hm"]
                    d.text((base_x + (cw - hw) / 2 - hbb[0], cy_inner - hbb[1]), m["header"], font=f_ehd, fill=m["hcol"])
                    cy_inner += hh + (hd_gap if m["lms"] else 0)
                    texts_acc.append(m["header"])
                for ln, (lw, lh, lbb) in zip(m["lines"], m["lms"]):
                    d.text((base_x + (cw - lw) / 2 - lbb[0], cy_inner - lbb[1]), ln, font=f_etx, fill=body_col)
                    cy_inner += lh + line_gap
                    texts_acc.append(ln)
                yy += m["h"] + card_gap
            img.save(p)
            out_items.append({
                "id": f"{eid}_{s_idx}",
                "kind": kind,
                "a": round(sa, 3),
                "b": round(sb, 3),
                "png": str(p),
                "fade": 0.14 if s_idx == 0 else 0.0,
                "text": " ".join(texts_acc),
            })
        return out_items

    if kind == "chapter_title":
        # Clean chapter heading: 'persistent' (top-left subtle), 'brief' (top-left crisp), or 'bridge' (centered dim)
        p = ovr_dir / f"ex_{eid}.png"
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        mode = str(ex.get("mode") or "persistent").lower()
        num = str(ex.get("number") or "").strip()
        title = str(ex.get("title") or ex.get("text") or "").strip()
        if not title and not num:
            return []

        is_vert = H > W
        sc = (0.85 if is_vert else 1.0) * rs
        d = ImageDraw.Draw(img)

        def _draw_tracked(im, x0, y0, s, fnt, fill, trk):
            dd = ImageDraw.Draw(im)
            cx = x0
            for ch in s:
                im = _draw_shadow_text(im, cx, y0, ch, fnt, fill, stroke_w=1, rs=rs)
                cx += dd.textlength(ch, font=fnt) + trk
            return im

        def _tracked_w(s, fnt, trk):
            return sum(d.textlength(ch, font=fnt) for ch in s) + trk * max(0, len(s) - 1)

        if mode == "bridge":
            dim_a = int(ex.get("dim_alpha", 148))
            d.rectangle([0, 0, W, H], fill=(10, 12, 16, dim_a))
            f_num = ImageFont.truetype(fonts["paths"]["medium"], max(12, round(24 * sc)))
            f_tit = ImageFont.truetype(fonts["paths"]["bold"], max(20, round(58 * sc)))
            cy_mid = int(H * float(ex.get("y_ratio", 0.50)))
            tw, th, tbb = _text_size(d, title, f_tit)
            sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(sh).text(
                (W / 2 - tw / 2 - tbb[0], cy_mid - th / 2 - tbb[1] + _px(5, rs)),
                title, font=f_tit, fill=(0, 0, 0, 215),
            )
            sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 14.0 * rs)))
            img = Image.alpha_composite(img, sh)
            if num:
                trk_n = 5.0 * rs
                nw = _tracked_w(num, f_num, trk_n)
                _, nh, nbb = _text_size(d, num, f_num)
                img = _draw_tracked(
                    img, W / 2 - nw / 2, cy_mid - th / 2 - nh - _px(22, rs) - nbb[1],
                    num, f_num, (225, 232, 245, 205), trk_n,
                )
            ImageDraw.Draw(img).text(
                (W / 2 - tw / 2 - tbb[0], cy_mid - th / 2 - tbb[1]),
                title, font=f_tit, fill=(255, 255, 255, 255),
            )
        elif mode == "brief":
            px, py = ex.get("pos") or [int(W * 0.04), int(H * 0.056)]
            f_tag = ImageFont.truetype(fonts["paths"]["medium"], max(10, round(20 * sc)))
            f_tit = ImageFont.truetype(fonts["paths"]["bold"], max(16, round(36 * sc)))
            yy = py
            if num:
                _, nh, nbb = _text_size(d, num, f_tag)
                img = _draw_tracked(img, px, yy - nbb[1], num, f_tag, (230, 236, 245, 200), 2.5 * rs)
                yy += nh + _px(10, rs)
            if title:
                _, _, tbb = _text_size(d, title, f_tit)
                img = _draw_shadow_text(img, px - tbb[0], yy - tbb[1], title, f_tit, (255, 255, 255, 255), stroke_w=2, rs=rs)
        else:  # persistent (top-left subtle)
            px, py = ex.get("pos") or [int(W * 0.04), int(H * 0.059)]
            f_num = ImageFont.truetype(fonts["paths"]["bold"], max(12, round(25 * sc)))
            f_tit = ImageFont.truetype(fonts["paths"]["medium"], max(12, round(28 * sc)))
            cur_x = float(px)
            _, th, tbb = _text_size(d, title or num, f_tit)
            if num:
                nw, _, nbb = _text_size(d, num, f_num)
                img = _draw_shadow_text(img, cur_x - nbb[0], py - nbb[1] + _px(2, rs), num, f_num, (220, 228, 240, 185), stroke_w=1, rs=rs)
                cur_x += nw + _px(16, rs)
                if title:
                    ImageDraw.Draw(img).line([(cur_x, py + _px(3, rs)), (cur_x, py + th - _px(1, rs))], fill=(255, 255, 255, 100), width=_px(1, rs))
                    cur_x += _px(16, rs)
            if title:
                img = _draw_shadow_text(img, cur_x - tbb[0], py - tbb[1], title, f_tit, (245, 248, 255, 220), stroke_w=1, rs=rs)

        img.save(p)
        return [{"id": eid, "kind": kind, "a": round(a, 3), "b": round(b, 3), "png": str(p), "fade": 0.18, "text": f"{num} {title}".strip()}]

    return []


def build_and_check_captions(spec: dict, timeline: dict, work_dir: Path) -> dict:
    """Render captions and overlays as RGBA PNGs and run pre-render validation checks."""
    W, H = timeline["width"], timeline["height"]
    is_vertical = H > W
    res_scale = min(W, H) / 1080.0
    ccfg = spec.get("captions") or {}
    y_center = int(ccfg.get("y_center") or (int(H * 0.76) if is_vertical else int(H * 0.88)))
    max_w_px = float(ccfg.get("max_width_px") or (W * 0.84 if is_vertical else W * 0.84))
    allow_period = bool(ccfg.get("allow_period", True))
    single_line = bool(ccfg.get("single_line", True))
    min_dwell_sec = float(ccfg.get("min_dwell_sec", 0.45))
    lead_sec = max(0.0, float(ccfg.get("lead_sec", 0.05)))
    match_all_segs = bool(ccfg.get("match_all_segs", True))
    speaker_colors = {str(k): str(v) for k, v in (ccfg.get("speaker_colors") or {}).items() if v}
    ban_chars = [str(ch) for ch in (ccfg.get("ban_chars") or []) if ch]
    box_style = str(ccfg.get("box_style") or "auto")
    red_rgba = hex_to_rgba(ccfg.get("red_color") or DEFAULT_RED_HEX, 255)
    font_scale = float(ccfg.get("font_scale") or (0.88 if is_vertical else 1.0)) * res_scale
    fonts = load_fonts(spec.get("fonts") or {}, scale=font_scale)

    ovr_dir = work_dir / "overlays"
    ovr_dir.mkdir(parents=True, exist_ok=True)
    segs = timeline["segs"]

    subs = []
    for raw in ccfg.get("items") or []:
        if raw.get("out_a") is not None and raw.get("out_b") is not None:
            oa_raw, ob = float(raw["out_a"]), float(raw["out_b"])
            seg = next((s for s in segs if s["out_a"] - 0.05 <= (oa_raw + ob) / 2.0 <= s["out_b"] + 0.05), segs[0])
            targets = [(seg, oa_raw, ob)]
        else:
            sa, sb = float(raw["src_a"]), float(raw["src_b"])
            if raw.get("seg") is not None:
                s_idx = int(raw["seg"])
                matched = [segs[s_idx]] if 0 <= s_idx < len(segs) else []
            else:
                matched = segs_for_src(timeline, (sa + sb) / 2.0)
                item_all = bool(raw["match_all_segs"]) if raw.get("match_all_segs") is not None else match_all_segs
                if not item_all:
                    matched = matched[:1]
            targets = []
            for seg in matched:
                oa_m = src_to_out(timeline, max(sa, seg["src_a"]), seg)
                ob_m = src_to_out(timeline, min(sb + 0.16, seg["src_b"]), seg)
                if oa_m is not None and ob_m is not None:
                    targets.append((seg, oa_m, ob_m))

        spk = str(raw["speaker"]) if raw.get("speaker") is not None else None
        col = raw.get("color") or (speaker_colors.get(spk) if spk else None)
        for seg, oa_raw, ob in targets:
            # Apply subtle 1-2 frame visual lead-in so captions feel responsive, clamped strictly inside cut boundaries
            oa_unleaded = round(max(seg["out_a"] + 0.033, oa_raw), 3)
            oa = round(max(seg["out_a"] + 0.033, oa_raw - lead_sec), 3)
            ob = round(min(seg["out_b"] - 0.033, ob), 3)
            if ob - oa < min_dwell_sec:
                oa = round(seg["out_a"] + 0.033, 3)
                oa_unleaded = oa
                ob = round(seg["out_b"] - 0.033, 3)
            if ob - oa < min_dwell_sec:
                continue
            subs.append({
                "seg": seg["idx"],
                "scene": seg["scene"],
                "a": oa,
                "_orig_a": oa_unleaded,
                "b": ob,
                "text": str(raw["text"]),
                "style": str(raw.get("style") or "normal"),
                "highlight": raw.get("highlight"),
                "highlight_color": raw.get("highlight_color"),
                "label": raw.get("label"),
                "box_style": raw.get("box_style"),
                "speaker": spk,
                "color": col,
            })

    # Sort chronologically and resolve tiny overlaps without letting lead_sec squeeze a previous caption below min_dwell_sec
    subs.sort(key=lambda x: x["a"])
    for i in range(len(subs) - 1):
        if subs[i]["b"] > subs[i + 1]["a"] - 0.04:
            min_next_a = subs[i]["a"] + min_dwell_sec + 0.04
            if subs[i + 1]["a"] < min_next_a <= subs[i + 1]["_orig_a"]:
                subs[i + 1]["a"] = round(min_next_a, 3)
            if subs[i]["b"] > subs[i + 1]["a"] - 0.04:
                subs[i]["b"] = round(subs[i + 1]["a"] - 0.04, 3)
    for s in subs:
        s.pop("_orig_a", None)

    # Validate and render PNGs
    errors = []
    warnings = []
    widths = []
    for i, s in enumerate(subs):
        txt = s["text"]
        lbl = s.get("label") or ""
        for ch in ban_chars:
            if ch in txt or ch in lbl:
                errors.append(f"Banned character {ch!r} in caption {i}: {txt}")
        if not allow_period and _has_disallowed_period(txt):
            errors.append(f"Period disallowed in caption {i}: {txt}")
        if single_line and "\n" in txt:
            errors.append(f"Multi-line caption disallowed in caption {i}: {txt}")
        seg = segs[s["seg"]]
        if s["a"] < seg["out_a"] - 1e-3 or s["b"] > seg["out_b"] + 1e-3:
            errors.append(f"Cut boundary crossed (caption {i}): [{s['a']}, {s['b']}] vs seg [{seg['out_a']}, {seg['out_b']}]")
        if s["b"] - s["a"] < min_dwell_sec - 0.02:
            errors.append(f"Caption dwell below {min_dwell_sec:.2f}s (caption {i}): {s['b'] - s['a']:.2f}s {txt}")
        if i > 0 and s["a"] < subs[i - 1]["b"] - 1e-3:
            errors.append(f"Caption timing overlap (captions {i-1} and {i})")

        png_path = ovr_dir / f"sub_{i:03d}.png"
        w_used = _render_sub_png(s, fonts, W, H, y_center, png_path, box_style=box_style, red_rgba=red_rgba)
        s["png"] = str(png_path)
        s["width_px"] = round(w_used, 1)
        widths.append((w_used, i, txt))
        if w_used > max_w_px:
            errors.append(f"Caption width exceeded (caption {i}, {w_used:.0f}px > {max_w_px:.0f}px): {txt}")

    extras_rendered = []
    for ex_idx, ex in enumerate(ccfg.get("extras") or []):
        base_eid = ex.get("id") or f"extra_{ex_idx:03d}"
        if ex.get("out_a") is not None and ex.get("out_b") is not None:
            items = _render_extra_items(ex, fonts, W, H, y_center, ovr_dir, timeline, eid_override=base_eid)
        elif ex.get("seg") is not None:
            s_idx = int(ex["seg"])
            if 0 <= s_idx < len(segs):
                items = _render_extra_items(ex, fonts, W, H, y_center, ovr_dir, timeline, target_seg=segs[s_idx], eid_override=base_eid)
            else:
                items = []
        else:
            sa, sb = float(ex["src_a"]), float(ex["src_b"])
            ex_all = bool(ex["match_all_segs"]) if ex.get("match_all_segs") is not None else match_all_segs
            matched = segs_for_src(timeline, (sa + sb) / 2.0)
            segs_a = segs_for_src(timeline, sa)
            segs_b = segs_for_src(timeline, sb)
            if ex_all and len(matched) >= 2:
                items = []
                for seg in matched:
                    items.extend(
                        _render_extra_items(
                            ex, fonts, W, H, y_center, ovr_dir, timeline,
                            target_seg=seg,
                            eid_override=f"{base_eid}_s{seg['idx']}",
                        )
                    )
            elif len(segs_a) == 1 and len(segs_b) == 1 and segs_a[0]["idx"] < segs_b[0]["idx"]:
                oa_c = src_to_out(timeline, sa, segs_a[0])
                ob_c = src_to_out(timeline, sb, segs_b[0])
                items = _render_extra_items(
                    ex, fonts, W, H, y_center, ovr_dir, timeline,
                    eid_override=base_eid,
                    out_span_override=(oa_c, ob_c) if (oa_c is not None and ob_c is not None) else None,
                )
            elif matched:
                items = _render_extra_items(ex, fonts, W, H, y_center, ovr_dir, timeline, target_seg=matched[0], eid_override=base_eid)
            else:
                items = _render_extra_items(ex, fonts, W, H, y_center, ovr_dir, timeline, eid_override=base_eid)
        for it in items:
            for ch in ban_chars:
                if ch in it.get("text", ""):
                    errors.append(f"Banned character {ch!r} in overlay {it['id']}: {it['text']}")
        extras_rendered.extend(items)

    emph_cnt = sum(1 for s in subs if s["style"] in ("bold", "red", "center_big"))
    emph_pct = round(emph_cnt / len(subs) * 100.0, 1) if subs else 0.0
    emph_range = ccfg.get("emphasis_range")
    if subs and isinstance(emph_range, list) and len(emph_range) == 2:
        lo, hi = float(emph_range[0]), float(emph_range[1])
        if not (lo <= emph_pct <= hi):
            warnings.append(f"Emphasis ratio {emph_pct}% is outside configured range [{lo:.0f}%, {hi:.0f}%]")

    widths.sort(reverse=True)
    return {
        "subs": subs,
        "extras": extras_rendered,
        "fonts": fonts["paths"],
        "y_center": y_center,
        "count": len(subs),
        "emphasis_count": emph_cnt,
        "emphasis_pct": emph_pct,
        "top_widest": [{"idx": i, "width_px": round(w, 1), "text": t} for w, i, t in widths[:5]],
        "errors": errors,
        "warnings": warnings,
    }
