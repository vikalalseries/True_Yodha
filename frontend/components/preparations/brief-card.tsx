"use client"

/**
 * BriefCard — the day-of brief, the room's ONE paid artifact (grill Q5:
 * charge-on-success, replay free; everything that builds the habit
 * stays free). Grounded on the JD + the user's own stories — never invented
 * company facts (ADR-0016). A brief the POST stopped waiting for is waited on,
 * never re-run (`lib/run-wait.ts`).
 */

import * as React from "react"
import { useMutation, useQuery } from "@tanstack/react-query"
import { jobs as jobsApi, type PrepBrief } from "@/lib/api"
import { serverMessage } from "@/lib/api-error"
import { Button } from "@/components/ui/button"
import { useRunWait } from "@/lib/hooks/use-run-wait"
import { purchaseWaitVerdict, runOutcomeUnseen } from "@/lib/run-wait"
import { useXPStore } from "@/store/xpStore"


function BriefView({ brief }: { brief: PrepBrief }) {
  return (
    <div className="prp-brief-body">
      <p>{brief.snapshot}</p>

      {brief.leads.length > 0 && (
        <>
          <h4>Lead with</h4>
          <ul>
            {brief.leads.map((lead) => (
              <li key={lead.story}>
                <b>{lead.story}</b>
                {lead.why ? <> — {lead.why}</> : null}
              </li>
            ))}
          </ul>
        </>
      )}

      <h4>Likely questions</h4>
      <ul>
        {brief.likely_questions.map((q) => <li key={q}>{q}</li>)}
      </ul>

      {brief.plan.length > 0 && (
        <>
          <h4>Your plan</h4>
          <ul>
            {brief.plan.map((p) => <li key={p}>{p}</li>)}
          </ul>
        </>
      )}

      {brief.watch_out ? <div className="prp-brief-watch">{brief.watch_out}</div> : null}
    </div>
  )
}

export function BriefCard({ token, jobId }: { token: string; jobId: string }) {
  const applyXpChange = useXPStore((s) => s.applyXpChange)
  // Purchased-state (no charge) → "view" vs "get". The brief is a press on the
  // job's pass (DECISIONS ENG8); the server says when coins are short.
  const state = useQuery({
    queryKey: ["prep-brief", jobId],
    queryFn: () => jobsApi.getPrepBrief(token, jobId),
    enabled: !!token && !!jobId,
    staleTime: 5 * 60 * 1000,
  })

  const [failed, setFailed] = React.useState<string | null>(null)
  const waitFailed = React.useCallback(() => setFailed("Couldn’t build the brief right now. Try again."), [])
  const wait = useRunWait({
    token, jobId, entry: "prep-brief", action: "prep_brief",
    read: () => jobsApi.getPrepBrief(token, jobId),
    verdict: purchaseWaitVerdict,
    onFailed: waitFailed,
  })
  const startWait = wait.start
  // A run already working when the room opens (a reload, a second tab).
  const buildingNow = Boolean(state.data?.building)
  React.useEffect(() => {
    if (buildingNow && !wait.waiting) startWait()
  }, [buildingNow, wait.waiting, startWait])

  const buy = useMutation({
    mutationFn: () => jobsApi.createPrepBrief(token, jobId),
    onMutate: () => setFailed(null),
    onSuccess: (res) => {
      if (typeof res.new_coin_balance === "number") {
        applyXpChange({ newBalance: res.new_coin_balance, action: "prep_brief" })
      }
      void state.refetch()
    },
    onError: (e: Error) => {
      // A timeout is not a failure: the server may still be writing, and a
      // Retry then would pay for a second run. Read the brief instead.
      if (runOutcomeUnseen(e)) startWait()
      else setFailed(serverMessage(e, "Couldn’t build the brief right now. Try again."))
    },
  })
  const writing = buy.isPending || wait.waiting

  const brief = state.data?.brief ?? buy.data?.brief ?? null

  if (brief) return <BriefView brief={brief} />

  return (
    <div className="prp-sec-stack">
      <p className="prp-sec-note">
        Your stories, their likely questions, a day-of plan — one page.
      </p>
      {/* The brief is written FROM the rehearsal. Buying it first spends coins
          on a thinner page; say so once, here, rather than after the charge. */}
      <p className="prp-sec-note">
        Best after step 3 — it is written from the answers you rehearse.
      </p>
      <Button
        size="sm"
        loading={writing || state.isLoading}
        onClick={() => buy.mutate()}
      >
        {writing ? "Writing your brief" : "Get the day-of brief"}
      </Button>
      {failed ? <p className="prp-err">{failed}</p> : null}
    </div>
  )
}
