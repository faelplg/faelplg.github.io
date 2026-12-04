"""Contrast of the fael.tech semantic tokens, light and dark.

    python3 tools/check-ft-a11y-tokens.py
    python3 tools/check-ft-a11y-tokens.py path/to/tokens.css

Exits 1 if any of these fails, and a pair that cannot be resolved to two hex
colors counts as a failure (no SKIP):
- text (WCAG 1.4.3, 4.5:1): fg, fg-muted and accent on bg, bg-raised and
  bg-sunken; on-accent on accent;
- control border (WCAG 1.4.11, 3:1): --ft-line-control on bg, bg-raised and
  bg-sunken. The token lives in the semantic layer as
  light-dark(var(--ft-<primitive>), var(--ft-<primitive>)), and both
  primitives are hex values in the primitives layer.

--ft-line and --ft-line-strong on bg are printed for reference and do not fail
the check: they are decorative lines, below 3:1 on purpose.

Copied from fael-tech-design-system/tools/check-ft-a11y-tokens.py; only the
usage paths above changed. It reads this site's brand/tokens.css, the exact copy
of the design system file.

Adapted from the Cdo audit scripts contrast.py (the WCAG ratio) and semantic.py
(light-dark() resolution); unlike semantic.py, it also measures bg-sunken.
"""
import pathlib
import re
import sys

TOKENS = pathlib.Path(__file__).resolve().parent.parent / "brand" / "tokens.css"
PREFIX = "ft"
THEMES = ("light", "dark")
SEMANTICS = re.compile(r"═+\s*2\.\s*Semantics")
BACKGROUNDS = ("bg", "bg-raised", "bg-sunken")

TEXT = [(fg, bg) for fg in ("fg", "fg-muted", "accent") for bg in BACKGROUNDS] + [("on-accent", "accent")]
CONTROL = [("line-control", bg) for bg in BACKGROUNDS]
REFERENCE = [("line", "bg"), ("line-strong", "bg")]
MIN = {"text": 4.5, "ui": 3.0}


def luminance(hex_color):
    h = hex_color.lstrip("#")
    channel = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(int(h[i:i + 2], 16) / 255) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def split_top_level(value):
    """light-dark(a, b) -> (a, b), with commas inside parentheses kept."""
    depth = 0
    for i, c in enumerate(value):
        depth += {"(": 1, ")": -1}.get(c, 0)
        if c == "," and depth == 0:
            return value[:i].strip(), value[i + 1:].strip()
    return None


def load(css):
    """Custom properties of each layer: (primitives, semantics), comments removed."""
    marker = SEMANTICS.search(css)
    if not marker:
        raise ValueError("tokens.css has no '2. Semantics' section")
    strip = lambda text: re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    pattern = re.compile(r"--(%s-[\w-]+)\s*:\s*([^;]+);" % PREFIX)
    layer = lambda text: {m.group(1): m.group(2).strip() for m in pattern.finditer(strip(text))}
    # The marker sits inside a comment, so split before stripping
    return layer(css[:marker.start()]), layer(css[marker.end():])


def resolve(tokens, name, theme, depth=0):
    """Hex color of a token in one theme, or None if it does not resolve to one."""
    value = tokens.get(name)
    if value is None or depth > 10:
        return None
    m = re.fullmatch(r"light-dark\((.+)\)", value, re.S)
    if m:
        parts = split_top_level(m.group(1))
        if not parts:
            return None
        value = parts[0] if theme == "light" else parts[1]
    m = re.fullmatch(r"var\(--([\w-]+)\)", value)
    if m:
        return resolve(tokens, m.group(1), theme, depth + 1)
    return value.upper() if re.fullmatch(r"#[0-9A-Fa-f]{6}", value) else None


def control_structure(primitives, semantics):
    """Problems with where --ft-line-control and its primitives are declared."""
    name = f"{PREFIX}-line-control"
    if name in primitives:
        return [f"--{name} is declared in the primitives layer; it belongs in the semantic layer"]
    value = semantics.get(name)
    if value is None:
        return [f"--{name} is missing from the semantic layer"]
    m = re.fullmatch(r"light-dark\(\s*var\(--([\w-]+)\)\s*,\s*var\(--([\w-]+)\)\s*\)", value)
    if not m:
        return [f"--{name} is not light-dark(var(--primitive), var(--primitive)): {value}"]
    out = []
    for primitive in m.groups():
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", primitives.get(primitive, "")):
            out.append(f"--{primitive} (used by --{name}) is not a hex value in the primitives layer")
    return out


def check(css):
    """(lines to print, number of failures)."""
    primitives, semantics = load(css)
    tokens = {**primitives, **semantics}
    lines, failures = [], 0
    for problem in control_structure(primitives, semantics):
        lines.append(f"FAIL {problem}")
        failures += 1
    groups = [("text", TEXT, True), ("ui", CONTROL, True), ("ui", REFERENCE, False)]
    for theme in THEMES:
        lines.append(f"## {theme}")
        for kind, pairs, gating in groups:
            for fg, bg in pairs:
                a = resolve(tokens, f"{PREFIX}-{fg}", theme)
                b = resolve(tokens, f"{PREFIX}-{bg}", theme)
                if not a or not b:
                    status = "FAIL" if gating else "INFO"
                    lines.append(f"  {status} {fg} on {bg}: token missing or not a hex color")
                    failures += gating
                    continue
                r = ratio(a, b)
                passed = r >= MIN[kind]
                status = ("PASS" if passed else "FAIL") if gating else "INFO"
                failures += gating and not passed
                note = "" if gating else " (reference only, decorative line)"
                lines.append(f"  {status} {fg} {a} on {bg} {b}: {r:.2f}:1 (min {MIN[kind]} {kind}){note}")
    return lines, failures


def main(argv):
    path = pathlib.Path(argv[1]) if len(argv) > 1 else TOKENS
    lines, failures = check(path.read_text())
    print("\n".join(lines))
    print(f"\n{failures} failure(s)" if failures else "\nok: text pairs at 4.5:1 and --ft-line-control at 3:1, light and dark")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
