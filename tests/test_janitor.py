import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import janitor  # noqa: E402
import check_voice  # noqa: E402

S = ROOT / "samples"
NOW = "2027-01-11"  # a Monday


def sweep(text, **kw):
    return janitor.sweep(text, kw.pop("now", NOW), **kw)


def sample(name, **kw):
    return janitor.sweep((S / f"{name}.txt").read_text(), NOW, source=str(S / f"{name}.txt"), **kw)


def fixes(d):
    return [(k["kind"], k["old"], k["new"]) for k in d["corrections"]]


class TestSweep(unittest.TestCase):
    def test_like_verb_kept_filler_dropped(self):
        d = sweep("so um I like the blue one better and it looks like rain but like we should go anyway okay")
        self.assertIn("I like the blue one", d["clean"])
        self.assertIn("looks like rain", d["clean"])
        self.assertNotIn("but like", d["clean"].lower())
        self.assertNotIn("um", d["clean"].lower().split())

    def test_like_before_number_keeps_their_words(self):
        # recorded-run bug: "like five" came out as "about five". Hedges and numbers stay exactly as said.
        d = sweep("the budget is like 40 bucks and I need to talk to like five students this week")
        self.assertIn("like 40 bucks", d["clean"])
        self.assertIn("like five students", d["clean"])
        self.assertNotIn("about", d["clean"].lower())
        self.assertNotIn("like", d["stats"]["fillers_removed"])
        t = next(t for t in d["tasks"] if "students" in t["task"])
        self.assertIn("like five students", t["quote"])
        d2 = sweep("okay so we're going with like five tables for the fair and we decided on like 7:30 for setup")
        self.assertTrue(any("like five tables" in x["decision"] for x in d2["decisions"]), d2["decisions"])
        self.assertIn("like 7:30", d2["clean"])
        self.assertIn("I'd like 5 copies", sweep("so um I'd like 5 copies of the flyer by Friday okay")["clean"])

    def test_corrected_hedged_number_keeps_only_the_new_value(self):
        d = sweep("it's gonna be like eight people no wait ten if Theo brings his roommates")
        self.assertIn(("count", "eight people", "ten people"), fixes(d))
        self.assertIn("ten people", d["clean"])
        self.assertNotIn("eight", d["clean"])

    def test_you_know_kept_when_it_means_something(self):
        d = sweep("it was you know kind of loud but do you know the place on Main Street I think we should go there")
        self.assertIn("do you know the place", d["clean"])
        self.assertEqual(d["stats"]["fillers_removed"].get("you know"), 1)

    def test_stutters_collapse_but_not_numbers(self):
        d = sweep("we should we should order the the stickers and the dinner is at 7:30 30 bucks a head okay")
        self.assertIn("we should order the stickers", d["clean"].lower())
        self.assertIn("7:30 30 bucks", d["clean"])


class TestCorrections(unittest.TestCase):
    def test_demo_catches_no_wait_actually(self):
        d = sample("birthday-dinner-walk")
        f = fixes(d)
        self.assertIn(("date", "Friday", "Saturday"), f)
        self.assertIn(("count", "eight people", "ten people"), f)
        self.assertIn(("time", "at 7", "at 7:30"), f)
        self.assertIn(("money", "40 bucks a head", "30 a head"), f)
        self.assertIn("I'm thinking Saturday because", d["clean"])
        self.assertIn("The dinner is at 7:30", d["clean"])

    def test_name_and_label_corrections(self):
        d = sweep("okay invite Sam to the meeting no wait invite Priya she's running the booth and that's it for now")
        self.assertIn(("rephrase", "invite Sam to the meeting", "invite Priya she's running the booth"), fixes(d))
        d2 = sample("startup-idea-ramble")
        self.assertIn(("name", "Huddle", "StudyDock"), fixes(d2))
        d3 = sweep("so the working name is huddle actually no make it studydock because huddle is taken okay cool")
        self.assertIn(("name", "huddle", "studydock"), fixes(d3))

    def test_date_with_preposition_and_scratch_that_count(self):
        d = sweep("I need to email Jordan the file by tomorrow no wait by Wednesday and we need like 50 copies scratch that 80 copies for the fair")
        self.assertIn(("date", "tomorrow", "Wednesday"), fixes(d))
        self.assertIn(("count", "50 copies", "80 copies"), fixes(d))
        t = d["tasks"][0]
        self.assertEqual((t["due"], t["due_said"]), ("2027-01-13", "by Wednesday"))
        self.assertNotIn("by by", d["clean"])

    def test_other_speaker_corrects_two_numbers(self):
        d = sample("roommate-call", me="Speaker 1")
        self.assertIn(("number", "60", "66"), fixes(d))
        self.assertIn(("money", "30 each", "33 each"), fixes(d))
        self.assertTrue(all(k["speaker"] == "Speaker 2" for k in d["corrections"]))

    def test_imperative_rephrase_keeps_old_as_context(self):
        d = sweep("make sure the printer has paper call the venue about parking actually no email them it's easier")
        t = next(t for t in d["tasks"] if t["task"].startswith("email them"))
        self.assertEqual(t["context"], "call the venue about parking")
        self.assertTrue(any(t["task"] == "make sure the printer has paper" for t in d["tasks"]))


class TestExtract(unittest.TestCase):
    def test_demo_tasks_owner_due_and_duplicate(self):
        d = sample("birthday-dinner-walk")
        live = [t for t in d["tasks"] if not t["duplicate_of"]]
        self.assertEqual(len(live), 7)
        book = next(t for t in live if t["task"].startswith("book the table"))
        self.assertEqual(book["due"], "2027-01-12")  # "this week", then "do it tomorrow"
        self.assertEqual(len(book["also_said"]), 1)
        cake = next(t for t in live if "cake has to be ordered" in t["task"])
        self.assertEqual((cake["owner"], cake["due"]), ("unassigned", "2027-01-14"))
        check = next(t for t in live if t["task"].startswith("double check"))
        self.assertIn("vegetarian", check["context"])

    def test_demo_buckets_and_people(self):
        d = sample("birthday-dinner-walk")
        self.assertEqual(len(d["decisions"]), 4)
        self.assertEqual(len(d["questions"]), 2)
        self.assertEqual(len(d["ideas"]), 2)
        self.assertEqual(d["questions"][0]["you_said"], "I don't know I gotta figure that out")
        self.assertEqual({p["name"] for p in d["people"]}, {"Mira", "Theo", "Dev"})
        self.assertNotIn("Fourth", {n["name"] for n in d["people"] + d["other_names"]})

    def test_two_speakers_attribution_and_confirmations(self):
        d = sample("roommate-call", me="Speaker 1")
        email = d["tasks"][0]
        self.assertEqual((email["owner"], email["assigned_by"], email["mine"]), ("Speaker 2", "Speaker 1", False))
        self.assertEqual(email["due_said"], "tonight")  # from "I'll do it tonight"
        pay = next(t for t in d["tasks"] if t["task"].startswith("pay"))
        self.assertEqual(pay["task"], "pay Speaker 2 back for it by Friday")
        self.assertTrue(pay["mine"])
        self.assertEqual(len(d["dictated_messages"]), 1)
        self.assertEqual({s["topic"] for s in d["sensitive"]}, {"health", "money"})
        self.assertIn("it's trash on Tuesdays and we switch every week", [x["decision"] for x in d["decisions"]])

    def test_noun_after_word_is_not_split(self):
        d = sweep("should we get a cleaning schedule for the bathroom too or is that overkill I honestly don't mind")
        self.assertEqual(d["questions"][0]["quote"].split()[:6], ["should", "we", "get", "a", "cleaning", "schedule"])
        self.assertEqual(d["tasks"], [])

    def test_dictated_message_not_split(self):
        d = sweep("can you email the landlord about the heater and say it's broken and we need someone to come out this week please")
        self.assertEqual(len(d["tasks"]), 1)
        self.assertEqual(d["tasks"][0]["task"], "email the landlord about the heater")

    def test_dates(self):
        now = janitor.date.fromisoformat(NOW)
        self.assertEqual(janitor.resolve_date("tomorrow", now)[0], "2027-01-12")
        self.assertEqual(janitor.resolve_date("Friday", now)[0], "2027-01-15")
        iso, label, amb, note = janitor.resolve_date("next friday", now)
        self.assertEqual((iso, amb), ("2027-01-22", True))
        self.assertEqual(janitor.resolve_date("this week", now)[0], "2027-01-17")
        self.assertEqual(janitor.resolve_date("jan 2", now)[0], "2028-01-02")
        self.assertEqual(janitor.resolve_date("jan 9", now)[0], "2027-01-09")  # a few days ago stays this year
        self.assertEqual(janitor.words_to_num("forty five"), 45)
        self.assertEqual(janitor.words_to_num("a hundred"), 100)

    def test_inline_speaker_labels_and_me(self):
        text = "Ren: [00:02] are we doing the trip in March or April\nKai: [00:05] April. Final answer April 10th.\nRen: [00:09] ok cool can you look at flights tonight\nKai: [00:12] yeah I'll do it."
        d = sweep(text, me="ren")
        self.assertEqual(d["me"], "Ren")
        self.assertEqual(d["tasks"][0]["owner"], "Kai")
        self.assertEqual(d["tasks"][0]["due_said"], "tonight")
        with self.assertRaises(janitor.JanitorError):
            sweep(text, me="Sam")


class TestErrors(unittest.TestCase):
    def test_empty_and_garbage(self):
        with self.assertRaises(janitor.JanitorError):
            sweep("")
        with self.assertRaises(janitor.JanitorError):
            sweep("123 456 !!! [00:01]")

    def test_cli_demo(self, tmp=Path("/tmp/voice-test-demo.json")):
        r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "janitor.py"), "--demo", "--out", str(tmp)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Friday -> Saturday", r.stdout)
        self.assertEqual(json.loads(tmp.read_text())["now"], NOW)

    def test_cli_audio_and_missing(self, tmp=Path("/tmp/voice-test-note.m4a")):
        tmp.write_bytes(b"\x00\x00\x00 ftypM4A ")
        r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "janitor.py"), str(tmp)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("can't listen to audio", r.stderr)
        r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "janitor.py"), "/nope.txt"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("no file", r.stderr)


GOOD = """### 🎙️ Voice Note Janitor: Mira's birthday dinner (demo)
Swept 7 "um/uh" and 6 "like" out of a 03:58 walk.

#### 🧹 The gist
Mira's birthday dinner is Saturday at Casa Lumen, 7:30, 30 bucks a head, and the group covers Mira. The one thing that can't wait: book the table tomorrow.

#### ✅ Decided
- Casa Lumen, for the long tables. "let's go with Casa Lumen they do the long tables" (00:34)
- Saturday at 7:30, 30 bucks a head, covering Mira. "final answer it's Saturday at Casa Lumen 7:30 30 bucks a head and we're covering Mira" (03:41)
- Budget: "let's say 30 a head" (01:05)
- Start time: "the dinner is at 7:30 so people have time to get there" (02:58)

#### 📋 To do
| Task | Who | When | Said |
|---|---|---|---|
| Book the table at Casa Lumen | you | tomorrow (Tue Jan 12) | "I need to book the table at Casa Lumen this week" (00:52, said again at 03:12) |
| Text Dev about the cake | you | — | "remind me to text Dev about the cake" (01:28) |
| Order the cake | unassigned | by Thursday (Thu Jan 14) | "the cake has to be ordered by Thursday" (01:28) |
| Buy number candles | you | — | "buy candles the number ones not the skinny ones" (02:15) |
| Ask Theo if he can drive people back | you | — | "ask Theo if he can drive people back after" (02:27) |
| Check Mira is still vegetarian | you | before the set menu | "I should double check before we pick the set menu" (02:40) |
| Plan the dinner properly | you | — | "I need to actually plan this so it's not a disaster again" (00:00) |

#### ❓ Still open
- Should you split Mira's share, or does everyone pay their own? You said you'd figure it out.
- Is Mira still vegetarian? You think she stopped.

#### 💡 Ideas worth keeping
- A little slideshow at the end with old photos.
- Dessert somewhere else after, like the gelato place on Fourth.

#### 🔁 What changed mid-note
- Day: Friday → Saturday ("no wait actually", 00:00)
- Headcount: eight people → ten people (00:21)
- Budget: 40 bucks a head → 30 a head (01:05)
- Start time: 7 → 7:30 (02:58)
"""


class TestChecker(unittest.TestCase):
    def setUp(self):
        self.d = sample("birthday-dinner-walk")

    def probs(self, text, **kw):
        return check_voice.check(text, self.d, **kw)

    def test_good_passes(self):
        self.assertEqual(self.probs(GOOD), [])

    def test_old_value_and_invented_number(self):
        bad = GOOD.replace("- Budget: \"let's say", "- Dinner is Friday. \"let's say")
        self.assertTrue(any("uses 'Friday'" in p for p in self.probs(bad)))
        bad2 = GOOD.replace("30 bucks a head, and the group", "35 bucks a head, and the group")
        self.assertTrue(any("'35'" in p for p in self.probs(bad2)))

    def test_missing_task_invented_task_and_twice(self):
        bad = GOOD.replace('| Text Dev about the cake | you | — | "remind me to text Dev about the cake" (01:28) |\n', "")
        self.assertTrue(any("missing a task" in p and "Dev" in p for p in self.probs(bad)))
        bad2 = GOOD.replace("| Text Dev", '| Pick up balloons | you | — | "Mira\'s birthday dinner" (00:00) |\n| Text Dev')
        self.assertTrue(any("isn't in notes.json" in p for p in self.probs(bad2)))
        bad3 = GOOD.replace("| Text Dev", '| Book it | you | tomorrow | "I need to book the table I keep saying that" (03:12) |\n| Text Dev')
        self.assertTrue(any("twice" in p for p in self.probs(bad3)))

    def test_fake_quote_owner_and_person(self):
        bad = GOOD.replace('"remind me to text Dev about the cake"', '"remind me to text Dev about the cake tonight"')
        self.assertTrue(any("isn't in the cleaned transcript" in p for p in self.probs(bad)))
        bad2 = GOOD.replace("| Order the cake | unassigned |", "| Order the cake | you |")
        self.assertTrue(any("write 'unassigned'" in p for p in self.probs(bad2)))
        bad3 = GOOD.replace("| Ask Theo if he can drive people back | you |", "| Ask Theo if he can drive people back | Priya |")
        self.assertTrue(any("'Priya'" in p for p in self.probs(bad3)))

    def test_sections_gist_and_sending(self):
        probs = self.probs(GOOD.split("#### 🔁")[0])
        self.assertTrue(any("missing section 🔁" in p for p in probs))
        bad = GOOD.replace("book the table tomorrow.", "book the table tomorrow. Also candles. And Dev.")
        self.assertTrue(any("gist is 4 sentences" in p for p in self.probs(bad)))
        self.assertTrue(any("never sends" in p for p in self.probs(GOOD + "\nI've sent Theo a text about the ride.\n")))
        draft = GOOD.replace("#### 🔁", "#### ✉️ Clean draft\nHey Theo, can you drive people back after Mira's dinner Saturday?\n\n#### 🔁")
        self.assertTrue(any("say it's a draft" in p for p in self.probs(draft)))
        ok = draft.replace("Hey Theo,", "**Draft, not sent.** Copy it and send it yourself.\nHey Theo,")
        self.assertEqual(self.probs(ok, draft=True), [])
        self.assertTrue(any("missing section ✉️" in p for p in self.probs(GOOD, draft=True)))


ROOM = """### 🎙️ Voice Note Janitor: roommate call
Two speakers, 1:21.

#### 🧹 The gist
Heater, internet bill and trash, sorted. Speaker 2 emails the landlord tonight and you pay your share of the bill tomorrow.

#### ✅ Decided
- Trash on Tuesdays, switching every week. "it's trash on Tuesdays and we switch every week" (0:52)
- A whiteboard for chores. "let's do the whiteboard" (1:21)

#### 📋 To do
| Task | Who | When | Said |
|---|---|---|---|
| Email the landlord about the heater | Speaker 2 | tonight (Mon Jan 11) | "can you email the landlord about the heater" (0:14) |
| Pay Speaker 2 back for the internet (33 each) | you | tomorrow (Tue Jan 12) | "you still need to pay me back for it by Friday" (0:31) |
| Take trash this week | you | this week | "I'll take trash this week" (0:48) |
| Bring the whiteboard | Speaker 2 | — | "can you bring it" (1:21) |
| Write the first week on the whiteboard | you | — | "I'll write the first week" (1:21) |

#### ❓ Still open
- Do you need a cleaning schedule for the bathroom too, or is that overkill?

#### 💡 Ideas worth keeping
- A whiteboard on the fridge for chores (Speaker 2 has an old one).

#### 🔁 What changed mid-note
- Internet bill: 60 → 66 with the late fee (Speaker 2, "wait no", 0:31)
- Each person's share: 30 each → 33 each (0:31)

Speaker 2 mentioned some money stress this month and asked to hold off on buying anything new.
"""


class TestCheckerSpeakers(unittest.TestCase):
    def setUp(self):
        self.d = sample("roommate-call", me="Speaker 1")

    def test_good_two_speaker_passes(self):
        self.assertEqual(check_voice.check(ROOM, self.d), [])

    def test_other_speakers_task_cant_become_yours(self):
        bad = ROOM.replace("| Email the landlord about the heater | Speaker 2 |", "| Email the landlord about the heater | you |")
        self.assertTrue(any("is Speaker 2's, not yours" in p for p in check_voice.check(bad, self.d)))

    def test_old_bill_amount_and_sensitive_quote(self):
        bad = ROOM.replace("(33 each)", "(30 each)")
        self.assertTrue(any("uses '30 each'" in p for p in check_voice.check(bad, self.d)))
        bad2 = ROOM + "\nShe said: my sister's behind on her rent again so I might be tight this month.\n"
        self.assertTrue(any("sensitive" in p for p in check_voice.check(bad2, self.d)))


class TestRecordedRuns(unittest.TestCase):
    def test_every_recorded_run_passes_checker(self):
        for r in sorted((ROOT / "tests" / "runs").glob("*.md")):
            notes = r.with_suffix(".voice") / "notes.json"
            d = json.loads(notes.read_text())
            probs = check_voice.check(r.read_text(), d, draft="draft" in r.stem)
            self.assertEqual(probs, [], f"{r.name}: {probs}")


class TestLowercaseNames(unittest.TestCase):
    def test_lowercase_names_in_owner_positions(self):
        # recorded-run bug: "tell priya ..." / "ask marcus ..." weren't recognized as people
        d = sweep("okay so tell priya to send the deck by friday and ask marcus about the budget. priya will book the room tomorrow. "
                  "marcus can grab the snacks. have jordan print the flyers")
        owners = {t["task"]: t["owner"] for t in d["tasks"]}
        self.assertEqual(owners.get("book the room tomorrow"), "Priya")
        self.assertEqual(owners.get("grab the snacks"), "Marcus")
        self.assertEqual(owners.get("print the flyers"), "Jordan")
        self.assertTrue(any(t["task"].startswith("tell Priya to send the deck") and t["owner"] == "you" for t in d["tasks"]))
        self.assertEqual({p["name"] for p in d["people"]}, {"Priya", "Marcus", "Jordan"})
        self.assertIn("Tell Priya to send the deck", d["clean"])

    def test_ordinary_words_never_become_names(self):
        d = sweep("we need to text everyone and ask around and tell the landlord. the store will close at 9 and dinner will be at 7. "
                  "I have to finish the essay and have fun. ask reception about parking. remind me to email support")
        self.assertEqual(d["people"], [])
        self.assertFalse(any(t["owner"] not in ("you", "we", "unassigned") for t in d["tasks"]), d["tasks"])
        for w in ("Everyone", "Around", "Store", "Dinner", "Fun", "Reception", "Support"):
            self.assertNotIn(w, d["clean"].replace("Everyone", "everyone") if w != "Everyone" else d["clean"])
        self.assertIn("text everyone", d["clean"])
        # "ask coach" is a role, and "the coach" elsewhere proves it: no name
        d2 = sweep("ask coach about the schedule because the coach changed it again okay")
        self.assertEqual(d2["people"], [])

    def test_known_names_from_capitals_and_me(self):
        d = sweep("Dev said the bakery is good. so dev will order the cake and I'll text him tonight")
        self.assertTrue(any(t["owner"] == "Dev" and "order the cake" in t["task"] for t in d["tasks"]), d["tasks"])
        d2 = janitor.sweep("so abhi will email the professor tomorrow and I need to call mom", NOW, me="Abhi")
        t = next(t for t in d2["tasks"] if "professor" in t["task"])
        self.assertEqual((t["owner"], t["mine"]), ("Abhi", True))
        self.assertFalse(any("Mom" in t["task"] for t in d2["tasks"]))

    def test_name_that_is_a_common_word_stays_lowercase(self):
        d = sweep("ask Will about the slides. I will send the deck tomorrow and we can print it")
        self.assertIn("I will send the deck", d["clean"])
        self.assertNotIn("We Can", d["clean"])


class TestExports(unittest.TestCase):
    def demo(self, tmp):
        out = tmp / "notes.json"
        r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "janitor.py"), "--demo", "--out", str(out)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r, json.loads(out.read_text())

    def test_demo_writes_ics_and_csv(self):
        import csv, io, tempfile
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            r, d = self.demo(tmp)
            self.assertTrue(r.stdout.strip().splitlines()[-1].startswith("Export: "))
            raw = (tmp / "todos.ics").read_bytes()
            self.assertTrue(raw.startswith(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n") and raw.endswith(b"END:VCALENDAR\r\n"))
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
            self.assertTrue(all(len(l) <= 75 for l in raw.split(b"\r\n")))
            ics = raw.decode().replace("\r\n ", "")
            live = [t for t in d["tasks"] if not t["duplicate_of"]]
            dated = [t for t in live if t.get("due")]
            self.assertEqual(ics.count("BEGIN:VEVENT"), len(dated))
            self.assertEqual(len(dated), 2)
            self.assertIn("DTSTART;VALUE=DATE:20270112", ics)  # book the table: tomorrow
            self.assertIn("DTSTART;VALUE=DATE:20270114", ics)  # the cake: by Thursday
            self.assertIn("DTSTAMP:20270111T000000Z", ics)
            self.assertEqual(len(set(re.findall(r"UID:(\S+)", ics))), len(dated))
            rows = list(csv.DictReader(io.StringIO((tmp / "todos.csv").read_text(encoding="utf-8"))))
            self.assertEqual(len(rows), len(live))
            for row, t in zip(rows, live):
                self.assertEqual((row["task"], row["owner"], row["due"], row["source quote"]), (t["task"], t["owner"], t.get("due") or "", t["quote"]))

    def test_timed_todo_and_undated_left_out(self):
        import tempfile
        d = sweep("I need to call the venue tomorrow at 3pm and I need to buy tape and remind me to text Sam on Friday at 7")
        with tempfile.TemporaryDirectory() as td:
            ics, _ = janitor.write_exports(d, td)
            text = ics.read_bytes().decode().replace("\r\n ", "")
        self.assertIn("DTSTART:20270112T150000", text)
        self.assertIn("DTEND:20270112T160000", text)
        self.assertIn("DTSTART:20270115T190000", text)  # "at 7" with no am/pm: evening
        self.assertEqual(text.count("BEGIN:VEVENT"), 2)  # "buy tape" has no date
        self.assertNotIn("tape", text)

    def test_clock_time(self):
        self.assertEqual(janitor.clock_time("at 7:30"), (19, 30))
        self.assertEqual(janitor.clock_time("9am"), (9, 0))
        self.assertEqual(janitor.clock_time("12 pm"), (12, 0))
        self.assertEqual(janitor.clock_time("noon"), (12, 0))
        self.assertEqual(janitor.clock_time("at ten thirty"), (10, 30))
        self.assertIsNone(janitor.clock_time("midnight"))

    def test_checker_allows_saved_line(self):
        d = sample("birthday-dinner-walk")
        text = GOOD + "\n📎 Saved: .voice/todos.ics (3 dated to-dos as calendar events) and .voice/todos.csv (every to-do).\n"
        self.assertEqual(check_voice.check(text, d), [])


if __name__ == "__main__":
    unittest.main()
