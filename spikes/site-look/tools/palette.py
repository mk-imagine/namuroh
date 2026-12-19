"""Derive each candidate's color tokens from colors sampled in the two
reference paintings, check WCAG contrast, and write each candidate's
tokens.css plus a contrast report.

Sampling (tools/sample.py, run in python:3.12-slim with Pillow) gave the
SOURCES below. Each token keeps a source's OKLCH hue, and sets lightness
(and sometimes chroma) so the pair it serves meets WCAG AA. Stdlib only:
    python3 tools/palette.py
"""
import json
import textwrap
import math
import pathlib

HERE = pathlib.Path(__file__).resolve().parent.parent

# Sampled from the paintings: median of the top pixels in a region, by a
# score (see tools/sample.py). 5 = ink landscape on paper, 6 = court painting.
SOURCES = {
    "paper5":     ("#bfb5a5", "5.jpg, open paper above the mountains"),
    "mat5":       ("#e8eae0", "5.jpg, the mounting paper's border"),
    "ink5":       ("#2d271d", "5.jpg, darkest strokes of the calligraphy"),
    "pine5":      ("#38362e", "5.jpg, pine needles"),
    "wash5":      ("#6b6a67", "5.jpg, distant mountain ink wash"),
    "stone5":     ("#6a7675", "5.jpg, bluest stone wash on the rocks"),
    "seal5":      ("#b58c77", "5.jpg, the seal under the signature (faded; not used: its hue has drifted toward the paper)"),
    "silk6":      ("#bca380", "6.jpg, silk in the calligraphy field"),
    "ink6":       ("#4c3a24", "6.jpg, darkest strokes of the calligraphy"),
    "malachite6": ("#799673", "6.jpg, greenest malachite on the ridges"),
    "azurite6":   ("#557b89", "6.jpg, bluest azurite on the peaks"),
    "vermilion6": ("#9f554b", "6.jpg, the red cord holding the gold chest"),
}


# --- color math: sRGB <-> OKLab/OKLCH -------------------------------------
def _lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _gam(c):
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def hex_to_rgb(h):
    return tuple(int(h[i:i + 2], 16) / 255 for i in (1, 3, 5))


def rgb_to_hex(rgb):
    return "#%02x%02x%02x" % tuple(round(min(1, max(0, c)) * 255) for c in rgb)


def to_oklch(h):
    r, g, b = (_lin(c) for c in hex_to_rgb(h))
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l, m, s = (math.copysign(abs(v) ** (1 / 3), v) for v in (l, m, s))
    L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s
    A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return L, math.hypot(A, B), math.degrees(math.atan2(B, A)) % 360


def from_oklch(L, C, H):
    A, B = C * math.cos(math.radians(H)), C * math.sin(math.radians(H))
    l = (L + 0.3963377774 * A + 0.2158037573 * B) ** 3
    m = (L - 0.1055613458 * A - 0.0638541728 * B) ** 3
    s = (L - 0.0894841775 * A - 1.2914855480 * B) ** 3
    r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    b = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return r, g, b


def derive(src, L, C=None):
    """The source's hue at lightness L; chroma C (absolute) or the source's,
    reduced until the color is inside sRGB."""
    _, c0, h = to_oklch(SOURCES[src][0])
    c = c0 if C is None else C
    while c > 0:
        rgb = from_oklch(L, c, h)
        if all(-1e-6 <= v <= 1 + 1e-6 for v in rgb):
            break
        c -= 0.002
    return rgb_to_hex(tuple(_gam(max(0, v)) for v in from_oklch(L, max(c, 0), h)))


def luminance(h):
    r, g, b = (_lin(c) for c in hex_to_rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# --- the candidates ---------------------------------------------------------
# role: (source, L, C). Roles are the color tokens' names, --color-<role>.
CANDIDATES = {
    "a": {
        "name": "Hanji and ink",
        "fonts": ("serif", "sans"),  # headings, body
        # Character: a double rule under the top bar, like a mounting's edge.
        "extra": {
            "header-rule": "3px double var(--color-border)",
            "header-band": "none",
            "header-band-size": "0",
            "quote-rule": "var(--rule-thick) solid var(--color-rule)",
            "seal-shape": "var(--radius-sm)",
        },
        "light": {
            "bg": ("paper5", 0.965, 0.012), "surface": ("paper5", 0.93, 0.016),
            "rule": ("paper5", 0.82, 0.022), "border": ("wash5", 0.56, 0.006),
            "text": ("ink5", 0.25, None), "muted": ("ink5", 0.46, 0.018),
            "link": ("vermilion6", 0.47, 0.13), "link-hover": ("vermilion6", 0.36, 0.11),
            "accent": ("vermilion6", 0.47, 0.13), "on-accent": ("paper5", 0.98, 0.008),
            "focus": ("vermilion6", 0.52, 0.15),
            "seal": ("vermilion6", 0.50, 0.14), "on-seal": ("paper5", 0.97, 0.01),
            "error-bg": ("vermilion6", 0.94, 0.03), "error-text": ("vermilion6", 0.36, 0.10),
            "ok": ("stone5", 0.42, 0.03),
        },
        "dark": {
            "bg": ("ink5", 0.21, 0.012), "surface": ("ink5", 0.255, 0.014),
            "rule": ("ink5", 0.36, 0.016), "border": ("wash5", 0.58, 0.006),
            "text": ("paper5", 0.91, 0.018), "muted": ("paper5", 0.74, 0.02),
            "link": ("vermilion6", 0.76, 0.10), "link-hover": ("vermilion6", 0.86, 0.06),
            "accent": ("vermilion6", 0.72, 0.11), "on-accent": ("ink5", 0.20, 0.012),
            "focus": ("vermilion6", 0.76, 0.12),
            "seal": ("vermilion6", 0.52, 0.13), "on-seal": ("paper5", 0.96, 0.01),
            "error-bg": ("vermilion6", 0.28, 0.05), "error-text": ("vermilion6", 0.86, 0.06),
            "ok": ("stone5", 0.80, 0.035),
        },
    },
    "b": {
        "name": "Mineral",
        "fonts": ("sans", "sans"),
        # Character: a malachite band under the top bar, azurite links.
        "extra": {
            "header-rule": "var(--rule-thick) solid var(--color-accent)",
            "header-band": "none",
            "header-band-size": "0",
            "quote-rule": "var(--rule-thick) solid var(--color-link)",
            "seal-shape": "var(--radius-sm)",
        },
        "light": {
            "bg": ("silk6", 0.965, 0.018), "surface": ("silk6", 0.93, 0.024),
            "rule": ("silk6", 0.83, 0.03), "border": ("azurite6", 0.56, 0.03),
            "text": ("ink6", 0.27, 0.035), "muted": ("ink6", 0.47, 0.03),
            "link": ("azurite6", 0.46, 0.075), "link-hover": ("malachite6", 0.42, 0.08),
            "accent": ("malachite6", 0.44, 0.08), "on-accent": ("silk6", 0.98, 0.01),
            "focus": ("azurite6", 0.52, 0.09),
            "seal": ("vermilion6", 0.50, 0.13), "on-seal": ("silk6", 0.97, 0.012),
            "error-bg": ("vermilion6", 0.94, 0.03), "error-text": ("vermilion6", 0.38, 0.10),
            "ok": ("malachite6", 0.42, 0.08),
        },
        "dark": {
            "bg": ("azurite6", 0.22, 0.022), "surface": ("azurite6", 0.265, 0.026),
            "rule": ("azurite6", 0.37, 0.03), "border": ("azurite6", 0.60, 0.04),
            "text": ("silk6", 0.92, 0.02), "muted": ("silk6", 0.76, 0.025),
            "link": ("azurite6", 0.80, 0.07), "link-hover": ("malachite6", 0.86, 0.08),
            "accent": ("malachite6", 0.76, 0.09), "on-accent": ("azurite6", 0.20, 0.02),
            "focus": ("malachite6", 0.82, 0.10),
            "seal": ("vermilion6", 0.54, 0.13), "on-seal": ("silk6", 0.96, 0.012),
            "error-bg": ("vermilion6", 0.29, 0.05), "error-text": ("vermilion6", 0.86, 0.06),
            "ok": ("malachite6", 0.82, 0.08),
        },
    },
    "c": {
        "name": "Stone and pine, on manuscript paper",
        "fonts": ("sans", "sans"),
        # Character: a strip of wongoji (manuscript-paper) squares under the
        # top bar: a ruler, a grid to learn to write on. Pure CSS gradients.
        "extra": {
            "header-rule": "var(--rule-thin) solid var(--color-border)",
            "header-band": ("linear-gradient(90deg, var(--color-rule) 1px, transparent 1px) 0 0 / 0.75rem 100%, "
                            "linear-gradient(var(--color-rule) 1px, transparent 1px) 0 0 / 100% 0.75rem"),
            "header-band-size": "0.75rem",
            "quote-rule": "var(--rule-thick) solid var(--color-accent)",
            "seal-shape": "0",
        },
        "light": {
            "bg": ("mat5", 0.97, 0.008), "surface": ("mat5", 0.935, 0.012),
            "rule": ("stone5", 0.86, 0.016), "border": ("stone5", 0.55, 0.02),
            "text": ("pine5", 0.24, None), "muted": ("pine5", 0.46, 0.012),
            "link": ("stone5", 0.44, 0.045), "link-hover": ("pine5", 0.26, 0.02),
            "accent": ("stone5", 0.40, 0.04), "on-accent": ("mat5", 0.98, 0.006),
            "focus": ("vermilion6", 0.52, 0.15),
            "seal": ("vermilion6", 0.50, 0.14), "on-seal": ("mat5", 0.97, 0.008),
            "error-bg": ("vermilion6", 0.94, 0.03), "error-text": ("vermilion6", 0.38, 0.10),
            "ok": ("stone5", 0.42, 0.04),
        },
        "dark": {
            "bg": ("stone5", 0.215, 0.01), "surface": ("stone5", 0.26, 0.012),
            "rule": ("stone5", 0.34, 0.014), "border": ("stone5", 0.60, 0.02),
            "text": ("mat5", 0.92, 0.008), "muted": ("mat5", 0.75, 0.01),
            "link": ("stone5", 0.82, 0.045), "link-hover": ("mat5", 0.96, 0.008),
            "accent": ("stone5", 0.80, 0.045), "on-accent": ("wash5", 0.20, 0.008),
            "focus": ("vermilion6", 0.74, 0.12),
            "seal": ("vermilion6", 0.54, 0.13), "on-seal": ("mat5", 0.96, 0.008),
            "error-bg": ("vermilion6", 0.28, 0.05), "error-text": ("vermilion6", 0.86, 0.06),
            "ok": ("stone5", 0.82, 0.045),
        },
    },
}


# D, the blend that was decided on: C's structure (one interactive color
# family, the wongoji strip, square corners and seal), B's warm silk ground
# and ink-brown text, A's serif headings. Links and buttons in azurite and an
# azurite night are the main option; the two variants after it exist only
# for the comparison screenshots.
_D_EXTRA = {
    "header-rule": "var(--rule-thin) solid var(--color-border)",
    "header-band": ("linear-gradient(90deg, var(--color-rule) 1px, transparent 1px) 0 0 / 0.75rem 100%, "
                    "linear-gradient(var(--color-rule) 1px, transparent 1px) 0 0 / 100% 0.75rem"),
    "header-band-size": "0.75rem",
    "quote-rule": "var(--rule-thick) solid var(--color-accent)",
    "seal-shape": "0",
}
_D_LIGHT = {
    # Ground and text, as B.
    "bg": ("silk6", 0.965, 0.018), "surface": ("silk6", 0.93, 0.024),
    "rule": ("silk6", 0.83, 0.03), "border": ("azurite6", 0.56, 0.03),
    "text": ("ink6", 0.27, 0.035), "muted": ("ink6", 0.47, 0.03),
    # One interactive family: azurite for links and buttons alike.
    "link": ("azurite6", 0.46, 0.075), "link-hover": ("azurite6", 0.35, 0.065),
    "accent": ("azurite6", 0.42, 0.07), "on-accent": ("silk6", 0.98, 0.01),
    # The seal red: the sole warm accent, for the seal and focus.
    "focus": ("vermilion6", 0.52, 0.15),
    "seal": ("vermilion6", 0.50, 0.13), "on-seal": ("silk6", 0.97, 0.012),
    "error-bg": ("vermilion6", 0.94, 0.03), "error-text": ("vermilion6", 0.38, 0.10),
    "ok": ("malachite6", 0.42, 0.08),
}
_D_DARK = {
    # B's azurite night.
    "bg": ("azurite6", 0.22, 0.022), "surface": ("azurite6", 0.265, 0.026),
    "rule": ("azurite6", 0.37, 0.03), "border": ("azurite6", 0.60, 0.04),
    "text": ("silk6", 0.92, 0.02), "muted": ("silk6", 0.76, 0.025),
    "link": ("azurite6", 0.80, 0.07), "link-hover": ("azurite6", 0.89, 0.045),
    "accent": ("azurite6", 0.78, 0.07), "on-accent": ("azurite6", 0.20, 0.02),
    "focus": ("vermilion6", 0.74, 0.12),
    "seal": ("vermilion6", 0.54, 0.13), "on-seal": ("silk6", 0.96, 0.012),
    "error-bg": ("vermilion6", 0.29, 0.05), "error-text": ("vermilion6", 0.86, 0.06),
    "ok": ("malachite6", 0.82, 0.08),
}
CANDIDATES["d"] = {
    "name": "Silk, azurite and seal (the blend)", "fonts": ("serif-d", "sans"),
    "extra": _D_EXTRA, "light": _D_LIGHT, "dark": _D_DARK,
}
# Comparison: C's stone blue-green links on D's warm paper (light only).
CANDIDATES["d-stone"] = {
    "dir": "d/compare-stone-links", "name": "D with stone blue-green links", "fonts": ("serif-d", "sans"),
    "extra": _D_EXTRA, "dark": _D_DARK,
    "light": {**_D_LIGHT, "border": ("stone5", 0.55, 0.02),
              "link": ("stone5", 0.44, 0.045), "link-hover": ("stone5", 0.33, 0.04),
              "accent": ("stone5", 0.40, 0.04)},
}
# Comparison: C's slate night under D (dark only), links kept azurite.
CANDIDATES["d-slate"] = {
    "dir": "d/compare-slate-night", "name": "D with the slate night", "fonts": ("serif-d", "sans"),
    "extra": _D_EXTRA, "light": _D_LIGHT,
    "dark": {**_D_DARK, "bg": ("stone5", 0.215, 0.01), "surface": ("stone5", 0.26, 0.012),
             "rule": ("stone5", 0.34, 0.014), "border": ("stone5", 0.60, 0.02),
             "on-accent": ("stone5", 0.20, 0.01)},
}

# (foreground, background, minimum, what it is). 4.5 for text, 3 for UI
# boundaries and focus indicators (WCAG 1.4.3, 1.4.11, 2.4.13's 3:1).
PAIRS = [
    ("text", "bg", 4.5, "body text"),
    ("text", "surface", 4.5, "code and quotes"),
    ("muted", "bg", 4.5, "secondary text"),
    ("muted", "surface", 4.5, "secondary text on surface"),
    ("link", "bg", 4.5, "links"),
    ("link", "surface", 4.5, "links on surface"),
    ("link-hover", "bg", 4.5, "hovered links"),
    ("on-accent", "accent", 4.5, "primary button text"),
    ("accent", "bg", 3.0, "primary button against page"),
    ("border", "bg", 3.0, "input and button borders"),
    ("focus", "bg", 3.0, "focus ring"),
    ("focus", "surface", 3.0, "focus ring on surface"),
    ("on-seal", "seal", 4.5, "seal mark"),
    ("error-text", "error-bg", 4.5, "error notice"),
    ("ok", "bg", 4.5, "status text"),
    ("ok", "surface", 4.5, "status notice"),
    ("focus", "error-bg", 3.0, "focus ring inside an error notice"),
    ("link", "error-bg", 4.5, "link inside an error notice"),
]

FONTS = {
    "sans": 'system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans", "Apple SD Gothic Neo", "Malgun Gothic", "Noto Sans KR", sans-serif',
    # D's heading stack, per platform: Iowan Old Style and Charter (macOS,
    # iOS), Sitka Text and Cambria (Windows), Georgia (macOS, Windows),
    # Noto Serif (Android, most Linux), DejaVu and Liberation Serif (Linux);
    # then Hangul serifs (Myeongjo) for Korean text, then the generic serif.
    "serif-d": ('"Iowan Old Style", Charter, "Sitka Text", Cambria, Georgia, "Noto Serif", '
                '"DejaVu Serif", "Liberation Serif", "Noto Serif KR", AppleMyungjo, "Nanum Myeongjo", '
                'Batang, serif'),
    "serif": '"Iowan Old Style", "Palatino Linotype", Palatino, "Noto Serif", "Apple Myungjo", "Noto Serif KR", Georgia, serif',
    "mono": 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace',
}

SHARED = """
  /* Type: system stacks only, no web fonts. */
  --font-body: {body};
  --font-heading: {heading};
  --font-mono: {mono};
  --leading-body: 1.6;
  --leading-tight: 1.25;
  /* A modular scale, ratio 1.2, from a fluid base. */
  --text-base: clamp(1rem, 0.96rem + 0.2vw, 1.0625rem);
  --text-sm: calc(var(--text-base) / 1.2);
  --text-xs: calc(var(--text-base) / 1.44);
  --text-lg: calc(var(--text-base) * 1.2);
  --text-xl: calc(var(--text-base) * 1.44);
  --text-2xl: calc(var(--text-base) * 1.728);
  --text-3xl: calc(var(--text-base) * 2.074);

  /* Space: one step = 0.25rem. */
  --space-1: 0.25rem;
  --space-2: 0.5rem;
  --space-3: 0.75rem;
  --space-4: 1rem;
  --space-5: 1.5rem;
  --space-6: 2rem;
  --space-7: 3rem;
  --space-8: 4rem;

  /* Widths. */
  --measure: 70ch;
  --frame-wide: 92rem;
  --gutter: clamp(1rem, 4vw, 2.5rem);

  /* Radii: nearly square, like a seal or a cut block. */
  --radius-sm: 2px;
  --radius-md: 4px;

  /* Rules. */
  --rule-thin: 1px;
  --rule-thick: 3px;
  --focus-width: 3px;
  --focus-offset: 2px;

  /* Motion: every transition reads these, so reduced motion is one switch. */
  --duration-instant: 0ms;
  --duration-fast: 120ms;
  --duration-medium: 240ms;
  --duration-slow: 480ms;
  --ease-standard: cubic-bezier(0.2, 0, 0, 1);
  --ease-enter: cubic-bezier(0, 0, 0, 1);
  --ease-exit: cubic-bezier(0.3, 0, 1, 1);
"""


def tokens_css(key, cand, colors):
    def block(mode):
        return "\n".join(f"    --color-{r}: {v};" for r, v in colors[mode].items())
    heading, body = cand["fonts"]
    shared = SHARED.format(body=FONTS[body], heading=FONTS[heading], mono=FONTS["mono"])
    shared += "\n  /* This candidate's character. */\n" + "\n".join(
        f"  --{k}: {v};" for k, v in cand["extra"].items())
    return f"""/* Candidate {key.upper()}, "{cand['name']}": design tokens. Generated by
   tools/palette.py from colors sampled in the reference paintings; edit
   there, not here. The one tokens file: everything else reads these. */
@layer tokens {{
  :root {{
    color-scheme: light dark;
{textwrap.indent(shared.strip(chr(10)), "  ")}

    /* Color, light. */
{block("light")}
  }}

  /* Ink-wash night. */
  @media (prefers-color-scheme: dark) {{
    :root {{
{block("dark")}
    }}
  }}

  /* Reduced motion: durations go to zero, so a later animation that reads
     the tokens is still or instant with no extra rule of its own. */
  @media (prefers-reduced-motion: reduce) {{
    :root {{
      --duration-fast: 0ms;
      --duration-medium: 0ms;
      --duration-slow: 0ms;
    }}
  }}
}}
"""


def main():
    report = {}
    for key, cand in CANDIDATES.items():
        colors = {m: {r: derive(*spec) for r, spec in cand[m].items()} for m in ("light", "dark")}
        out = HERE / cand.get("dir", key)
        out.mkdir(parents=True, exist_ok=True)
        (out / "tokens.css").write_text(tokens_css(key, cand, colors))
        rows = []
        for mode in ("light", "dark"):
            for fg, bg, need, what in PAIRS:
                ratio = contrast(colors[mode][fg], colors[mode][bg])
                rows.append({"mode": mode, "pair": f"{fg} on {bg}", "what": what,
                             "fg": colors[mode][fg], "bg": colors[mode][bg],
                             "ratio": round(ratio, 2), "need": need, "pass": ratio >= need})
        report[key] = {"name": cand["name"], "colors": colors,
                       "sources": {r: SOURCES[s[0]] for r, s in cand["light"].items()},
                       "sources_dark": {r: SOURCES[s[0]] for r, s in cand["dark"].items()},
                       "contrast": rows}
        # Links and the error notice must differ clearly in hue, not only in
        # lightness: report the OKLCH hue angle between them.
        for mode in ("light", "dark"):
            h1, h2 = to_oklch(colors[mode]["link"])[2], to_oklch(colors[mode]["error-text"])[2]
            gap = abs(h1 - h2) % 360
            report.setdefault(key, {})
            rows.append({"mode": mode, "pair": "link vs error-text hue", "what": "hue difference, degrees",
                         "fg": colors[mode]["link"], "bg": colors[mode]["error-text"],
                         "ratio": round(min(gap, 360 - gap), 1), "need": 60, "pass": min(gap, 360 - gap) >= 60})
        fails = [r for r in rows if not r["pass"]]
        print(f"{key}: {cand['name']}: {len(rows) - len(fails)}/{len(rows)} pass")
        for r in fails:
            print(f"   FAIL {r['mode']} {r['pair']} {r['ratio']} < {r['need']}")
    (HERE / "contrast.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
