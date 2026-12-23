#!/usr/bin/env python3
"""Build assets/demo.gif from the real demo run (samples/birthday-dinner-walk.txt -> tests/runs/demo.md). Needs Pillow."""
import re
import textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
W, H, PAD = 900, 560, 26
BG, INK, HEAD, ACC, RED, MUTED = (248, 247, 243), (34, 34, 30), (58, 84, 96), (58, 84, 96), (170, 60, 40), (116, 114, 106)
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
f, fb, fh, fs, fm = (ImageFont.truetype(SANS, 17), ImageFont.truetype(BOLD, 17), ImageFont.truetype(BOLD, 24),
                     ImageFont.truetype(SANS, 14), ImageFont.truetype(MONO, 15))
PILL = "Voice Note Janitor  |  rambling voice note in, tasks + decisions out"


def clean(s):
    s = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]", "", s)
    return s.replace("**", "").replace("*", "").replace("`", "").replace("→", "->").strip()


def base(title):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 46], fill=HEAD)
    d.text((PAD, 12), PILL, font=fb, fill=(255, 255, 255))
    if title:
        d.text((PAD, 60), title, font=fh, fill=HEAD)
    return im, d


def text_frame(title, lines, mono=False, foot="Made-up sample data. Real run of the skill."):
    im, d = base(title)
    y = 102
    for color, bold, text in lines:
        for i, part in enumerate(textwrap.wrap(clean(text), 88 if mono else 82) or [""]):
            if y > H - 50:
                break
            d.text((PAD, y), part, font=fm if mono else (fb if bold and i == 0 else f), fill=color)
            y += 21 if mono else 22
        y += 4
    d.text((PAD, H - 28), foot, font=fs, fill=MUTED)
    return im


def section(run, emoji):
    m = re.search(rf"#### {emoji}[^\n]*\n(.*?)(?=\n#### |\Z)", run, re.S)
    return m.group(1).strip() if m else ""


def rows(block):
    out = []
    for l in block.splitlines():
        if l.startswith("|") and not re.match(r"^\|\s*:?-", l) and "Who" not in l:
            cells = [c.strip() for c in l.strip("|").split("|")]
            out.append(f"{cells[0]}  ({cells[1]}, {cells[2]})" if len(cells) >= 3 else l)
        elif l.startswith("- "):
            out.append(l)
    return out


def main():
    run = (ROOT / "tests" / "runs" / "demo.md").read_text()
    note = (ROOT / "samples" / "birthday-dinner-walk.txt").read_text().splitlines()
    frames = [text_frame("The voice note (as the phone typed it)", [(INK, False, l) for l in note[:9]], mono=True,
                         foot='"clean up my voice note, what do I actually have to do"')]
    dur = [5200]
    fixes = [l for l in section(run, "🔁").splitlines() if l.startswith("- ")]
    frames.append(text_frame("What changed mid-note", [(RED if i == 0 else INK, i == 0, l) for i, l in enumerate(fixes)])); dur.append(6500)
    todo = rows(section(run, "📋"))
    frames.append(text_frame("To do", [(INK, False, l) for l in todo[:9]])); dur.append(8000)
    gist = section(run, "🧹").splitlines()
    ideas = [l for l in section(run, "💡").splitlines() if l.startswith("- ")]
    frames.append(text_frame("The gist, and the idea under the couch", [(ACC, True, l) for l in gist if l.strip()] + [(INK, False, "")]
                             + [(INK, False, l) for l in ideas[:3]]
                             + [(MUTED, False, "Every task keeps the quote it came from. It drafts; it never sends.")])); dur.append(7500)
    out = ROOT / "assets" / "demo.gif"
    frames[0].save(out, save_all=True, append_images=frames[1:], duration=dur, loop=0, optimize=True)
    frames[1].save(ROOT / "assets" / "demo-changes-frame.png")
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
