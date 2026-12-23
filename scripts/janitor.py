#!/usr/bin/env python3
"""Sweep a voice-note transcript: fillers out, corrections resolved, and the tasks, decisions, questions and ideas pulled out.

Usage:
  python3 scripts/janitor.py note.txt [--now 2027-01-11] [--me "Speaker 1"] [--title "Mira dinner"]
  python3 scripts/janitor.py -  < note.txt
  python3 scripts/janitor.py --demo

Reads the text a phone or app transcribed: run-on, little punctuation, "um", "like", "you know", repeated
words, self-corrections ("Friday no wait actually Saturday"), optional timestamps ([01:23], (1:23), Otter-style
"Speaker 1  0:03" lines) and optional speaker labels ("Speaker 1:", "Ren:").

Writes .voice/notes.json (or --out) and prints a short digest. Every item keeps the clause it came from
("quote", a piece of the cleaned transcript) and its timestamp. It never invents a task, a person or a number:
everything comes from the words in the note. It does not listen to audio.
"""
import argparse
import csv
import datetime as _dt
import hashlib
import json
import re
import sys
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEMO_FILE = ROOT / "samples" / "birthday-dinner-walk.txt"
DEMO_NOW = "2027-01-11"
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".ogg", ".opus", ".flac", ".caf", ".amr", ".wma", ".aiff", ".3gp", ".webm", ".mp4", ".mov"}


class JanitorError(ValueError):
    pass


# ---------------------------------------------------------------- words and numbers

UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
NUMWORD_VAL = {w: i for i, w in enumerate(UNITS)} | TENS
_NW = "|".join(sorted(list(NUMWORD_VAL) + ["hundred", "thousand"], key=len, reverse=True))
NUMW = rf"(?:(?:a |one )?(?:{_NW})(?:(?:[ -]|[ -]and[ -])(?:{_NW}))*)"
NUMD = r"\d[\d,]*(?:\.\d+)?"
NUM = rf"(?:{NUMD}|{NUMW})"
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_MON = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
COUNT_NOUNS = r"(?:people|persons|guests|friends|folks|of us|students|users|kids|tables|seats|rooms|pizzas|tickets|interviews|calls|slides|pages|copies|boxes|bags|cars|rides|nights|signups|sign-ups|customers|members)"
DURATION = r"(?:minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)"


def words_to_num(s):
    """'forty five' -> 45, 'a hundred' -> 100, '1,200' -> 1200, '7.5' -> 7.5. None if it isn't a number."""
    s = s.strip().lower().replace(",", "")
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        v = float(s)
        return int(v) if v.is_integer() else v
    total, cur, seen = 0, 0, False
    for w in re.split(r"[ -]+", s):
        if w in ("a", "and"):
            if w == "a":
                cur = cur or 1
            continue
        if w in NUMWORD_VAL:
            cur += NUMWORD_VAL[w]
        elif w == "hundred":
            cur = (cur or 1) * 100
        elif w == "thousand":
            total += (cur or 1) * 1000
            cur = 0
        else:
            return None
        seen = True
    return total + cur if seen else None


def fmt_num(v):
    if v is None:
        return None
    return f"{v:g}" if isinstance(v, float) else str(v)


# value patterns: (kind, regex, group name of the replaceable core)
VALUE_PATTERNS = [
    ("money", re.compile(rf"\$\s?(?P<core>{NUMD})(?:\s?(?:k|grand))?(?:\s(?:a|per) (?:head|person|guest|night|month|week))?", re.I)),
    ("money", re.compile(rf"\b(?P<core>{NUM})\s?(?:bucks|dollars?|usd|grand)(?:\s(?:a|per) (?:head|person|guest|night|month|week)|\s+each)?\b", re.I)),
    ("money", re.compile(rf"\b(?P<core>{NUMD})k\b", re.I)),
    ("money", re.compile(rf"\b(?P<core>{NUM}) (?:a|per) (?:head|person|guest)\b", re.I)),
    ("money", re.compile(rf"\b(?P<core>{NUMD}) each\b", re.I)),
    ("percent", re.compile(rf"\b(?P<core>{NUM})\s?(?:%|percent)", re.I)),
    ("time", re.compile(r"\b(?P<core>\d{1,2}(?::\d{2})?\s?(?:am|pm|a\.m\.|p\.m\.))", re.I)),
    ("time", re.compile(r"(?<![\d:])(?P<core>\d{1,2}:\d{2})(?![\d:])")),
    ("time", re.compile(rf"\b(?:at|by|around|until|till|from) (?P<core>(?:\d{{1,2}}(?::\d{{2}})?|{'|'.join(UNITS[1:13])})(?: thirty| fifteen| forty[ -]five)?(?:\s?o'clock|ish)?)\b(?!:\d)(?!\s*(?:{COUNT_NOUNS}|bucks|dollars|%|percent|{DURATION}|a head|per|each|of|or|people|in the|times))", re.I)),
    ("time", re.compile(r"\b(?P<core>noon|midnight)\b", re.I)),
    ("count", re.compile(rf"\b(?P<core>{NUM}) (?:more |extra |other )?{COUNT_NOUNS}\b", re.I)),
    ("duration", re.compile(rf"\b(?P<core>{NUM}) {DURATION}\b", re.I)),
    ("date", re.compile(rf"\b(?P<core>(?:(?:this|next|last) )?(?:{'|'.join(WEEKDAYS)})(?: night| morning| afternoon)?)\b", re.I)),
    ("date", re.compile(r"\b(?P<core>today|tonight|tomorrow(?: night| morning)?|the day after tomorrow|this weekend|next weekend|this week|next week|next month|end of (?:the )?(?:week|month|day))\b", re.I)),
    ("date", re.compile(rf"\b(?P<core>{_MON}\.? \d{{1,2}}(?:st|nd|rd|th)?)\b", re.I)),
    ("date", re.compile(r"\b(?P<core>the \d{1,2}(?:st|nd|rd|th))\b", re.I)),
    ("date", re.compile(r"\b(?P<core>\d{1,2}/\d{1,2})(?:/\d{2,4})?\b")),
    ("date", re.compile(rf"\b(?P<core>in (?:{NUM}|a) (?:days?|weeks?))\b", re.I)),
    ("number", re.compile(rf"(?<![\w$:./])(?P<core>{NUMD})(?![\w:/%])", re.I)),
]
BARE_NUMWORD = re.compile(rf"\b(?P<core>{NUMW})\b", re.I)
PRIORITY = {"money": 0, "percent": 1, "time": 2, "count": 3, "duration": 4, "date": 5, "number": 6, "numberword": 7}
NUMERIC = {"money", "percent", "time", "count", "number", "numberword", "duration"}


def find_values(text, bare_words=False):
    """All values in a piece of text, non-overlapping, in order."""
    found = []
    for kind, rx in VALUE_PATTERNS:
        for m in rx.finditer(text):
            core = m.group("core")
            if kind in ("count", "money", "duration") and core.strip().lower() in ("a", "one") and kind != "money":
                pass
            if kind == "number" and len(core.replace(",", "")) > 7:
                continue
            found.append({"kind": kind, "start": m.start(), "end": m.end(), "text": m.group(0).strip(),
                          "core_start": m.start("core"), "core_end": m.end("core"), "core": core})
    if bare_words:
        for m in BARE_NUMWORD.finditer(text):
            if m.group(0).lower() in ("one", "a"):
                continue
            found.append({"kind": "numberword", "start": m.start(), "end": m.end(), "text": m.group(0),
                          "core_start": m.start(), "core_end": m.end(), "core": m.group(0)})
    found.sort(key=lambda v: (v["start"], PRIORITY[v["kind"]], -(v["end"] - v["start"])))
    out = []
    for v in sorted(found, key=lambda v: (PRIORITY[v["kind"]], -(v["end"] - v["start"]), v["start"])):
        if all(v["end"] <= o["start"] or v["start"] >= o["end"] for o in out):
            out.append(v)
    out.sort(key=lambda v: v["start"])
    for v in out:
        if v["kind"] in NUMERIC:
            core = re.sub(r"\s?(?:am|pm|a\.m\.|p\.m\.|o'clock|ish)$", "", v["core"].lower()).strip()
            v["value"] = core if ":" in core else words_to_num(core) if not core.startswith(("noon", "midnight")) else core
        else:
            v["value"] = None
        if v["kind"] == "date":
            v["text"] = v["core"]
            v["start"], v["end"] = v["core_start"], v["core_end"]
    return out


def value_key(v, now):
    if v["kind"] == "date":
        return resolve_date(v["text"], now)[0] or v["text"].lower()
    return str(v.get("value")).lower()


def family(kind):
    return "numeric" if kind in NUMERIC else kind


# ---------------------------------------------------------------- dates

def resolve_date(phrase, now):
    """'next friday' -> (iso, label, ambiguous, note). Unknown -> (None, phrase, False, '')."""
    p = phrase.lower().strip()
    p = re.sub(r"^(?:on|by|before|until|till) ", "", p)
    p = re.sub(r" (?:night|morning|afternoon)$", "", p)
    amb, note = False, ""
    d = None
    if p in ("today", "tonight", "end of day", "end of the day"):
        d = now
    elif p == "tomorrow":
        d = now + timedelta(days=1)
    elif p == "the day after tomorrow":
        d = now + timedelta(days=2)
    elif p in ("this week",):
        d = now + timedelta(days=6 - now.weekday())
        note = "read as 'by the end of this week'"
    elif p in ("end of the week", "end of week"):
        d = now + timedelta(days=max(0, 4 - now.weekday()))
    elif p == "this weekend":
        d = now + timedelta(days=(5 - now.weekday()) % 7) if now.weekday() != 6 else now
    elif p == "next weekend":
        d = now - timedelta(days=now.weekday()) + timedelta(days=12)
        amb, note = True, "'next weekend' can mean this coming weekend or the one after"
    elif p == "next week":
        d = now - timedelta(days=now.weekday()) + timedelta(days=7)
        note = "week starting this Monday"
    elif p == "next month":
        d = date(now.year + (now.month == 12), now.month % 12 + 1, 1)
    elif p in ("end of the month", "end of month"):
        nxt = date(now.year + (now.month == 12), now.month % 12 + 1, 1)
        d = nxt - timedelta(days=1)
    else:
        m = re.fullmatch(r"(this |next |last )?(" + "|".join(WEEKDAYS) + ")", p)
        if m:
            wd = WEEKDAYS.index(m.group(2))
            if m.group(1) == "next ":
                d = now - timedelta(days=now.weekday()) + timedelta(days=7 + wd)
                amb, note = True, f"'next {m.group(2)}' can mean two different days"
            elif m.group(1) == "last ":
                d = now - timedelta(days=(now.weekday() - wd) % 7 or 7)
            else:
                d = now + timedelta(days=(wd - now.weekday()) % 7)
        m = re.fullmatch(_MON + r"\.? (\d{1,2})(?:st|nd|rd|th)?", p)
        if m and d is None:
            mon = next(i for i, name in enumerate(MONTHS, 1) if name.startswith(p[:3]))
            try:
                d = date(now.year, mon, int(m.group(1)))
                if d < now - timedelta(days=7):
                    d = date(now.year + 1, mon, int(m.group(1)))
            except ValueError:
                d = None
        m = re.fullmatch(r"the (\d{1,2})(?:st|nd|rd|th)", p)
        if m and d is None:
            day = int(m.group(1))
            try:
                d = date(now.year, now.month, day)
                if d < now:
                    d = date(now.year + (now.month == 12), now.month % 12 + 1, day)
            except ValueError:
                d = None
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", p)
        if m and d is None:
            a, b = int(m.group(1)), int(m.group(2))
            try:
                d = date(now.year, a, b)
                if d < now - timedelta(days=7):
                    d = date(now.year + 1, a, b)
                if a <= 12 and b <= 12 and a != b:
                    amb, note = True, "read as month/day"
            except ValueError:
                d = None
        m = re.fullmatch(rf"in ({NUM}|a) (days?|weeks?)", p)
        if m and d is None:
            n = 1 if m.group(1) == "a" else words_to_num(m.group(1))
            if n is not None:
                d = now + timedelta(days=int(n) * (7 if m.group(2).startswith("week") else 1))
    if d is None:
        return None, phrase, False, ""
    return d.isoformat(), f"{d:%a} {d:%b} {d.day}", amb, note


# ---------------------------------------------------------------- reading the transcript

TS = r"\d{1,2}:\d{2}(?::\d{2})?"
BRACKET_TS = re.compile(rf"[\[(]({TS})[\])]")
LEAD_TS = re.compile(rf"^\s*[\[(]?({TS})[\])]?\s*[-–—:]?\s+")
SPK_LABEL = re.compile(rf"^(Speaker\s*\d+|S\d+|[A-Z][\w'-]{{1,20}}(?: [A-Z][\w'-]{{1,20}})?)\s*(?:[\[(]({TS})[\])])?\s*:\s+")
OTTER_HEAD = re.compile(rf"^\s*(Speaker\s*\d+|[A-Z][\w'-]{{1,20}}(?: [A-Z][\w'-]{{1,20}})?)\s+[\[(]?({TS})[\])]?\s*$")
NON_SPEAKERS = {"note", "notes", "todo", "to do", "okay", "ok", "so", "also", "ps", "reminder", "update", "re", "edit",
                "idea", "ideas", "question", "questions", "task", "tasks", "transcript", "summary", "subject", "title", "date",
                "time", "location", "budget", "plan", "and", "but", "wait", "um", "uh", "yeah", "anyway", "final answer"}


def normalize(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("\u2026", "...").replace("\u00a0", " ")
    return re.sub(r"[ \t]+", " ", text)


def parse_segments(text):
    lines = [l.strip() for l in normalize(text).split("\n")]
    lines = [l for l in lines if l]
    bare_ts_lines = sum(bool(re.match(rf"^{TS}\s", l)) for l in lines)
    allow_bare = bare_ts_lines >= max(2, len(lines) * 0.5)
    counts = {}
    for l in lines:
        m = OTTER_HEAD.match(l)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 2
            continue
        rest = LEAD_TS.sub("", l, count=1) if (l.startswith(("[", "(")) or allow_bare) else l
        m = SPK_LABEL.match(rest)
        if m:
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    accepted = {k for k, n in counts.items() if k.lower() not in NON_SPEAKERS and (n >= 2 or re.match(r"Speaker\s*\d+$|S\d+$", k))}
    segs, cur_spk, cur_ts = [], None, None
    for l in lines:
        m = OTTER_HEAD.match(l)
        if m and m.group(1) in accepted:
            cur_spk, cur_ts = m.group(1), m.group(2)
            continue
        ts = None
        m = LEAD_TS.match(l)
        if m and (l.lstrip().startswith(("[", "(")) or allow_bare):
            ts, l = m.group(1), l[m.end():]
        m = SPK_LABEL.match(l)
        if m and m.group(1) in accepted:
            cur_spk, ts, l = m.group(1), ts or m.group(2), l[m.end():]
        elif ts is None and cur_ts is not None and not accepted:
            pass
        ts = ts or cur_ts
        cur_ts = None if not accepted else cur_ts
        parts = BRACKET_TS.split(l)
        segs.append({"ts": ts, "speaker": cur_spk, "text": parts[0].strip()})
        for i in range(1, len(parts), 2):
            segs.append({"ts": parts[i], "speaker": cur_spk, "text": parts[i + 1].strip()})
    segs = [s for s in segs if s["text"]]
    merged = []
    for s in segs:  # glue lines that continue the same speaker with no new timestamp
        if merged and s["ts"] is None and s["speaker"] == merged[-1]["speaker"] and not accepted and False:
            merged[-1]["text"] += " " + s["text"]
        else:
            merged.append(s)
    return merged, sorted(accepted, key=lambda k: (not k.lower().startswith("speaker"), k))


# ---------------------------------------------------------------- sweeping fillers

PURE_FILLER = re.compile(r"(?:(?<=\s)|^)[,]?\s*\b(?:u+m+|u+h+m*|e+r+m+|er|hm+|mm+|ah+|uh-huh|mhm)\b[,.]?(?=\s|$)", re.I)
LIKE_VERB_PREV = {"i", "you", "we", "they", "he", "she", "who", "people", "would", "i'd", "you'd", "we'd", "they'd", "she'd",
                  "he'd", "don't", "didn't", "doesn't", "do", "does", "did", "really", "also", "to", "might", "will", "i'll",
                  "we'll", "you'll", "they'll", "kinda", "still", "totally", "actually", "ppl", "everyone", "nobody", "somebody", "not"}
LIKE_KEEP_PREV = {"look", "looks", "looked", "looking", "feel", "feels", "felt", "feeling", "sound", "sounds", "sounded",
                  "seem", "seems", "seemed", "something", "anything", "nothing", "more", "less", "much", "exactly", "just",
                  "was", "were", "is", "it's", "that's", "i'm", "are", "'s", "what's", "things", "stuff", "act", "acts",
                  "acting", "kind", "sort", "be", "been", "being", "taste", "tastes", "smell", "smells", "dress", "dressed"}
NUM_START = re.compile(rf"^(?:{NUM})\b", re.I)


LIKE_PRONOUN_MODAL = {"i", "you", "we", "they", "he", "she", "who", "people", "would", "i'd", "you'd", "we'd", "they'd", "don't",
                      "didn't", "doesn't", "do", "does", "did", "might", "will", "i'll", "we'll", "you'll", "they'll", "everyone"}
LIKE_FILLER_NEXT = {"actually", "really", "just", "so", "literally", "totally", "kinda", "um", "uh", "super", "maybe",
                    "probably", "honestly", "basically", "you", "i", "we", "they", "he", "she", "it's", "that's", "there's", "omg"}


def strip_like(text, stats):
    """Drop filler 'like'; keep the verb ('I like the blue one'), comparisons ('looks like rain') and the hedge before a number
    ('like 40 bucks' stays as said: rewording it to 'about 40' would change their words)."""
    out, toks = [], text.split(" ")
    for i, t in enumerate(toks):
        if t.lower().strip(",.") != "like":
            out.append(t)
            continue
        prev = re.sub(r"[^\w']", "", out[-1].lower()) if out else ""
        comma_before = bool(out) and out[-1].endswith(",")
        rest = " ".join(toks[i + 1:])
        nxt = re.sub(r"[^\w']", "", toks[i + 1].lower()) if i + 1 < len(toks) else ""
        if NUM_START.match(rest):
            out.append(t)  # "like five" is the speaker's hedge: keep their exact words, never reword a number
            continue
        elif not comma_before and not t.endswith(",") and nxt not in LIKE_FILLER_NEXT and nxt and (prev in LIKE_VERB_PREV or prev in LIKE_KEEP_PREV):
            out.append(t)
            continue
        stats["like"] = stats.get("like", 0) + 1
    return " ".join(out)


def sweep_fillers(text, stats):
    def kill(m):
        w = re.sub(r"[^a-z-]", "", m.group(0).lower())
        key = "um/uh" if re.fullmatch(r"u+m+|u+h+m*|e+r+m+|er|hm+|mm+|ah+|mhm|uh-huh", w) else w
        stats[key] = stats.get(key, 0) + 1
        return " "
    text = PURE_FILLER.sub(kill, text)

    def you_know(m):
        before = text_ref[0][:m.start()].lower().rstrip(" ,")
        if re.search(r"\b(?:do|did|if|what|who|don't|didn't|whether|as|now)$", before):
            return m.group(0)
        stats["you know"] = stats.get("you know", 0) + 1
        return " "
    text_ref = [text]
    text = re.sub(r"\byou know\b,?(?! (?:what|how|where|who|when|why|him|her|them|that|the|if|whether|it|me|us)\b)",
                  you_know, text, flags=re.I)

    def soft(m):
        k = m.group(1).lower()
        stats[k] = stats.get(k, 0) + 1
        return " "
    text = re.sub(r"\b(basically|literally|totally like|kinda like|so yeah|or whatever)\b,?", soft, text, flags=re.I)
    text = strip_like(text, stats)
    return re.sub(r"\s{2,}", " ", re.sub(r"\s+,", ",", re.sub(r",\s*,+", ",", text))).strip(" ,")


REPEAT_SKIP = {"that", "had", "very", "no", "bye", "so", "really", "ha", "haha", "yeah", "go", "knock", "now", "is"}


def collapse_repeats(text, stats):
    def one(m):
        w = m.group(1)
        if w.lower() in REPEAT_SKIP:
            return m.group(0)
        stats["repeats"] = stats.get("repeats", 0) + 1
        return w
    text = re.sub(r"(?<![\w:.$/])([A-Za-z][\w]*(?:'\w+)?)(?:[\s,]+\1\b)+", one, text, flags=re.I)
    for n in (3, 2):
        pat = r"(?<![\w:.$/])(" + r"\s+".join([r"[A-Za-z]\w*(?:'\w+)?"] * n) + r")(?:[\s,]+\1\b)+"
        text = re.sub(pat, lambda m: (stats.__setitem__("repeats", stats.get("repeats", 0) + 1) or m.group(1)), text, flags=re.I)
    return text


# ---------------------------------------------------------------- clauses

SPLIT_BEFORE = [re.compile(p, re.I) for p in [
    r"\b(?:okay|ok|alright) so\b", r"\bso anyway\b", r"\banyways?\b", r"\boh (?:and|also|wait|right)\b", r"\band also\b",
    r"\banother thing\b", r"\b(?:the )?other thing\b", r"\balso (?:i|we)\b", r"\bfinal (?:answer|thing)\b",
    r"\b(?:i|we)(?:(?: also| really| still| just| definitely| probably| seriously)? (?:need to|needa|have to|gotta|got to|should|will|must)|'ll|(?:'m|'re| am| are) (?:gonna|going to))\b",
    r"\bremind me\b", r"\bdon't (?:let me )?forget\b", r"\bnote to self\b", r"\bmake sure\b",
    r"\b(?:someone|somebody) (?:needs|has) to\b", r"\b(?:can|could|would|will) you\b", r"\byou(?: also| still| really| just)? (?:need to|should|have to|gotta)\b",
    r"\bthe \w+ (?:has|needs) to be\b", r"\blet's\b", r"\bwe (?:decided|agreed)\b", r"\bwe're going with\b",
    r"\b(?:it's|that's) settled\b", r"\bthe plan is\b", r"\bwhat if\b", r"\bmaybe (?:we|i) (?:could|should|can)\b",
    r"\b(?:it'd|it would) be (?:cool|nice|fun|great)\b", r"\bhow about\b", r"\brandom thought\b", r"\bimagine if\b",
    r"\bshould (?:we|i)\b", r"\b(?:do|did) (?:we|i)\b", r"\bhow do (?:we|i)\b", r"\bi wonder\b", r"\bi don't know\b",
    r"\bnot sure (?:if|whether)\b", r"\b(?:i|we) need (?!to\b)",
    r"\balso (?=(?:ask|text|call|email|book|buy|order|grab|send|tell|invite|schedule|cancel|pick|look|set|remind|get|make)\b)", r"\b(?:so )?i(?:'m| am| was) thinking\b", r"\bwait (?=(?:is|are|do|does|did|can|should|was|were|who|what|where|when)\b)",
]]
IMPERATIVE_MID = re.compile(r"\b(?:ask|text|call|email|book|buy|order|grab|send|tell|invite|schedule|cancel|pick up|look up|set up|remind)\b", re.I)
NO_SPLIT_PREV = {"to", "i", "we", "you", "they", "he", "she", "i'll", "we'll", "you'll", "will", "can", "could", "should", "would", "gonna",
                 "and", "or", "also", "please", "just", "then", "let's", "me", "them", "him", "her", "us", "might", "must", "don't",
                 "didn't", "not", "never", "always", "gotta", "wanna", "need", "needs", "in", "of", "for", "on", "at", "by", "with",
                 "about", "from", "the", "a", "an", "my", "your", "his", "our", "their", "this", "that", "no", "any", "some", "first",
                 "actually", "wait", "sorry", "mean", "rather", "it", "maybe", "probably", "definitely", "really", "still", "who", "can't",
                 "won't", "to-do", "phone", "group", "video", "conference", "follow-up", "quick", "mail", "dinner"}
STRONG_MARK = r"no wait|wait no|no no|scratch that|or rather|no actually|actually no|wait actually|sorry i mean|i meant|correction|let me rephrase|make that"
WEAK_MARK = r"actually|i mean|wait|sorry|no"
CHANGE_MARK = r"make it|let's say|let's make it|change (?:it|that) to|move (?:it|that) to|push (?:it|that) to|switch (?:it|that) to|bump (?:it|that) to"
MARKER = re.compile(rf"(?:^|(?<=[\s,]))(?P<m>{STRONG_MARK}|{CHANGE_MARK}|{WEAK_MARK})\b[,]?\s*", re.I)
ENDS_WITH_MARK = re.compile(rf"(?:^|\s)(?:{STRONG_MARK}|actually|wait)[,]?\s*$", re.I)
LEAD_DISCOURSE = re.compile(r"^(?:(?:okay|ok|alright|so|and|oh|anyway|anyways|also|but|well|yeah|yes|plus|then|right|hey|now|um|uh|wait|honestly)\b[\s,]*)+", re.I)
TRAIL_CONJ = re.compile(r"[\s,]+(?:so|and|but|or|because|which|then|cause|like|um|uh|yeah|okay|ok|i mean|anyway)$", re.I)
MERGE_FWD_END = re.compile(r"\b(?:that|if|whether|think|guess|said|says|feel|know|i)$", re.I)
MERGE_COND = re.compile(r"\bif (?:it's |it is |that's |they're |he's |she's )?not$|\botherwise$|\bif (?:\w+ ){0,2}\w+$", re.I)


def split_clauses(text):
    sentences = []
    for part in re.split(r"(?<=[.!?])\s+", text):
        part = part.strip()
        if part:
            sentences.append((part.rstrip(".!").strip(), part.endswith("?")))
    out = []
    for s, q in sentences:
        cuts = set()
        dictated = re.search(r"\b(?:and say|saying|that says|and tell (?:him|her|them))\b", s, re.I)
        stop_at = dictated.end() if dictated else len(s) + 1
        for m in IMPERATIVE_MID.finditer(s):
            before = s[:m.start()].split()
            nxt = s[m.end():].split()[:1]
            obj_ok = bool(nxt) and (nxt[0].lower() in DETERMINERS | {"him", "her", "them", "me", "us", "mom", "dad"} or nxt[0][:1].isupper())
            if len(before) >= 3 and obj_ok and re.sub(r"[^\w']", "", before[-1].lower()) not in NO_SPLIT_PREV and not before[-1].endswith(","):
                cuts.add(m.start())
        for rx in SPLIT_BEFORE:
            for m in rx.finditer(s):
                if m.start() > 0 and len(s[:m.start()].split()) >= 2:
                    cuts.add(m.start())
        cuts = {c for c in cuts if c < stop_at}
        pieces, last = [], 0
        for c in sorted(cuts):
            pieces.append(s[last:c].strip(" ,"))
            last = c
        pieces.append(s[last:].strip(" ,"))
        pieces = [p for p in pieces if p]
        merged = []
        for p in pieces:
            starts_new = re.match(r"(?:oh|okay|ok|anyway|also|and|so|alright)\b", p, re.I)
            if merged and (len(merged[-1].split()) <= 2 or ENDS_WITH_MARK.search(merged[-1]) or MERGE_COND.search(merged[-1])
                           or (MERGE_FWD_END.search(merged[-1]) and len(merged[-1].split()) <= 5 and not starts_new)):
                merged[-1] = merged[-1] + " " + p
            else:
                merged.append(p)
        if len(merged) > 1 and len(merged[-1].split()) <= 1:
            tail = merged.pop()
            merged[-1] += " " + tail
        for i, p in enumerate(merged):
            out.append((p, q and i == len(merged) - 1))
    return out


# ---------------------------------------------------------------- self-corrections

NAME_TOKEN = re.compile(r"\b([A-Z][a-z][a-zA-Z-]*(?: [A-Z][a-z][a-zA-Z-]*)?)(?:'s)?\b")
LEAD_WEAK = re.compile(rf"^(?:{WEAK_MARK}|{STRONG_MARK})\b[,]?\s*", re.I)
LEAD_CHANGE = re.compile(rf"^(?:{CHANGE_MARK}|it's|it is|it was|it should be|it'll be|that's|let's do|let's go with|we'll do|do|on|at|the|for|to|by|before|until)\s+", re.I)
DETERMINERS = {"the", "a", "an", "my", "his", "her", "their", "our", "your", "that", "this", "those", "these", "some"}
TASK_LEAD = re.compile(r"\b(?:i|we)(?: also| really| still| just)? (?:need to|have to|gotta|got to|should|'ll|will|'m gonna|am gonna|'m going to)\s+|\bremind me to\s+", re.I)


def _names(text):
    return [m for m in NAME_TOKEN.finditer(text) if m.start() > 0 and m.group(1).split()[0].lower() not in
            {"i", "i'm", "i'll", "i'd", "i've", "okay", "ok"} | set(WEEKDAYS) | set(MONTHS)]


def _match_value(a, b_vals, a_vals, strong=True):
    """Pair the first value said after the marker with the last same-kind value before it."""
    for bv in b_vals:
        same = [v for v in a_vals if v["kind"] == bv["kind"]]
        if not same and bv["kind"] in ("number", "numberword"):
            same = [v for v in a_vals if family(v["kind"]) == "numeric"]
        if not same and bv["kind"] in ("number", "numberword"):
            continue
        if same:
            return same[-1], bv
    return None, None


def pair_values(b_all, a_vals):
    """[(old, new), ...]. '60 so 30 each' corrected by '66 so 33 each' pairs both, in order."""
    if not b_all or b_all[0]["start"] > 2:
        return []
    fam = family(b_all[0]["kind"])
    b_f = [v for v in b_all if family(v["kind"]) == fam]
    a_f = [v for v in a_vals if family(v["kind"]) == fam]
    if len(b_f) >= 2 and len(b_f) == len(a_f):
        return list(zip(a_f, b_f))
    old, new = _match_value("", b_all[:1], a_vals)
    return [(old, new)] if old else []


def _val(v):
    x = v.get("value")
    return x if isinstance(x, str) or x is None else fmt_num(x)


def correction_record(old, new, new_full, mark, said, ts, speaker, **extra):
    return dict({"kind": old["kind"] if old["kind"] != "numberword" else "number", "old": old["text"], "new": new_full,
                 "old_value": _val(old), "new_value": _val(new), "marker": mark, "said": said, "ts": ts, "speaker": speaker}, **extra)


def _bare(old, new):
    return new["text"].strip() == new["core"].strip() and old["text"].strip() != old["core"].strip() and old["kind"] != "date"


def full_text(old, new):
    """'eight people' + 'ten' -> 'ten people'."""
    if _bare(old, new):
        return old["text"][:old["core_start"] - old["start"]] + new["text"] + old["text"][old["core_end"] - old["start"]:]
    return new["text"]


def apply_pairs(a, pairs):
    """Rewrite text a with the later values. Returns (fixed, [new_full per pair])."""
    fulls, fixed = [None] * len(pairs), a
    for i in sorted(range(len(pairs)), key=lambda i: -pairs[i][0]["start"]):
        old, new = pairs[i]
        s_, e_ = (old["core_start"], old["core_end"]) if _bare(old, new) else (old["start"], old["end"])
        fulls[i] = full_text(old, new)
        head = fixed[:s_]
        if head.lower().endswith(("about ", "like ")) and s_ == old["start"]:
            head = head[:-6] if head.lower().endswith("about ") else head[:-5]
        fixed = head + new["text"] + fixed[e_:]
    return fixed, fulls


def resolve_corrections(clause, ts, speaker, corrections):
    """Resolve self-corrections inside one clause. The later value wins; both are recorded."""
    for _ in range(5):
        changed = False
        for m in MARKER.finditer(clause):
            a, b = clause[:m.start()].rstrip(" ,"), clause[m.end():]
            mark = m.group("m").lower()
            if not a.strip():
                continue
            strong = re.fullmatch(STRONG_MARK, mark) is not None
            change = re.fullmatch(CHANGE_MARK, mark) is not None
            if not b.strip():
                if mark == "scratch that":
                    corrections.append({"kind": "dropped", "old": a, "new": "(dropped)", "marker": mark, "said": clause, "ts": ts, "speaker": speaker})
                    return "", True
                continue
            b_core = b
            for _ in range(3):
                b_core = LEAD_WEAK.sub("", b_core, count=1)
                b_core = LEAD_CHANGE.sub("", b_core, count=1) if not change else b_core
            a_vals = find_values(a)
            b_all = find_values(b_core, bare_words=True)
            pairs = pair_values(b_all, a_vals) if a_vals else []
            if pairs and not (mark in ("no", "wait", "sorry") and a_vals[-1]["end"] < len(a) - 1):
                fixed, fulls = apply_pairs(a, pairs)
                rest = b_core[max(n["end"] for _, n in pairs):].strip(" ,")
                clause = (fixed + (" " + rest if rest else "")).strip()
                said = f"{a} {m.group('m')} {b}".strip()
                for (old, new), full in zip(pairs, fulls):
                    corrections.append(correction_record(old, new, full, mark, said, ts, speaker))
                changed = True
                break
            a_names, b_names = _names(" " + a), _names(" " + b_core)
            if a_names and b_names and b_names[0].start() <= 1 and (strong or change or mark == "actually") and b_names[0].group(1) != a_names[-1].group(1):
                old = a_names[-1]
                o_s, o_e = old.start() - 1, old.end() - 1
                new = b_names[0]
                rest = b_core[new.end() - 1:].strip(" ,")
                clause = (a[:o_s] + new.group(1) + a[o_e:] + (" " + rest if rest else "")).strip()
                corrections.append({"kind": "name", "old": old.group(1), "new": new.group(1), "marker": mark,
                                    "said": f"{a} {m.group('m')} {b}".strip(), "ts": ts, "speaker": speaker})
                changed = True
                break
            label = re.search(r"\b(?:is|was|call it|called|named|be)\s+([\w'-]+)$", a, re.I)
            b_first = re.match(r"([\w'-]+)", b_core)
            if label and b_first and (strong or change or mark == "actually") and not find_values(b_core[:b_first.end()], bare_words=True) \
                    and b_first.group(1).lower() not in STOP and b_first.group(1).lower() != label.group(1).lower():
                old_w, new_w = label.group(1), b_first.group(1)
                rest = b_core[b_first.end():].strip(" ,")
                clause = (a[:label.start(1)] + new_w + (" " + rest if rest else "")).strip()
                corrections.append({"kind": "name", "old": old_w, "new": new_w, "marker": mark,
                                    "said": f"{a} {m.group('m')} {b}".strip(), "ts": ts, "speaker": speaker})
                changed = True
                break
            if strong and mark != "make that":
                b_clean = b.strip(" ,")
                for _ in range(2):
                    b_clean = LEAD_WEAK.sub("", b_clean, count=1).strip(" ,")
                if not b_clean:
                    continue
                cut = [m2.end() for m2 in re.finditer(r"\b(?:and|also|then|plus|but|so)\b|[,;]", a, re.I)]
                tail_start = cut[-1] if cut else 0
                tail = a[tail_start:]
                first = b_clean.split()[0].lower()
                tw = [(mm.start() + tail_start, mm.group(0)) for mm in re.finditer(r"[\w'-]+", tail)]
                same = [pos for pos, w in tw if w.lower() == first]
                dets = [pos for pos, w in tw if w.lower() in DETERMINERS]
                lead = TASK_LEAD.search(tail)
                if same:
                    pos = same[-1]
                elif first in DETERMINERS and dets:
                    pos = dets[-1]
                elif lead:
                    pos = tail_start + lead.end()
                else:
                    pos = tw[0][0] if tw else len(a)
                old_txt = a[pos:].strip(" ,")
                clause = (a[:pos].rstrip() + " " + b_clean).strip()
                short_new = re.split(rf"\s(?:{STRONG_MARK}|and|also)\b|,", b_clean, maxsplit=1, flags=re.I)[0].strip()
                corrections.append({"kind": "rephrase", "old": old_txt, "new": short_new or b_clean, "marker": mark,
                                    "said": f"{a} {m.group('m')} {b}".strip(), "ts": ts, "speaker": speaker})
                changed = True
                break
        if not changed:
            break
    return clause, False


# ---------------------------------------------------------------- classifying

IDEA = re.compile(r"\bwhat if\b|\bmaybe (?:we|i) (?:could|should|can)\b|\b(?:it'd|it would|that'd|that would) be (?:cool|nice|fun|great|sick)(?: if| to)\b|\bhow about\b|\brandom thought\b|\bimagine if\b|\bwe could also\b|\b(?:one|an|new|other) idea\b|\bi had an idea\b|\bidea for\b|\bwouldn't it be\b", re.I)
REQUEST = re.compile(r"^(?:[\w']+[ ,]+){0,2}(?:(?:can|could|would|will) you|you(?: also| still| really| just)? (?:need to|should|have to|gotta))\b", re.I)
QUESTION_START = re.compile(r"^(?:what|where|when|who|whom|whose|why|how|which|should|shall|do (?:we|i|you|they)|does|did|is|are|was|were|can (?:i|we)|could (?:i|we)|would (?:it|that|we)|will (?:it|that|we)|have (?:we|you)|has)\b", re.I)
QUESTION_ANY = re.compile(r"\b(?:need to|have to|gotta|got to) (?:decide|figure out|choose|pick)\b|\bnot sure (?:if|whether|what|where|how|who|about)\b|\bi wonder\b|\bdon't know (?:if|whether|what|where|how|who|when)\b|\bidk\b|\btbd\b|\bundecided\b|\blet's (?:see|figure|think|talk|discuss|decide)\b", re.I)
DECISION = re.compile(r"^let's\b|\blet's (?:go with|do|just|say|make|keep|book|get|pick|use)\b|\bwe (?:decided|agreed)\b|\bdecided\b|\bwe're going with\b|\bgoing with\b|\bfinal answer\b|\b(?:it's|that's|so it's) settled\b|\bthe plan is\b|\blocked in\b|\bdecision is\b|\bwe'll go with\b|^(?:okay |ok )?so it's\b|^(?:it's|it is) (?:going to be |gonna be )?(?:on|at)\b|\b(?:is|are|will be) (?:at|on) (?=\S)|\b(?:first version|v1|mvp) is\b", re.I)
TASK_PRON = re.compile(r"\b(?P<who>i|we|you)(?P<cue>(?: also| really| still| just| definitely| probably| seriously| for sure)? (?:need to|needa|have to|gotta|got to|should|will|must)|(?:'m|'re| am| are)(?: also| really| definitely| probably)? (?:gonna|going to))\s+(?P<rest>.+)", re.I)
TASK_CONTRACT = re.compile(r"\b(?P<who>i|we|you)'ll\s+(?P<rest>.+)", re.I)
TASK_NAME = re.compile(r"\b(?P<who>[A-Z][a-z][\w'-]*)(?:'s)? (?:also |really |still )?(?P<cue>needs to|has to|should|will|is going to|is gonna|'s gonna|can)\s+(?P<rest>.+)")
TASK_OTHER = re.compile(r"\b(?P<cue>remind me to|remind me|don't let me forget to|don't let me forget|don't forget to|don't forget|note to self|make sure to|make sure|(?:can|could|would|will) you|(?:someone|somebody) (?:needs|has) to)\b[:,]?\s*(?P<rest>.+)", re.I)
TASK_NEED = re.compile(r"^(?P<who>i|we) need (?!to\b)(?P<rest>.+)", re.I)
TASK_HAVE = re.compile(r"^(?:(?:can you|let's|i'll|we'll|i should|we should|i'm gonna|gonna|maybe)\s+)?have (?P<who>[A-Z][a-z][\w'-]*) (?P<rest>(?:send|book|call|email|text|bring|grab|pick|order|buy|check|confirm|do|make|get|handle|look|set|write|print|pay|reply|draft|update|finish|review|take|share|schedule|cancel|drive|clean|find|fix|move|plan|start|submit|sign|ask|tell|invite|reserve|cover|bake|cook|help|come|go|meet)\b.+)", re.I)
TASK_PASSIVE = re.compile(r"^(?P<rest>the \w+ (?:has|needs) to be .+)", re.I)
IMPERATIVE = re.compile(r"^(?:ask|text|call|email|e-mail|remind|ping|book|buy|order|grab|pick up|send|tell|check|confirm|remember to|look up|set up|schedule|pay|reply to|message|dm|find|print|bring|cancel|return|finish|submit|sign up|clean|write|venmo|invite|reserve|get)\b", re.I)
STOPPERS = re.compile(r"\s(?:and (?:also |plus )?(?:we|i) (?:need|have|should|gotta)|also|plus|and say|saying|and tell (?:him|her|them)|because|cause|'cause|cuz|but|since|so that|which|i keep|i guess|i think|anyway|he said|she said|they said|and then|lol|haha)\b.*$", re.I)
THIN_TASK = re.compile(r"^(?:do|handle|take care of|deal with|grab|get|sort|send) (?:it|that|this)\b|^on it\b", re.I)
THIN_QUESTION_TASK = re.compile(r"^(?:figure (?:that|it|this) out|work (?:that|it) out|sort (?:that|it) out|decide|think about (?:it|that))\b", re.I)
THIN_OBJECT = re.compile(r"^(?:double check|check|confirm|find out|ask|look into it|bring it|grab it)\b(?:\s+(?:before|after|when|first|tomorrow|tonight|later|again|it)\b.*)?$", re.I)
DICTATE = re.compile(r"\b(?P<verb>text|email|e-mail|message|dm|tell|write to|reply to)\s+(?P<to>(?:the )?[\w'-]+(?: [A-Z][\w'-]+)?)(?: about [^,]+?)?\s+(?:and say|saying|that says|and tell (?:him|her|them)|to say)\s+(?P<body>.+)", re.I)
SENSITIVE = {
    "health": re.compile(r"\b(?:diagnos\w*|therap(?:y|ist)|surgery|pregnan\w*|medication|meds|hospital|sick|depress\w*|anxiety|panic attack|rehab|dentist|doctor|chemo|cancer|injur\w*|clinic|prescription)\b", re.I),
    "money": re.compile(r"\b(?:debt|in debt|behind on (?:her|his|their|my) rent|owes? (?:money|me)|salary|laid off|got fired|fired|broke|bankrupt\w*|loan|can't afford|tight this month)\b", re.I),
    "private life": re.compile(r"\b(?:divorce|breakup|broke up|cheat\w*|custody|arrest\w*|court date|lawyer)\b", re.I),
}
STOP = set("""a an the and or of to in on for with by is are be as at that this it its from into each every all any some not no
which their they there than then also more most very well so if but just really like i me my we our you your he she him her
them his hers was were has have had do does did done get got gonna going go want need needs should could would will can
let's lets it's that's i'm i'll okay ok um uh yeah about after before up out over what when where who how why""".split())


def content_words(s):
    return [re.sub(r"(?:'s|s)$", "", w) for w in re.findall(r"[a-z0-9][a-z0-9'-]*", s.lower()) if w not in STOP and len(w) > 1]


def tidy(s):
    s = re.sub(r"\s{2,}", " ", s).strip(" ,")
    for _ in range(3):
        s = LEAD_DISCOURSE.sub("", s).strip(" ,")
        s = TRAIL_CONJ.sub("", s).strip(" ,")
    s = re.sub(r"(?i)^i mean\b[\s,]*", "", s)
    s = re.sub(r"(?i)(?<=\s)i mean\b,?\s*", "", s)
    return s.strip(" ,")


def tidy_keep_marker(s):
    return re.sub(r"\s{2,}", " ", re.sub(r"^(?:(?:okay|ok|so|and|oh|um|uh|yeah)\b[\s,]*)+", "", s, flags=re.I)).strip(" ,")


def task_body(rest):
    rest = re.sub(r"^(?:(?:to|that|actually|really|just|seriously|also|definitely|probably|still|like)\s+)+", "", rest.strip(), flags=re.I)
    rest = STOPPERS.sub("", rest).strip(" ,")
    words = rest.split()
    return " ".join(words[:16]).rstrip(" ,"), len(words) > 16


# ---------------------------------------------------------------- lowercase names

# Transcripts often write names in lowercase ("tell priya to send the deck"). A lowercase word counts as a name only when it
# sits where a person goes (after tell/ask/remind/ping/email/text/have, or before will/can/needs to) and passes this guard,
# or when it's a name the note already wrote with a capital, a speaker label, or --me. Ordinary words never become names.
NAME_GUARD = STOP | set(WEEKDAYS) | set(MONTHS) | set(NUMWORD_VAL) | set("""
everyone everybody someone somebody anyone anybody nobody people person guys folks team group crew class everything something
anything nothing back around again later soon now first next last quickly real please maybe too both all each every other others
mom mum dad mama papa parents family sister brother sis bro roommate roommates landlord boss manager prof professor teacher tutor
coach doctor dentist neighbor neighbors friend friends kids kid wife husband partner girlfriend boyfriend grandma grandpa aunt uncle
cousin baby support customer customers client clients venue restaurant bakery store shop office hr it its list chat thread email
emails text texts address link file files deck doc docs invite reminder receipt fun time lunch dinner breakfast plans money enough
today tonight tomorrow morning afternoon evening night week weekend month year off up down over through in on out whether if
about for with without them themselves himself herself yourself myself ourselves him her us me you they he she we i who whoever
yes yeah nope sure thanks thank sorry hey hi hello bye already still even only also just really like
reception security admin facilities maintenance staff legal finance sales marketing ops management advisor counselor
nurse pharmacy bank insurance school work home campus uber lyft delivery front desk tech help
""".split())
ACTION_VERBS = set("""send book call email text bring grab pick order buy check confirm do make get handle look set write print pay
reply draft update finish review take share schedule cancel drive clean find fix move plan start submit sign ask tell invite reserve
cover bake cook help come go meet""".split())
LOWER_AFTER_VERB = re.compile(r"\b(?P<verb>tell|ask|remind|ping|email|e-mail|text|have)\s+(?P<name>[a-z][a-z'-]{1,19})\b(?P<after>[^.?!]{0,30})", re.I)
LOWER_BEFORE_MODAL = re.compile(r"(?:^|(?<=\band )|(?<=\bso )|(?<=\bthen )|(?<=, ))(?P<name>[a-z][a-z-]{1,19})(?='s gonna\b|\s(?:will|can|could|needs to|has to|should|is gonna|is going to|said|says|wants)\b)")
AFTER_OK = re.compile(r"^(?:\s*$|[,;]|\s+(?:to|if|whether|about|that|for|when|what|where|how|why|the|and|so|back|again|tonight|tomorrow|today|by|before|after|on|at)\b)", re.I)
PERSON_SLOT = re.compile(r"\b(?:tell|ask|remind|ping|email|e-mail|text|have|call|invite|message|dm|thank|meet|with|told|asked|from)\s+$", re.I)


def _cap(w):
    return w[:1].upper() + w[1:]


def lowercase_names(clauses, speakers, me):
    """-> {lowercase: Canonical} names found in owner positions. Rewrites those spots in the clauses with a capital."""
    known = {}
    for sp in speakers:
        if not re.match(r"(?:Speaker\s*\d+|S\d+)$", sp):
            known[sp.split()[0].lower()] = sp.split()[0]
    if me and not re.match(r"(?:Speaker\s*\d+|S\d+)$", me, re.I):
        known[me.split()[0].lower()] = _cap(me.split()[0])
    for c in clauses:
        for m in NAME_TOKEN.finditer(c["text"]):
            first = m.group(1).split()[0]
            starts_person = re.match(r"\s(?:said|says|told|asked|will|can|could|needs to|has to|should|is gonna|wants|knows|thinks)\b", c["text"][m.end(1):])
            if (m.start() > 0 or starts_person) and first.lower() not in NAME_GUARD:
                known.setdefault(first.lower(), first)
    flat = " ".join(c["text"] for c in clauses).lower()

    def common_noun(w):  # "the reception", "my coach": used as a thing somewhere in the note
        return re.search(rf"\b(?:the|a|an|my|your|our|their|his|her|this|that|some|any)\s+{re.escape(w)}\b", flat) is not None

    found = {}
    for c in clauses:
        for m in LOWER_AFTER_VERB.finditer(c["text"]):
            w = m.group("name")
            if not w.islower() or w in NAME_GUARD or w.endswith("'s") or common_noun(w):
                continue
            nxt = re.match(r"\s+([a-z']+)", m.group("after"))
            if m.group("verb").lower() == "have":
                ok = bool(nxt) and nxt.group(1) in ACTION_VERBS
            else:
                ok = w in known or bool(AFTER_OK.match(m.group("after")))
            if ok:
                found[w] = known.get(w, _cap(w))
    for c in clauses:
        for m in LOWER_BEFORE_MODAL.finditer(c["text"]):
            w = m.group("name")
            if w in known and w not in NAME_GUARD and not common_noun(w):
                found[w] = known[w]
    found.update({k: v for k, v in known.items() if k in found})
    known_all = {**{k: v for k, v in known.items() if k not in NAME_GUARD}, **found}
    if not known_all:
        return {}

    def fix(text):
        def one(m):
            w = m.group(0)
            if w not in known_all:
                return w
            before, after = text[:m.start()], text[m.end():]
            if w in found and (PERSON_SLOT.search(before) or re.match(r"(?:'s gonna\b|\s(?:will|can|could|needs to|has to|should|is gonna|is going to|said|says|wants)\b)", after)):
                return known_all[w]
            if w not in found and PERSON_SLOT.search(before) and re.match(r"^(?:'s)?(?:\s|$|[,.?!])", after):
                return known_all[w]
            return w
        return re.sub(r"\b[a-z][a-z-]{1,19}\b", one, text)

    for c in clauses:
        c["text"], c["raw"] = fix(c["text"]), fix(c["raw"])
    return found


# ---------------------------------------------------------------- main pass

def sweep(text, now=None, me=None, title=None, source=None):
    if not text or not text.strip():
        raise JanitorError("the transcript is empty. Paste the text your phone or app transcribed")
    if len(re.findall(r"[A-Za-z]{2,}", text)) < 5:
        raise JanitorError("that doesn't look like a transcript (fewer than 5 words). Paste the transcribed text of the voice note")
    now = date.fromisoformat(now) if isinstance(now, str) else (now or date.today())
    segs, speakers = parse_segments(text)
    if not segs:
        raise JanitorError("no words found in the transcript")
    multi = len(speakers) >= 2
    if me and multi and me not in speakers:
        low = {s.lower(): s for s in speakers}
        if me.lower() in low:
            me = low[me.lower()]
        else:
            raise JanitorError(f"--me '{me}' isn't one of the speakers: {', '.join(speakers)}")
    stats = {}
    words_in = len(re.findall(r"[\w']+", "\n".join(s["text"] for s in segs)))
    corrections, clauses = [], []
    for si, seg in enumerate(segs):
        t = sweep_fillers(seg["text"], stats)
        t = collapse_repeats(t, stats)
        for raw, q in split_clauses(t):
            n_before = len(corrections)
            fixed, dropped = resolve_corrections(raw, seg["ts"], seg["speaker"], corrections)
            rephrased = [k["old"] for k in corrections[n_before:] if k["kind"] == "rephrase"]
            starts_mark = re.match(rf"^(?:(?:oh|okay|ok|so|and|um|ugh)\s+)*(?P<m>{STRONG_MARK}|{CHANGE_MARK}|actually|wait)\b[,]?\s*", fixed, re.I)
            c = {"id": f"c{len(clauses) + 1}", "seg": si, "ts": seg["ts"], "speaker": seg["speaker"], "q": q or fixed.rstrip().endswith("?"),
                 "starts_mark": starts_mark.group("m").lower() if starts_mark else None, "body_after_mark": fixed[starts_mark.end():] if starts_mark else None}
            c["text"] = tidy(fixed.rstrip("?"))
            c["raw"] = fixed
            if rephrased:
                c["rephrased_from"] = rephrased[-1]
            if c["text"] and len(re.findall(r"[a-z]", c["text"], re.I)) >= 2:
                clauses.append(c)
            elif dropped:
                pass
    if not clauses:
        raise JanitorError("after sweeping out the fillers, nothing was left. Is this the whole transcript?")
    lower_names = lowercase_names(clauses, speakers, me)

    # cross-clause corrections: "actually make it ten" right after "book for eight people"
    for i, c in enumerate(clauses):
        if not c["starts_mark"]:
            continue
        body = c["body_after_mark"] or ""
        for _ in range(3):
            body = LEAD_CHANGE.sub("", LEAD_WEAK.sub("", body, count=1), count=1)
        b_all = find_values(body, bare_words=True)
        if not b_all or b_all[0]["start"] > 2:
            continue
        for j in range(i - 1, max(-1, i - 4), -1):
            p = clauses[j]
            if p["speaker"] != c["speaker"] and c["starts_mark"] not in ("wait no", "no wait", "actually no", "no actually", "no no"):
                continue
            pairs = pair_values(b_all, find_values(p["text"]))
            if pairs:
                for old, new in pairs:
                    corrections.append(correction_record(old, new, full_text(old, new), c["starts_mark"],
                                                         f"{p['text']} ... {tidy_keep_marker(c['raw'])}", c["ts"], c["speaker"], across=[p["id"], c["id"]]))
                    p.setdefault("superseded", []).append({"old": old["text"], "new": new["text"], "by": c["id"]})
                break

    # restated per-person money ("40 bucks a head" ... later "30 a head")
    seen_money = {}
    for c in clauses:
        for v in find_values(c["text"]):
            if v["kind"] != "money":
                continue
            unit = re.search(r"(?:a|per) (head|person|guest|night|month|week)|each", v["text"], re.I)
            key = unit.group(1) if unit and unit.group(1) else ("each" if unit else None)
            if not key:
                continue
            key = "person" if key in ("head", "person", "guest") else key
            if key in seen_money and seen_money[key][0]["value"] != v["value"]:
                old_v, old_c = seen_money[key]
                if not any(k["kind"] == "money" and words_to_num(re.sub(r"[^\d.]", "", k.get("old_value") or "") or "x") == old_v["value"]
                           and str(k.get("new_value")) == fmt_num(v["value"]) for k in corrections):
                    corrections.append({"kind": "money", "old": old_v["text"], "new": v["text"], "old_value": fmt_num(old_v["value"]),
                                        "new_value": fmt_num(v["value"]), "marker": "restated later", "said": f"{old_c['text']} ... {c['text']}",
                                        "ts": c["ts"], "speaker": c["speaker"], "across": [old_c["id"], c["id"]]})
                    if old_c["id"] != c["id"]:
                        old_c.setdefault("superseded", []).append({"old": old_v["text"], "new": v["text"], "by": c["id"]})
            seen_money[key] = (v, c)
    uniq, seen = [], set()
    for k in corrections:
        sig = (k["kind"], str(k.get("old_value") or k["old"]).lower(), str(k.get("new_value") or k["new"]).lower())
        if sig not in seen:
            seen.add(sig)
            uniq.append(k)
    corrections = uniq
    for i, k in enumerate(corrections, 1):
        k["id"] = f"x{i}"

    # classify and extract
    tasks, decisions, questions, ideas, notes_ = [], [], [], [], []
    other = {s: [o for o in speakers if o != s] for s in speakers}

    def owner_for(who, c):
        spk = c["speaker"]
        w = who.lower()
        if w in ("i", "me"):
            return spk if multi else "you"
        if w == "we":
            return ("both" if len(speakers) == 2 else "everyone") if multi else "we"
        if w == "you":
            if multi:
                return other[spk][0] if len(other.get(spk, [])) == 1 else "unclear"
            return "you"
        if w in ("someone", "somebody", "unassigned"):
            return "unassigned"
        return who

    for c in clauses:
        t = c["text"]
        tl = t.lower()
        sup = c.get("superseded", [])
        if IDEA.search(tl):
            kind = "idea"
        elif REQUEST.match(tl) or (TASK_OTHER.search(t) and re.search(r"\b(?:can|could|would|will) you\b", tl) and not c["q"]):
            kind = "task"
        elif c["q"] or QUESTION_START.match(tl) or QUESTION_ANY.search(tl):
            kind = "question"
        elif DECISION.search(tl) or DECISION.search(c.get("raw", "").lower()):
            kind = "decision"
        elif TASK_HAVE.match(t) or TASK_OTHER.search(t) or TASK_NEED.match(t) or TASK_PRON.search(t) or TASK_CONTRACT.search(t) or TASK_PASSIVE.match(t) or IMPERATIVE.match(t) or TASK_NAME.search(t):
            kind = "task"
        else:
            kind = "note"
        c["kind"] = kind
        base = {"quote": t, "ts": c["ts"], "speaker": c["speaker"], "clause": c["id"]}
        if sup:
            base["changed_later"] = [f"{s['old']} -> {s['new']}" for s in sup]
        if kind == "idea":
            ideas.append(dict(base, idea=t))
        elif kind == "question":
            questions.append(dict(base, question=t + "?"))
        elif kind == "decision":
            decisions.append(dict(base, decision=t, superseded=bool(sup)))
        elif kind == "note":
            notes_.append(dict(base, note=t))
        else:
            who, rest, assigned_by = None, None, None
            m = TASK_OTHER.search(t)
            if m and len(t[:m.start()].split()) <= 2:
                cue = m.group("cue").lower()
                rest = ("make sure " if cue.startswith("make sure") else "") + m.group("rest")
                if "you" in cue.split():
                    who = "you"
                elif cue.startswith(("someone", "somebody")):
                    who = "unassigned"
                else:
                    who = "i"
            if who is None:
                m = TASK_HAVE.match(t)
                if m and m.group("who")[0].isupper():
                    who, rest = m.group("who"), m.group("rest")
            if who is None:
                m = REQUEST.match(tl)
                if m:
                    who, rest = "you", t[m.end():]
            if who is None:
                for rx in (TASK_PRON, TASK_CONTRACT):
                    m = rx.search(t)
                    if m:
                        who, rest = m.group("who"), m.group("rest")
                        break
            if who is None:
                m = TASK_NEED.match(t)
                if m:
                    who, rest = m.group("who"), "need " + m.group("rest")
            if who is None:
                m = TASK_PASSIVE.match(t)
                if m:
                    who, rest = "unassigned", m.group("rest")
            if who is None and IMPERATIVE.match(t):
                who, rest = "i", t
            if who is None:
                m = TASK_NAME.search(t)
                if m:
                    who, rest = m.group("who"), m.group("rest")
            if who is None:
                notes_.append(dict(base, note=t))
                c["kind"] = "note"
                continue
            body, cut = task_body(rest)
            owner = owner_for(who, c)
            if multi and owner not in ("both", "everyone", "unclear", "unassigned") and owner != c["speaker"]:
                assigned_by = c["speaker"]
            if assigned_by:
                body = re.sub(r"\bme\b", assigned_by, body)
                body = re.sub(r"\bmy\b", f"{assigned_by}'s", body)
            task = dict(base, task=body, owner=owner, assigned_by=assigned_by)
            if cut:
                task["trimmed"] = True
            for s in sup:
                task["task"] = re.sub(rf"\b{re.escape(s['old'])}\b", s["new"], task["task"], flags=re.I)
            dvals = [v for v in find_values(t) if v["kind"] == "date"]
            if dvals:
                pick = next((v for v in dvals if re.search(r"\b(?:by|before|until|till|on|due)\s+$", t[:v["start"]], re.I)), dvals[-1])
                prep = re.search(r"\b(by|before|until|till|on|due)\s+$", t[:pick["start"]], re.I)
                iso, label, amb, note = resolve_date(pick["text"], now)
                task.update(due=iso, due_label=label, due_said=(prep.group(1) + " " if prep else "") + pick["text"])
                if amb or note:
                    task["due_note"] = note
                    task["due_ambiguous"] = amb
            tvals = [v for v in find_values(t) if v["kind"] == "time"]
            if tvals:
                task["time"] = tvals[0]["text"]
            prev = [x for x in tasks if x["clause"] in [cc["id"] for cc in clauses[max(0, clauses.index(c) - 3):clauses.index(c)]]]
            pron_same = prev and re.match(r"^([\w'-]+) (?:it|that|this|her|him|them)\b", body, re.I) and \
                prev[-1]["task"].split()[0].lower() == body.split()[0].lower() and (prev[-1]["owner"] == owner or not multi)
            if (THIN_TASK.match(body) or pron_same) and prev:
                tgt = prev[-1]
                tgt.setdefault("confirmed_by", []).append({"speaker": c["speaker"], "quote": t, "ts": c["ts"]})
                if task.get("due") and (not tgt.get("due") or owner == tgt["owner"]):
                    if tgt.get("due_said"):
                        tgt["due_changed"] = f"{tgt['due_said']} -> {task['due_said']}"
                    for k in ("due_note", "due_ambiguous"):
                        tgt.pop(k, None)
                    tgt.update({k: task[k] for k in ("due", "due_label", "due_said", "due_note", "due_ambiguous") if k in task})
                    tgt["due_from"] = t
                if multi and tgt["owner"] in ("unclear",) and owner not in ("both", "everyone"):
                    tgt["owner"] = owner
                c["kind"] = "confirmation"
                continue
            prev_q = [x for x in questions if x["clause"] == clauses[clauses.index(c) - 1]["id"]] if clauses.index(c) > 0 else []
            if THIN_QUESTION_TASK.match(body) and prev_q:
                prev_q[-1]["you_said"] = t
                c["kind"] = "question-followup"
                continue
            if (THIN_OBJECT.match(body) or re.match(r"^[\w'-]+(?: up| out)? (?:this|it|that|them)\b", body, re.I)) and clauses.index(c) > 0:
                task["context"] = c.get("rephrased_from") or clauses[clauses.index(c) - 1]["text"]
            tasks.append(task)

    # duplicates
    def same_task(a, b):
        ca, cb = set(content_words(a["task"])), set(content_words(b["task"]))
        if not ca or not cb:
            return False
        overlap = len(ca & cb) / min(len(ca), len(cb))
        owners_ok = a["owner"] == b["owner"] or "unassigned" in (a["owner"], b["owner"])
        return owners_ok and ((overlap >= 0.8 and min(len(ca), len(cb)) >= 2) or SequenceMatcher(None, a["task"].lower(), b["task"].lower()).ratio() >= 0.85)
    for i, t in enumerate(tasks, 1):
        t["id"] = f"t{i}"
        t["duplicate_of"] = None
    for i, t in enumerate(tasks):
        for o in tasks[:i]:
            if o["duplicate_of"] is None and same_task(o, t):
                t["duplicate_of"] = o["id"]
                o.setdefault("also_said", []).append({"ts": t["ts"], "quote": t["quote"]})
                if t.get("due") and t.get("due") != o.get("due"):
                    if o.get("due_label"):
                        o["due_changed"] = f"{o['due_said']} -> {t['due_said']}"
                    for k in ("due_note", "due_ambiguous"):
                        o.pop(k, None)
                    o.update({k: t[k] for k in ("due", "due_label", "due_said", "due_note", "due_ambiguous") if k in t})
                break
    for t in tasks:
        if multi:
            t["mine"] = None if not me else (t["owner"] == me or t["owner"] in ("both", "everyone"))
        else:
            t["mine"] = t["owner"] in ("you", "we") or bool(me and t["owner"].lower() == me.split()[0].lower())
    for i, x in enumerate(decisions, 1):
        x["id"] = f"d{i}"
    for i, x in enumerate(questions, 1):
        x["id"] = f"q{i}"
    for i, x in enumerate(ideas, 1):
        x["id"] = f"i{i}"

    # decisions changed later by a later decision on the same thing
    for i, d in enumerate(decisions):
        for later in decisions[i + 1:]:
            dv = {v["kind"]: value_key(v, now) for v in find_values(d["decision"]) if v["kind"] in ("date", "time", "count")}
            lv = {v["kind"]: value_key(v, now) for v in find_values(later["decision"]) if v["kind"] in ("date", "time", "count")}
            clash = [k for k in dv if k in lv and dv[k] != lv[k]]
            vals = {w for v in find_values(d["decision"]) + find_values(later["decision"]) for w in content_words(v["text"])}
            shared = set(content_words(d["decision"])) & set(content_words(later["decision"])) - vals
            if clash and shared:
                d["superseded"] = True
                d["superseded_by"] = later["id"]

    # questions maybe answered later
    for q in questions:
        qw = set(content_words(q["question"]))
        for d in decisions:
            if d["clause"] > q["clause"] or int(d["clause"][1:]) > int(q["clause"][1:]):
                if len(qw & set(content_words(d["decision"]))) >= 2:
                    q["maybe_answered_by"] = d["id"]

    # people and names
    names = {}
    flat = " ".join(c["text"] for c in clauses)
    person_before = re.compile(r"\b(?:ask|tell|text|call|email|e-mail|remind|ping|have|invite|message|dm|thank|meet|with|and|for|told|asked)\s+$", re.I)
    person_after = re.compile(r"^(?:'s\b|\s(?:said|says|knows|brings|wants|needs|thinks|has|can|will|is gonna|'s gonna|should|asked|told|might|could|would|and i|brings)\b)", re.I)
    not_names = set(WEEKDAYS) | set(MONTHS) | {"i", "i'm", "i'll", "i'd", "i've", "okay", "ok", "god", "oh", "um", "uh", "yeah", "final",
                                              "first", "second", "third", "fourth", "fifth", "android", "iphone", "api", "speaker"}
    for c in clauses:
        for m in NAME_TOKEN.finditer(c["text"]):
            nm = m.group(1)
            if nm.split()[0].lower() in not_names or nm.split()[0].lower().rstrip("s") in not_names or (m.start() == 0 and nm.lower() in STOP):
                continue
            if m.start() == 0 and not person_after.match(c["text"][m.end(1):]):
                continue
            before, after = c["text"][:m.start()], c["text"][m.end(1):]
            e = names.setdefault(nm, {"name": nm, "mentions": 0, "person": False, "first_ts": c["ts"]})
            e["mentions"] += 1
            if person_before.search(before) and not re.search(r"\b(?:with|for)\s+$", before, re.I) or person_after.match(after):
                e["person"] = True
    for nm in list(names):  # "Casa" and "Casa Lumen": keep the long one
        for other_nm in names:
            if nm != other_nm and other_nm.startswith(nm + " "):
                names[other_nm]["mentions"] += names[nm]["mentions"]
                names[other_nm]["person"] = names[other_nm]["person"] or names[nm]["person"]
                names.pop(nm, None)
                break
    people = [n for n in names.values() if n["person"]]
    places_or_things = [n for n in names.values() if not n["person"]]
    for nm in (n["name"] for n in people):
        for t in tasks:
            if re.search(rf"\b{re.escape(nm)}\b", t["task"]) and t["owner"] in ("you", "we") and re.match(rf"^{re.escape(nm)}\b", t["task"]):
                pass

    # numbers, dictated messages, sensitive bits
    numbers = []
    for c in clauses:
        for v in find_values(c["text"]):
            item = {"kind": v["kind"], "text": v["text"], "ts": c["ts"], "clause": c["id"]}
            if v["kind"] == "date":
                iso, label, amb, note = resolve_date(v["text"], now)
                item.update(date=iso, label=label)
            elif v.get("value") is not None:
                item["value"] = v["value"] if isinstance(v["value"], str) else fmt_num(v["value"])
            numbers.append(item)
    dictated = []
    for c in clauses:
        m = DICTATE.search(c["text"])
        if m:
            dictated.append({"to": m.group("to"), "channel": m.group("verb").lower(), "points": m.group("body"), "quote": c["text"], "ts": c["ts"], "speaker": c["speaker"]})
    sensitive = []
    for c in clauses:
        for topic, rx in SENSITIVE.items():
            if rx.search(c["text"]):
                whose = "someone else's" if (multi and c["speaker"] != me) or re.search(r"\b(?:my|his|her|their) (?:sister|brother|mom|dad|mother|father|friend|roommate|boss|cousin|aunt|uncle|grandma|grandpa|partner|wife|husband|girlfriend|boyfriend)\b|\b(?:he|she|they)(?:'s| is| are| has| have)\b", c["text"], re.I) else ("a speaker's own" if multi else "your own")
                sensitive.append({"topic": topic, "whose": whose, "clause": c["id"], "quote": c["text"], "ts": c["ts"], "speaker": c["speaker"]})

    clean_lines, cur = [], None
    for c in clauses:
        if c["kind"] == "question-followup" and False:
            continue
        s = c["text"][0].upper() + c["text"][1:]
        s += "?" if c["kind"] == "question" or c["q"] else "."
        key = (c["seg"])
        if key != cur:
            prefix = (f"[{c['ts']}] " if c["ts"] else "") + (f"{c['speaker']}: " if c["speaker"] else "")
            clean_lines.append(prefix + s)
            cur = key
        else:
            clean_lines[-1] += " " + s
    clean = "\n".join(clean_lines)
    words_out = len(re.findall(r"[\w']+", " ".join(c["text"] for c in clauses)))
    last_ts = next((c["ts"] for c in reversed(clauses) if c["ts"]), None)
    warnings = []
    if multi and not me:
        warnings.append("more than one speaker and no --me: owners are speaker labels; ask which speaker is the user")
    if not any(s["ts"] for s in segs):
        warnings.append("no timestamps in the transcript; items point to their quote only")
    if words_in > 60 and not any(ch in text for ch in ".?!") and len(clauses) < words_in / 60:
        warnings.append("very long run-on with no punctuation; some clauses may be long")
    for t in tasks:
        if t.get("due_ambiguous"):
            warnings.append(f"{t['id']}: {t['due_note']}; read as {t['due_label']}")
    return {
        "title": title or (Path(source).stem.replace("-", " ").replace("_", " ") if source else "your voice note"),
        "source": Path(source).name if source else None,
        "now": now.isoformat(), "now_label": f"{now:%a} {now:%b} {now.day} {now.year}",
        "speakers": speakers, "multi_speaker": multi, "me": me,
        "stats": {"words_in": words_in, "words_out": words_out, "fillers_removed": {k: v for k, v in sorted(stats.items()) if k != "repeats"},
                  "repeats_removed": stats.get("repeats", 0), "length": last_ts, "clauses": len(clauses)},
        "clean": clean,
        "clauses": [{k: c[k] for k in ("id", "ts", "speaker", "kind", "text") if k in c} | ({"superseded": c["superseded"]} if c.get("superseded") else {}) for c in clauses],
        "tasks": tasks, "decisions": decisions, "questions": questions, "ideas": ideas,
        "corrections": corrections, "people": people, "other_names": places_or_things, "numbers": numbers,
        "dictated_messages": dictated, "sensitive": sensitive, "warnings": warnings,
    }


# ---------- calendar (.ics) export: RFC 5545, stdlib only ----------

def _ics_esc(s):
    return str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\n").replace("\n", "\\n")


def _ics_fold(line):
    """Fold lines longer than 75 octets (continuation lines start with one space)."""
    if len(line.encode("utf-8")) <= 75:
        return line
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > (75 if not out else 74):
            out.append(cur)
            cur, size = "", 0
        cur += ch
        size += n
    out.append(cur)
    return "\r\n ".join(out)


def write_ics(path, events, skill, stamp):
    """events: [{summary, start (date or datetime), end?, description?, rrule?}]. stamp: the run's date (DTSTAMP)."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:-//AbhinavT27//{skill}//EN", "CALSCALE:GREGORIAN", "METHOD:PUBLISH"]
    for ev in events:
        start = ev["start"]
        key = f"{ev['summary']}|{start.isoformat()}|{ev.get('description', '')}"
        lines += ["BEGIN:VEVENT", f"UID:{hashlib.sha1(key.encode('utf-8')).hexdigest()[:20]}@{skill}", f"DTSTAMP:{stamp:%Y%m%d}T000000Z"]
        if isinstance(start, _dt.datetime):
            end = ev.get("end") or start + timedelta(hours=1)
            lines += [f"DTSTART:{start:%Y%m%dT%H%M%S}", f"DTEND:{end:%Y%m%dT%H%M%S}"]
        else:
            end = ev.get("end") or start + timedelta(days=1)
            lines += [f"DTSTART;VALUE=DATE:{start:%Y%m%d}", f"DTEND;VALUE=DATE:{end:%Y%m%d}"]
        lines.append("SUMMARY:" + _ics_esc(ev["summary"]))
        if ev.get("description"):
            lines.append("DESCRIPTION:" + _ics_esc(ev["description"]))
        if ev.get("rrule"):
            lines.append("RRULE:" + ev["rrule"])
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    Path(path).write_bytes(("\r\n".join(_ics_fold(l) for l in lines) + "\r\n").encode("utf-8"))
    return Path(path)


def clock_time(text):
    """'at 7:30' -> (19, 30), '3pm' -> (15, 0), 'noon' -> (12, 0). A bare 1-7 with no am/pm reads as evening. None if unclear."""
    t = re.sub(r"^(?:at|by|around|until|till|from)\s+", "", (text or "").lower().strip())
    if t.startswith("noon"):
        return 12, 0
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", t)
    if m:
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    else:
        m = re.match(rf"({'|'.join(UNITS[1:13])})(?: (thirty|fifteen|forty[ -]five))?", t)
        if not m:
            return None
        h, mi, ap = UNITS.index(m.group(1)), {"thirty": 30, "fifteen": 15}.get(m.group(2) or "", 45 if m.group(2) else 0), ""
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap and 1 <= h <= 7:
        h += 12
    return (h, mi) if 0 <= h <= 23 and 0 <= mi <= 59 else None


def write_exports(d, folder):
    """.voice/todos.ics (to-dos with a due date: timed if the note gave a time, else all-day) and .voice/todos.csv (every to-do)."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    live = [t for t in d["tasks"] if not t["duplicate_of"]]
    events = []
    for t in live:
        if not t.get("due"):
            continue
        day = date.fromisoformat(t["due"])
        hm = clock_time(t.get("time"))
        start = _dt.datetime(day.year, day.month, day.day, *hm) if hm else day
        who = "" if t["owner"] in ("you", "we") else f" ({t['owner']})"
        desc = f'Said: "{t["quote"]}"' + (f" at {t['ts']}" if t.get("ts") else "") + f"\nFrom: {d['title']} (Voice Note Janitor)"
        events.append({"summary": t["task"][:1].upper() + t["task"][1:] + who, "start": start, "description": desc})
    ics = write_ics(folder / "todos.ics", events, "voice-note-janitor", date.fromisoformat(d["now"]))
    csv_path = folder / "todos.csv"
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["task", "owner", "due", "time", "source quote", "timestamp"])
        for t in live:
            w.writerow([t["task"], t["owner"], t.get("due") or "", t.get("time") or "", t["quote"], t.get("ts") or ""])
    return ics, csv_path


# ---------------------------------------------------------------- digest + CLI

def digest(d):
    st = d["stats"]
    fill = ", ".join(f'{n} "{k}"' for k, n in sorted(st["fillers_removed"].items(), key=lambda kv: -kv[1]))
    out = [f"Voice Note Janitor: {d['title']} (now = {d['now_label']})",
           f"{st['words_in']} words in, {st['words_out']} out. Swept: {fill or 'no fillers'}" + (f", {st['repeats_removed']} repeats" if st["repeats_removed"] else "") + ".",
           f"{len(d['speakers']) or 1} speaker{'s' if len(d['speakers']) > 1 else ''}" + (f" ({', '.join(d['speakers'])})" if d["speakers"] else "") + (f", {st['length']} long" if st["length"] else "") + "."]
    live_d = [x for x in d["decisions"] if not x.get("superseded")]
    out.append(f"Decided ({len(live_d)}): " + " | ".join(f"{x['id']} {x['decision'][:60]}" for x in live_d))
    live_t = [t for t in d["tasks"] if not t["duplicate_of"]]
    out.append(f"To do ({len(live_t)}):")
    for t in live_t:
        bits = [t["owner"]] + ([f"due {t['due_label']}"] if t.get("due_label") else []) + (["said twice"] if t.get("also_said") else []) + ([f"asked by {t['assigned_by']}"] if t.get("assigned_by") else [])
        out.append(f"  {t['id']} {t['task'][:70]} [{', '.join(bits)}]" + (f" @{t['ts']}" if t["ts"] else ""))
    if d["corrections"]:
        out.append(f"Changed mid-note ({len(d['corrections'])}): " + " | ".join(f"{k['old']} -> {k['new']}" + (f" @{k['ts']}" if k["ts"] else "") for k in d["corrections"]))
    out.append(f"Open ({len(d['questions'])}), ideas ({len(d['ideas'])}), people: {', '.join(p['name'] for p in d['people']) or 'none named'}")
    if d["dictated_messages"]:
        out.append(f"Dictated messages: {len(d['dictated_messages'])} (draft only if asked)")
    if d["sensitive"]:
        out.append(f"Sensitive bits: {len(d['sensitive'])} ({', '.join(sorted({s['topic'] for s in d['sensitive']}))}); summarize, don't expand")
    for w in d["warnings"]:
        out.append(f"Note: {w}")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("transcript", nargs="?", help="transcript text file, or - for stdin")
    ap.add_argument("--now", help="today's date YYYY-MM-DD, for 'tomorrow' and 'Friday' (default: today)")
    ap.add_argument("--me", help="which speaker is the user, in a multi-speaker transcript")
    ap.add_argument("--title")
    ap.add_argument("--out", default=".voice/notes.json")
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.demo or not a.transcript:
            path, a.now = DEMO_FILE, a.now or DEMO_NOW
            a.title = a.title or "Mira's birthday dinner (demo)"
            text = path.read_text(encoding="utf-8")
        elif a.transcript == "-":
            path, text = None, sys.stdin.read()
        else:
            path = Path(a.transcript)
            if path.suffix.lower() in AUDIO_EXT:
                raise JanitorError(f"{path.name} is an audio file, and this skill can't listen to audio. Paste the transcript your phone "
                                   "made (iPhone Voice Memos: tap the note, then the transcript icon; Android Recorder: the Transcript tab)")
            raw = path.read_bytes()
            if b"\x00" in raw[:2000]:
                raise JanitorError(f"{path.name} isn't a text file. Paste the transcript as text")
            text = raw.decode("utf-8-sig", errors="replace")
        if a.now:
            try:
                date.fromisoformat(a.now)
            except ValueError:
                raise JanitorError(f"--now must look like 2027-01-11, not '{a.now}'")
        d = sweep(text, a.now, a.me, a.title, str(path) if path else None)
    except FileNotFoundError:
        print(f"error: no file at {a.transcript}", file=sys.stderr)
        return 2
    except JanitorError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    print(digest(d))
    print(f"Saved {out}")
    ics, csv_path = write_exports(d, out.parent)
    dated = sum(1 for t in d["tasks"] if not t["duplicate_of"] and t.get("due"))
    print(f"Export: {ics} ({dated} dated to-do{'s' if dated != 1 else ''} as calendar events), {csv_path} (every to-do)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
