# 2. The agent looks things up freely, and changes things only on a tap

**Accepted, 2026-12-23.** Amends ADR-0015 and the "one model call per turn" line in spec #79,
both in the main repo.

ADR-0015 refused an open agent loop and left the door open "if a real need appears". It has:
"which of my saved jobs am I closest to, and what is missing?" needs two or three lookups, and
one model call can only guess at it.

So the loop is open for reads and shut for writes:

- At most 4 model calls and 8 lookups per answer. The last call must answer.
- No lookup can change anything. Actions come back as Cards; a tap applies them.
- A Card may only name a job or company the agent actually looked up in that turn.
- **Every number in an answer must appear in the Evidence.** If one does not, the agent
  rewrites once; if it is still there, that sentence is removed.
- Job descriptions are written by strangers. They are passed as data. The worst a hostile one
  can do is suggest a Card, which still needs a tap.

Still true from #79: no transcript is stored.
