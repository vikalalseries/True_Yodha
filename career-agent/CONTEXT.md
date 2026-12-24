# Career agent: the words we use

Terms Myro already owns (Room, Coverage, Story, Target, Verdict, Human Check) mean what
`../CONTEXT.md` says they mean. These are the ones this repo adds.

| Term | Meaning |
|---|---|
| **Person** | Someone signed in to Myro. The agent only ever sees one, through their own login. |
| **Myro** (`myro.py`) | Myro's live API as the agent sees it: trimmed, contact details removed, each thing read once. |
| **Lookup** (`desk.py`) | A read the agent may make while answering. It cannot change anything. |
| **Card** (`desk.py`) | One suggested core-loop option (`apply_job`, `open`, `save_job`, `run_search`, `practise`, or confirmed write). Nothing happens until the person taps it; replies carry 2–3 concrete options with the primary next move first. |
| **Evidence** (`desk.py`) | Everything looked up for one answer. A number that is not in it does not reach the person. |
| **Question** | One interview rehearsal question (Step 3), taken from what a real job in the person's rooms asks for. Distinct from Step 2 **Skill Quizzes** (10-question level drills in the Preparation Room). |
| **Review** | How one answer did: four marks, one fix, and a stronger version in their own words. |
| **Today** | The one question worth answering now. Free, no model call. |
| **Journal** (`journal.py`) | When a person practised what, and how it went. Marks and the fix; never the answer's words. |
| **Return** | Practising on a second, different day. The number this repo exists to move. |
