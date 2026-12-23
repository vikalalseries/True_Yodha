# 1. The agent is a client of Myro, signed in as the person

**Accepted, 2026-12-23.** Shivam asked for a separate repo that can reach all of Myro's data for every user.

The agent calls `api.himyro.com` with the person's own login, the way the website and the
extension do. It holds no database key.

- **Every person, never each other's.** Myro's API already decides what a login may see. With
  a database key, one bad prompt or one bug could read 1,166 people's CVs. This way it cannot.
- **One owner per rule.** Matching, prices, coverage and writes stay where they are. If the
  agent needs logic Myro lacks, it is built in Myro.
- **Two repos can move at once.** The only thing they share is the API.

Contact details are dropped in `myro.py`, before anything reaches a model.

**Cost:** each lookup is a web request (0.7 to 5.7 s measured from a laptop, 2026-12-23), so
lookups run side by side and are read once per turn.
