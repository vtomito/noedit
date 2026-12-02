# Built-in Caption & Overlay Styles

`NoEdit` renders all captions and overlays as crisp RGBA PNGs via Pillow and composites them natively with FFmpeg. No `libass` or `drawtext` build flags are required.

![NoEdit built-in styles overview](styles-overview.png)

---

## 1. Main Captions (`captions.items[]`)

Configure global defaults under `captions`:

| Option | Values | Default | Description |
| --- | --- | --- | --- |
| `box_style` | `"auto"`, `"box"`, `"clean"` | `"auto"` | `"auto"` uses a flat dark box for `normal`/`bold` and boxless shadowed text for `red`. `"box"` boxes all styles; `"clean"` renders all boxless. |
| `red_color` | Hex string | `"#FF4F42"` | Accent color used for `red` and `center_big` highlights. |
| `y_center` | Integer (px) | Auto (`88%` 16:9, `76%` 9:16) | Vertical center of main captions. |

### Built-in `style` values

| Style | Behavior | Example JSON |
| --- | --- | --- |
| `normal` | Clean flat dark box with regular font. Adding `highlight` bolds and underlines that phrase. | `{"src_a": 2.0, "src_b": 4.5, "text": "Keep shipping every week", "style": "normal", "highlight": "every week"}` |
| `bold` | Clean flat dark box with heavier weight for key sentences. | `{"src_a": 4.6, "src_b": 7.0, "text": "Consistency beats perfection", "style": "bold"}` |
| `red` | Boxless (in `auto` mode) punchy emphasis. With `highlight`, only the target word enlarges in red along a matched baseline. | `{"src_a": 7.2, "src_b": 9.5, "text": "Just publish more often", "style": "red", "highlight": "publish more"}` |
| `center_big` | Full-frame dim backdrop with large centered callout and underlined red highlight. | `{"src_a": 10.0, "src_b": 12.2, "text": "100 videos in one month", "style": "center_big", "highlight": "100 videos"}` |

Optional `label` field renders a clean boxless context tag (for example speaker name or `Q.`/`A.`) directly above the main subtitle with soft shadow and outline.

---

## 2. Secondary Overlays (`captions.extras[]`)

### `emotion` (Boxless Reaction Callout)
Handwritten/display callout rendered without a box using soft drop shadow and dark outline (`boxed: true` optional).

```json
{
  "id": "emo_1",
  "kind": "emotion",
  "src_a": 5.0,
  "src_b": 7.0,
  "text": "(seriously?)",
  "pos": [1260, 340],
  "color": "#9ED2FF"
}
```

### `quote_card` (Sharp Corner Frame, Outline, or Boxless Footnote)
Supports 1 to N lines (or body-only without a header) with automatic volume-aware padding. Starting `header` with `*` automatically renders the asterisk as a clean top-aligned superscript footnote mark.

- **Themes (`theme`)**: `"white"`, `"gold"`, `"cream"`, `"black_dark"` (dark translucent box + black corners), `"black_light"` (light frost box + black corners), `"outline_dark"`, `"outline_gold"`, `"outline_light"`
- **Frames (`frame`)**: `"corners"` (thin 2px sharp L-corners), `"outline"` (sharp 1px border), `"none"` (boxless footnote)
- **Header separation (`header_style`)**: `"micro"` (default small tracked eyebrow), `"rule"` (1px divider), `"accent"` (short 34px underline), `"space"` (whitespace hierarchy)

```json
{
  "id": "note_1",
  "kind": "quote_card",
  "theme": "white",
  "frame": "corners",
  "header_style": "micro",
  "src_a": 8.0,
  "src_b": 12.0,
  "header": "*NoEdit",
  "lines": ["Declarative FFmpeg engine", "Built for AI coding agents"],
  "pos": [1260, 96]
}
```

### `editorial_card` (Card-News & Comparison Stack)
Clean sharp-edged centered cards ideal for single callouts or multi-card comparisons (for example Bad vs Good examples). Add `src_t` (or `out_t`) to each item in `cards` to reveal cards sequentially as the speaker talks.

- **Themes (`theme`)**: `"light"` (default white card + 1px gray border), `"dark"` (charcoal card + light-gray 1px border)
- **Header tones (`tone`)**: `"bad"` (crimson), `"good"` (forest green), `"accent"` (blue), `"neutral"` (charcoal/white), or custom `color`
- **Backdrop (`dim`)**: `true` to dim the video behind centered cards, `false` for side placement with `pos`

```json
{
  "id": "cmp_1",
  "kind": "editorial_card",
  "theme": "light",
  "dim": true,
  "src_a": 14.0,
  "src_b": 20.0,
  "cards": [
    {"header": "(Bad Example)", "lines": ["\"Our bread is really tasty!\""], "tone": "bad", "src_t": 14.0},
    {"header": "(Good Example)", "lines": ["\"I can't move out of this neighborhood\"", "- Regular customer review"], "tone": "good", "src_t": 16.5}
  ]
}
```

### `chapter_title` (Chapter Headings & Section Bridges)
Clean boxless chapter heading supporting three modes:
- `"persistent"` (default): Subtle top-left chapter indicator (`02 | Title`) that stays unobtrusive across a full chapter.
- `"brief"`: Crisp top-left two-line one-shot heading (`02` above bold title) for 3 to 4 second chapter intros.
- `"bridge"`: Centered dimmed section title placed at 62% height (keeping speaker eyes unobstructed) for 1.5 to 2 second transitions.

```json
{
  "id": "ch_2",
  "kind": "chapter_title",
  "mode": "persistent",
  "number": "02",
  "title": "Why consistency wins",
  "src_a": 32.0,
  "src_b": 68.0
}
```

### `repeat_counter` (Incremental Counter)
Boxless punchy counter that scales up smoothly on each repetition (`scale_step`, `max_scale`, optional `boxed: true`).

```json
{
  "id": "cnt_1",
  "kind": "repeat_counter",
  "src_a": 21.0,
  "src_b": 25.0,
  "steps": [
    {"src_t": 21.0, "text": "Really x1"},
    {"src_t": 22.3, "text": "Really x2"},
    {"src_t": 23.6, "text": "Really x3"}
  ]
}
```

### `stretch` (Progressive Repeating Text)
Centered boxless text that stretches character-by-character across the duration (`head`, `unit`, `tail`, `count`, `hold_sec`).

### `typing` & `enumerate` (Left-Anchored Growing Box)
Locks the left start edge so the final phrase lands dead-center on screen, while the flat background box grows rightward step-by-step without shifting earlier words. Works with any number of steps (2, 3, 4, 5+).

```json
{
  "id": "enum_1",
  "kind": "enumerate",
  "src_a": 26.0,
  "src_b": 30.0,
  "steps": [
    {"src_t": 26.0, "text": "Plan"},
    {"src_t": 27.2, "text": "Shoot"},
    {"src_t": 28.4, "text": "Edit"}
  ]
}
```

---

## 한국어 요약

- **본 자막 (`normal`, `bold`, `red`, `center_big`)**: 기본(`box_style: "auto"`)은 일반/굵은 자막에 플랫 다크 박스를 쓰고, 빨간 강조(`red`)와 카운터(`repeat_counter`)는 배경 박스 없이 깔끔한 외곽선/그림자로 얹습니다.
- **설명과 주석 (`quote_card`)**: 직각 얇은 코너/1px 외곽선/박스 없는 순수 각주(`frame`), 8종 테마(`white`, `gold`, `cream`, `black_dark`, `black_light`, `outline_dark`, `outline_gold`, `outline_light`), 4종 제목 분리(`micro`, `rule`, `accent`, `space`), 글자 양별 자동 여백, `*` 시작 시 자동 위첨자 각주를 지원합니다.
- **카드뉴스 비교 (`editorial_card`)**: 단독 카드 또는 2장 이상 비교 스택, `src_t` 순차 등장, 라이트/다크 테마, 중앙 딤 또는 옆 배치를 지원합니다.
- **챕터 소제목과 문맥 태그 (`chapter_title`, `label`)**: 좌상단 상시 은은 유지(`persistent`), 좌상단 1회성 선명(`brief`), 중앙 62% 장 제목(`bridge`) 3종을 지원하며, 본 자막 위 `label`은 박스 없는 짧은 화자/Q&A 태그로 렌더됩니다.
- **순차 나열 (`typing`, `enumerate`)**: 마지막 단계가 영상 정중앙에 오도록 왼쪽 시작점을 고정한 채, 단어가 붙을 때마다 박스 오른쪽만 자연스럽게 늘어납니다.
