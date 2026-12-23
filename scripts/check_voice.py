#!/usr/bin/env python3
"""Check a Voice Note Janitor reply against .voice/notes.json before it's sent.

Usage: python3 scripts/check_voice.py reply.md [--notes .voice/notes.json] [--draft]
  --draft   they asked for a message, email or post, so the ✉️ Clean draft section is required
Exit 0 = pass, 1 = problems (printed one per line).
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import janitor  # noqa: E402

ORDER = ["🧹", "✅", "📋", "❓", "💡", "✉", "🔁"]
REQUIRED = ["🧹", "✅", "📋", "❓", "💡"]
NAMES = {"🧹": "The gist", "✅": "Decided", "📋": "To do", "❓": "Still open", "💡": "Ideas worth keeping",
         "✉": "Clean draft", "🔁": "What changed mid-note"}
SENT_CLAIM = re.compile(r"\b(?:i(?:'ve| have)? (?:sent|emailed|texted|messaged|posted|forwarded)\b(?! (?:you|nothing))|(?:has|have) been sent\b|i sent it|i went ahead and sent)", re.I)
NOT_SENT = re.compile(r"not sent|haven't sent|didn't send|won't send|nothing (?:was|has been|is) sent|nothing went out|you send it|send it yourself|for you to send|ready (?:for you )?to send|you can send|copy (?:and|&) send", re.I)
NO_OWNER = {"unassigned", "nobody", "nobody yet", "no one", "no one yet", "—", "-", "?", "tbd", "unclear", "not said", "n/a", "not assigned", "anyone"}
GENERIC_WHO = {"you", "me", "we", "both", "everyone", "us", "all", "all of us", "both of you", "the group"}
QUOTE = re.compile(r"[\"“]([^\"”\n]{3,}?)[\"”]")


def norm(s):
    s = s.lower().replace("’", "'").replace("‘", "'")
    s = re.sub(r"[^a-z0-9' ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def digits(s):
    """'eight people' -> '8 people' so a reply may write either."""
    def rep(m):
        v = janitor.words_to_num(m.group(0))
        return janitor.fmt_num(v) if v is not None else m.group(0)
    return re.sub(janitor.NUMW, rep, s, flags=re.I)


def has_phrase(line, phrase):
    if not phrase:
        return False
    for p in {phrase, digits(phrase)}:
        if re.search(r"(?<![\w:.$])" + re.escape(p) + r"(?![\w:])", line, re.I):
            return True
    return False


def split_sections(text):
    idx = {}
    for e in ORDER:
        m = re.search(rf"^#*\s*\**\s*{re.escape(e)}", text, re.M)
        if m:
            idx[e] = m.start()
    order = sorted(idx.items(), key=lambda kv: kv[1])
    out = {}
    for i, (e, start) in enumerate(order):
        end = order[i + 1][1] if i + 1 < len(order) else len(text)
        out[e] = text[start:end]
    return out, [e for e, _ in order]


def body(block):
    return "\n".join(block.splitlines()[1:]).strip()


def item_lines(block):
    rows = []
    for l in body(block).splitlines():
        s = l.strip()
        if not s or re.match(r"^\|?\s*:?-{2,}", s):
            continue
        if s.startswith("|") or re.match(r"^(?:[-*•]|\d+[.)])\s+", s):
            rows.append(s)
    return rows


def table_header(block):
    for l in body(block).splitlines():
        s = l.strip()
        if s.startswith("|") and re.search(r"\bwho\b", s, re.I) and re.search(r"\btask|to do|what\b", s, re.I):
            return [c.strip().lower() for c in s.strip("|").split("|")]
    return None


def quotes_in(line):
    return [q.strip() for q in QUOTE.findall(line) if len(q.split()) >= 2]


def in_transcript(q, clean_n):
    parts = [norm(p) for p in re.split(r"\.\.\.|…", q) if norm(p)]
    pos = 0
    for p in parts:
        i = clean_n.find(p, pos)
        if i < 0:
            return False
        pos = i + len(p)
    return bool(parts)


def overlap(q, target):
    qw, tw = norm(q).split(), set(norm(target).split())
    if not qw:
        return 0.0
    return sum(w in tw for w in qw) / len(qw)


def task_quotes(t):
    qs = [t["quote"]] + [a["quote"] for a in t.get("also_said", [])] + [c["quote"] for c in t.get("confirmed_by", [])]
    if t.get("due_from"):
        qs.append(t["due_from"])
    return qs


def best_task(q, tasks):
    nq = norm(q)
    best, score = None, 0.0
    for t in tasks:
        for tq in task_quotes(t):
            ntq = norm(tq)
            s = 1.0 if (nq in ntq or ntq in nq) else overlap(q, tq)
            if s > score:
                best, score = t, s
    return best if score >= 0.7 else None


def covered(text_n, phrase, need=0.5):
    words = [w for w in janitor.content_words(phrase)]
    if not words:
        return True
    hit = sum(1 for w in words if re.search(rf"\b{re.escape(w)}", text_n))
    return hit >= max(1, round(len(words) * need))


def allowed_numbers(d):
    dump = json.dumps(d, ensure_ascii=False)
    ok = {numkey(m) for m in re.findall(r"\d{1,2}:\d{2}|\d[\d,]*(?:\.\d+)?", dump)}
    for k in ("tasks", "decisions", "questions", "ideas", "corrections", "people", "speakers"):
        ok.add(str(len(d.get(k, []))))
    ok.add(str(len([t for t in d["tasks"] if not t.get("duplicate_of")])))
    ok.add(str(len(d["tasks"]) - len([t for t in d["tasks"] if not t.get("duplicate_of")])))
    ok.update({"1", "2"})  # "said it twice", "2 sentences", ordinal-ish small talk
    return ok


def numkey(s):
    s = s.replace(",", "").lstrip("$")
    if ":" in s:
        h, m = s.split(":", 1)
        return f"{int(h)}:{m}"
    try:
        v = float(s)
        return str(int(v)) if v.is_integer() else f"{v:g}"
    except ValueError:
        return s


def check(text, d, draft=False):
    probs = []
    # the closing "📎 Saved: .voice/todos.ics ..." line names the export files; its paths and counts aren't claims about the note
    text = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("📎"))
    secs, order = split_sections(text)
    clean_n = norm(d["clean"])
    for e in REQUIRED:
        if e not in secs:
            probs.append(f"missing section {e} {NAMES[e]}")
    if d.get("corrections") and "🔁" not in secs:
        probs.append("missing section 🔁 What changed mid-note (the note corrects itself)")
    if draft and "✉" not in secs:
        probs.append("they asked for a draft: missing section ✉️ Clean draft")
    present = [e for e in order if e in ORDER]
    if present != [e for e in ORDER if e in present]:
        probs.append("sections are out of order: " + " ".join(present))

    gist = body(secs.get("🧹", ""))
    sents = [x for x in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", gist)) if x.strip()]
    if len(sents) > 2:
        probs.append(f"🧹 gist is {len(sents)} sentences; keep it to 2")
    if len(gist.split()) > 60:
        probs.append(f"🧹 gist is {len(gist.split())} words; keep it under 60")

    # every quote in the reply really was said
    said_n = norm(" ".join(k.get("said", "") for k in d.get("corrections", [])))
    for e in ("✅", "📋", "❓", "💡", "🔁"):
        for q in quotes_in(secs.get(e, "")):
            if not in_transcript(q, clean_n) and not (e == "🔁" and in_transcript(q, said_n)):
                probs.append(f"{e} quote isn't in the cleaned transcript: \"{q}\"")

    tasks = d["tasks"]
    live = [t for t in tasks if not t.get("duplicate_of")]
    by_id = {t["id"]: t for t in tasks}
    todo = secs.get("📋", "")
    header = table_header(todo)
    who_i = header.index("who") if header and "who" in header else None
    mapped = {}
    speakers = {s.lower() for s in d.get("speakers", [])}
    people = {p["name"].lower() for p in d.get("people", [])} | {p["name"].lower() for p in d.get("other_names", [])}
    owners = {t["owner"].lower() for t in tasks}
    for row in item_lines(todo):
        if header and re.search(r"\bwho\b", row, re.I) and re.search(r"\btask\b", row, re.I):
            continue
        qs = quotes_in(row)
        if not qs:
            if not re.search(r"\b(?:nothing|none|no tasks?)\b", row, re.I):
                probs.append(f"📋 row has no quote from the note: {row[:70]}")
            continue
        t = None
        for q in qs:
            t = best_task(q, tasks)
            if t:
                break
        if not t:
            probs.append(f"📋 lists a task that isn't in notes.json: \"{qs[0]}\"")
            continue
        root = by_id.get(t.get("duplicate_of")) or t
        if root["id"] in mapped:
            probs.append(f"📋 lists '{root['task']}' twice; it was said twice, list it once")
        mapped[root["id"]] = row
        cells = [c.strip() for c in row.strip().strip("|").split("|")] if row.startswith("|") else []
        who = cells[who_i] if who_i is not None and who_i < len(cells) else None
        owner = root["owner"]
        multi = d.get("multi_speaker")
        if multi and owner.lower() in speakers and owner != d.get("me"):
            if not re.search(rf"\b{re.escape(owner)}\b", who if who is not None else row, re.I):
                probs.append(f"📋 '{root['task']}' is {owner}'s, not yours; attribute it to {owner}")
        if owner == "unassigned" and who is not None and norm(who) not in {norm(x) for x in NO_OWNER} and not re.search(r"unassigned|nobody|no one|not said|unclear", who, re.I):
            probs.append(f"📋 '{root['task']}' has no owner in the note; write 'unassigned', don't pick someone")
        if who is not None:
            for nm in re.findall(r"\b[A-Z][a-z][\w'-]*(?: \d+)?\b", who):
                low = nm.lower()
                if low in GENERIC_WHO or low in NO_OWNER or low in speakers or low in people or low in owners or low in ("speaker", "unassigned"):
                    continue
                if not re.search(rf"\b{re.escape(low)}\b", clean_n):
                    probs.append(f"📋 names '{nm}' as an owner, but nobody by that name is in the note")
    rest_n = norm(text)
    for t in live:
        if t["id"] not in mapped and not any(in_transcript(q, rest_n) or overlap(q, text) >= 0.8 for q in task_quotes(t)):
            probs.append(f"📋 is missing a task from the note: '{t['task']}' ({t['id']})")

    dec = secs.get("✅", "")
    for row in item_lines(dec):
        for q in quotes_in(row):
            for x in d["decisions"]:
                if x.get("superseded") and (norm(q) in norm(x["quote"])) and not re.search(r"→|->|changed|moved|instead|later|was", row, re.I):
                    probs.append(f"✅ shows a decision that was changed later: \"{q}\"")
    for x in d["decisions"]:
        if not x.get("superseded") and not covered(rest_n, x["quote"]):
            probs.append(f"✅ is missing a decision from the note: '{x['decision'][:60]}'")
    for x in d["questions"]:
        if not covered(rest_n, x["question"]):
            probs.append(f"❓ is missing an open question: '{x['question'][:60]}'")
    for x in d["ideas"]:
        if not covered(norm(secs.get("💡", "")) + " " + norm(secs.get("📋", "")), x["idea"], 0.4):
            probs.append(f"💡 is missing an idea: '{x['idea'][:60]}'")

    # corrections: later value wins, both shown in 🔁
    fix = secs.get("🔁", "")
    for k in d.get("corrections", []):
        old_k = k["old"] if k["kind"] != "rephrase" else " ".join(k["old"].split()[:6])
        new_k = k["new"] if k["kind"] != "rephrase" else " ".join(k["new"].split()[:6])
        if k["kind"] == "dropped":
            continue
        for label, phrase, value in (("old", old_k, k.get("old_value")), ("new", new_k, k.get("new_value"))):
            ok = covered(norm(fix), phrase, 0.6) if k["kind"] == "rephrase" else (
                has_phrase(fix, phrase) or has_phrase(fix, re.sub(r"^(?:at|by|on|about) ", "", phrase)) or (value and has_phrase(fix, str(value))))
            if not ok:
                probs.append(f"🔁 doesn't show the {label} value of a correction: {k['old']} -> {k['new']}")
        if k["kind"] in ("date", "time", "money", "count", "number", "name"):
            old_core = re.sub(r"^(?:at|by|on|about) ", "", k["old"])
            new_core = re.sub(r"^(?:at|by|on|about) ", "", k["new"])
            for e in ("✅", "📋"):
                for line in secs.get(e, "").splitlines():
                    if has_phrase(line, old_core) and not has_phrase(line, new_core) and not (k.get("new_value") and has_phrase(line, str(k["new_value"]))):
                        probs.append(f"{e} uses '{k['old']}', which was changed to '{k['new']}' later in the note")
                        break

    # numbers
    ok_nums = allowed_numbers(d)
    for e, block in secs.items():
        if e == "🔁":
            continue
        scrub = QUOTE.sub(" ", block)
        for m in re.finditer(r"(?<![\w.:])\$?(\d{1,2}:\d{2}|\d[\d,]*(?:\.\d+)?)(?![\d:])", scrub):
            if numkey(m.group(1)) not in ok_nums:
                probs.append(f"{e} has the number '{m.group(0)}', which isn't in the note or notes.json")

    # never sends, keeps sensitive bits short
    if SENT_CLAIM.search(text):
        probs.append("reply says something was sent; this skill only drafts, it never sends")
    if "✉" in secs:
        dr = secs["✉"]
        if not re.search(r"\bdraft\b", dr, re.I) or not NOT_SENT.search(dr):
            probs.append("✉️ must say it's a draft and that nothing was sent")
    rn = norm(text)
    for s in d.get("sensitive", []):
        w = norm(s["quote"]).split()
        for i in range(0, max(0, len(w) - 6)):
            if " ".join(w[i:i + 7]) in rn:
                probs.append(f"reply repeats a sensitive bit ({s['topic']}) word for word; summarize it in a few words")
                break
    for l in text.splitlines():
        if len(l.split()) > 80:
            probs.append(f"a line runs {len(l.split())} words; break it up")
            break
    return probs


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("reply")
    ap.add_argument("--notes", default=".voice/notes.json")
    ap.add_argument("--draft", action="store_true", help="they asked for a message/email/post draft")
    a = ap.parse_args(argv)
    text = Path(a.reply).read_text(encoding="utf-8")
    d = json.loads(Path(a.notes).read_text(encoding="utf-8"))
    probs = check(text, d, a.draft)
    if probs:
        print("\n".join(probs))
        return 1
    live = len([t for t in d["tasks"] if not t.get("duplicate_of")])
    print(f"OK: {live} tasks, {len(d['decisions'])} decisions, {len(d['corrections'])} corrections all traced to the note")
    return 0


if __name__ == "__main__":
    sys.exit(main())
