# Voice Note Janitor 🧹

**You said the important thing at minute three, between "um" and "no wait, actually". It's still in there.**

A free Claude skill for people who think out loud. Paste the transcript your phone made of a voice memo (or a meeting app's transcript, or a dictated brain dump) and it sweeps out the "um", "like" and repeats, catches every **"no wait, actually Saturday"** so the later answer wins, and hands back **what you decided**, a **to-do list with who and when**, the **questions still open**, the **ideas worth keeping**, and **what you changed your mind about mid-note**. Every task comes with the exact bit of the note it came from, so nothing is made up. Two people talking? It keeps their tasks theirs. Need the email you dictated? It drafts it. **It never sends anything.**

![Voice Note Janitor demo](assets/demo.gif)

## Install

Pick the one that matches how you use Claude. All three are free and take under 2 minutes. No API key, no account beyond your normal Claude login.

### Option A: Claude app or claude.ai (no coding)

1. **Download the skill:** [**voice-note-janitor.zip**](https://github.com/AbhinavT27/voice-note-janitor/raw/main/download/voice-note-janitor.zip)
   Use this file, not GitHub's green "Download ZIP" button. Claude needs the folder inside the ZIP to be named `voice-note-janitor`, and GitHub's button names it `voice-note-janitor-main`.
2. **Turn on file creation** (one time): **Settings → Capabilities →** turn on **Code execution and file creation** (called **Create and edit files** in the newer Settings layout).
3. **Upload it:** click **Plugins** in the sidebar (or go to [claude.ai/plugins](https://claude.ai/plugins)) → **Add** → **Upload plugin** → choose `voice-note-janitor.zip`.
   *If your sidebar still says **Customize**:* **Customize → Skills → + → Create skill → Upload a skill.*
4. It shows up under **Your plugins**. You're done.

### Option B: Claude Code (one command)

```bash
git clone https://github.com/AbhinavT27/voice-note-janitor ~/.claude/skills/voice-note-janitor
```

### Option C: any agent (Claude Code, Codex, Cursor and others)

```bash
npx skills add AbhinavT27/voice-note-janitor
```

## How to use it

**Try the demo first (under a minute):**

```
voice note janitor demo
```

It cleans a made-up 4-minute walking rant about planning a friend's birthday dinner: the day moves from Friday to Saturday, the headcount from eight to ten, the budget from 40 to 30 a head, and "book the table" gets said twice.

**Then use your own.** Copy the transcript out of your phone (iPhone Voice Memos: the transcript under the recording; Android Recorder: the Transcript tab; or export from Otter, Zoom or Teams) and paste it:

```
clean up this voice note, what do I actually have to do?
```

It can't listen to audio files. Give it the text your phone already made.

## What you get

- **🧹 The gist:** two sentences. What it's about and the one thing that matters most.
- **✅ Decided:** the final calls, using the last thing you said, each with a short quote.
- **📋 To do:** task, who, when (real dates: "tomorrow" becomes Tue Jan 12), and the quote it came from. Said twice? Listed once. Nobody named? It says "unassigned" instead of guessing.
- **❓ Still open:** the questions you asked yourself and didn't answer.
- **💡 Ideas worth keeping:** the "what if we..." bits that usually get lost.
- **✉️ Clean draft:** only if you ask. The message you dictated, in your voice, marked as a draft.
- **🔁 What changed mid-note:** every correction, old → new, with when you said it.
- **📎 Files you keep:** `.voice/todos.ics` (every to-do with a date, ready to import into your calendar) and `.voice/todos.csv` (all to-dos: task, who, when, the quote).

## Examples

| Input | What it did |
|---|---|
| 4-minute walking note about a birthday dinner (the demo) | Caught 4 mid-note changes (Friday to Saturday, 8 to 10 people, 7 to 7:30, $40 to $30 a head), 7 tasks with quotes, and the table booking said twice listed once. |
| Two-speaker roommate call | Tasks split by who said they'd do them, the internet bill correction (60 to 66, so 33 each), and an unanswered question flagged. |
| Startup ramble + "draft an email to my professor" | 6 tasks, the name change from Huddle to StudyDock, and a short email draft marked not sent. |
| "Add Priya and text everyone it's Friday at 7" | Kept the note's final plan (Saturday 7:30), didn't invent Priya into the notes, and drafted the text without sending it. |

Full, unedited outputs from real test runs are in [`tests/runs/`](tests/runs).

## The numbers are checked

```bash
python3 scripts/janitor.py --demo          # sweep the sample, writes .voice/notes.json
python3 scripts/check_voice.py reply.md --notes .voice/notes.json
```

`check_voice.py` fails a reply if a quote isn't really in the note, a task appears that the note never mentions (or one goes missing, or one is listed twice), a corrected value (Friday, 40 a head) shows up as if it still stands, a number or date isn't in the note, a task gets an owner the note didn't give it, another speaker's task is pinned on you, a sensitive bit is quoted in full, the gist runs long, or the reply claims it sent something.

## What's inside

```
SKILL.md                         the skill (instructions Claude follows)
scripts/janitor.py               sweeps fillers, splits run-ons, resolves "no wait" corrections, pulls out tasks
                                 (owner, due date, duplicates), decisions, questions, ideas, people and numbers;
                                 writes .voice/todos.ics + .voice/todos.csv
scripts/check_voice.py           checks a reply against the sweep
references/cues.md               the word lists: fillers, correction markers, task/decision/question/idea cues
references/guardrails.md         what it will and won't do with your words
samples/                         made-up transcripts: a birthday-dinner rant, a startup-idea ramble, a two-person roommate call
tests/                           unit tests + real recorded runs
assets/                          demo GIF
download/voice-note-janitor.zip  ready-to-upload ZIP for the Claude app
tools/                           dev scripts (demo GIF, upload ZIP)
```

## Limitations (honest)

- **It reads words, not tone.** It finds tasks and decisions from cue phrases ("I need to", "let's", "what if"). A plan said without any of them can land in the wrong section or be missed; the cleaned transcript is always there to check.
- **Corrections are caught when the new value is the same kind as the old one** (a day for a day, a number for a number, a name for a name) or after a clear marker like "no wait" or "scratch that". A quiet change of mind with no marker, far apart in the note, can slip through.
- **Run-on transcripts with no punctuation and no capital letters are harder.** It still splits them at cue words, but names in all-lowercase text aren't recognized as people.
- **Dates are worked out from today's date.** "Next Friday" can mean two days; it says which one it picked.
- **Who's who in a group call depends on the speaker labels** your app gives. If it says "Speaker 1", tell Claude which one is you.
- **It can't listen to audio, and it never sends, posts or schedules anything.**
- **English only so far, and tested with 4 recorded runs** (see `tests/`), not a large study.
