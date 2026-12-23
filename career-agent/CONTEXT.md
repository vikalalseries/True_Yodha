# Career agent: the words we use

Terms Myro already owns (Room, Coverage, Story, Target, Verdict, Human Check) mean what
`../CONTEXT.md` says they mean. These are the ones this repo adds.

| Term | Meaning |
|---|---|
| **Person** | Someone signed in to Myro. The agent only ever sees one, through their own login. |
| **Myro** (`myro.py`) | Myro's live API as the agent sees it: trimmed, contact details removed, each thing read once. |
| **Lookup** (`belt.py`) | A read the agent may make while answering. It cannot change anything. |
| **Card** | One suggested action. Nothing happens until the person taps it. |
| **Evidence** | Everything looked up for one answer. A number that is not in it does not reach the person. |
| **Question** | One interview question, taken from what a real job in the person's rooms asks for. |
| **Review** | How one answer did: four marks, one fix, and a stronger version in their own words. |
| **Today** | The one question worth answering now. Free, no model call. |
| **Journal** (`journal.py`) | When a person practised what, and how it went. Marks and the fix; never the answer's words. |
| **Return** | Practising on a second, different day. The number this repo exists to move. |
