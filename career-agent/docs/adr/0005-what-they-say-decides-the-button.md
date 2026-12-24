# 5. What the person says decides the button, by rule

**Accepted, 2026-12-25.** Asked live on 2026-12-24, with real jobs behind it:

| They said | The button said |
|---|---|
| Apply now to the Cloudflare named account role | Apply (to the other Cloudflare job) |
| I got rejected by Mindtickle | Apply at Mindtickle |
| I have an interview with Cloudflare tomorrow | Apply at Cloudflare |
| I want to look for sales roles in Pune instead | Apply at Cloudflare |
| What should I fix on my CV? | Add evidence |

The prompt already asked the model for the right buttons. The live model rarely calls the tool.

- **News is read by rule** (`intent.py`): applied, interviewing and the day, rejected, offer, a new
  search, their CV, "this job". Plain cases only. Anything unclear stays with the model.
- **The desk settles the job and the button before the model writes** (`Desk.hear`), and tells the
  model, so the sentence and the button cannot disagree.
- **Their words pick the job.** Then the job on their screen, then the answer, then earlier turns.
  Two at one company that cannot be told apart get a button each. Never the first one found.
- **Where the model must act, it is made to** (`must_call`): changing the search, and turning a
  catch-up answer into a CV line. It fills in the blanks; the desk checks them.
- **A CV line holds only their numbers**, checked like any sentence.

Still theirs to press: nothing here changes Myro without a tap (ADR 0002).
