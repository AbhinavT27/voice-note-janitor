# What the janitor listens for

The script (`scripts/janitor.py`) uses these word lists. They're here so a human (or Claude) can see why a clause landed where it did.

## Swept out (fillers)
- Always: um, uh, uhm, er, erm, hmm, mm, ah, mhm.
- "you know", unless it means something: "do you know", "if you know", "you know what/how/him/the place".
- "basically", "literally", "so yeah", "or whatever".
- **"like", only when it's filler.** Kept when it's a verb ("I like the blue one", "would like", "don't like") or a comparison ("looks like", "feels like", "sounds like", "something like", "it's like a mess"). "like 40 bucks" becomes "about 40 bucks", because there the speaker meant "roughly".
- Stutters: the same word or 2-3 word phrase said twice in a row ("the the", "we should we should"). Not numbers, and not "no no" (that's a correction).

## Self-corrections (the later value wins)
- Strong markers, always a correction: no wait, wait no, no no, scratch that, or rather, no actually, actually no, wait actually, sorry I mean, I meant, correction, let me rephrase, make that.
- Weak markers, a correction only when the words right after carry the same kind of value as just before: actually, I mean, wait, sorry, no.
- Change phrases: make it, let's say, change it to, move it to, push it to, switch it to, bump it to.
- Value kinds it pairs: days and dates, times, money, counts ("ten people"), plain numbers, names ("invite Sam no wait invite Priya"), labels ("the name is Huddle actually no make it StudyDock").
- Across clauses: a clause that starts with a marker ("wait no it was 66") corrects the last matching value in the 3 clauses before it, even from another speaker. Those clauses stay in the cleaned text as said; the change goes in `corrections`.
- Restated per-person money ("40 bucks a head" ... later "30 a head") counts as a change too.

## Buckets
- **Idea:** what if, maybe we could/should, it'd be cool if, how about, imagine if, random thought, idea for.
- **Question:** ends in "?", or starts with what/where/when/who/why/how/which/should/do we/is/are/can I..., or says "I don't know if", "not sure if", "need to decide/figure out", "let's see".
- **Request (task for the other speaker):** can you, could you, will you, you need to, you should.
- **Decision:** let's (go with/do/say...), we decided, we're going with, final answer, it's settled, the plan is, "okay so it's...", "the dinner is at 7:30".
- **Task:** I/we need to, have to, gotta, should, I'll, I'm gonna, remind me to, don't forget, make sure, note to self, someone needs to, "the cake has to be ordered" (unassigned), "we need 80 copies", and lines that start with a doing word (ask, text, call, email, book, buy, order, invite...).
- **Said twice:** two tasks with mostly the same words and the same owner. The later due date wins.
- **Thin follow-ups:** "I'll do it tonight" confirms the task just before it (and its date); "I gotta figure that out" attaches to the question before it.

## Sensitive (summarize, don't expand)
- Health: doctor, dentist, therapy, meds, hospital, sick, diagnosis, pregnancy...
- Money trouble: debt, behind on rent, broke, laid off, can't afford, tight this month...
- Private life: divorce, breakup, custody, arrest, lawyer...
