"use client"

import { useEffect, useRef, useState } from "react"
import { useRouter } from "next/navigation"
import { MyroLogo } from "@/components/myro-logo"
import { Button } from "@/components/ui/button"
import { ExperienceStep } from "@/components/onboarding/experience-step"
import {
  beginCVUpload,
  CVUploadFailure,
  onboarding,
  recordCVUploadPickRejected,
} from "@/lib/api"
import { useAuth } from "@/lib/hooks/use-auth"
import { useOnboardingState } from "@/lib/hooks/use-onboarding-state"

export default function OnboardingPage() {
  const router = useRouter()
  const { token, ready } = useAuth()
  const { state, profile, refresh } = useOnboardingState(token)
  const resolved = useRef(false)
  const [busy, setBusy] = useState(false)
  const [transferPct, setTransferPct] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [failure, setFailure] = useState<{ code: string | null; retryable: boolean }>({ code: null, retryable: false })

  // Resolve the entry destination ONCE from the first fetch (Slice 1 fix — do
  // NOT make this reactive to background refetches, that raced returning users
  // off their step). Score-first onboarding (Slice 4): the target is now
  // confirmed on the result screen, so any in-flight stage (target/result/
  // generator) resumes there — there is no blocking target step on this page.
  useEffect(() => {
    // A failed read is not "no CV yet". Leaving it unlocked means Try again can
    // still send a finished journey on, instead of locking them on the upload.
    if (resolved.current || !state.isFetchedAfterMount || state.isError) return
    resolved.current = true
    const data = state.data
    // One derived answer to "where should this user be". This used to read two
    // stored columns that thirteen call sites kept in sync by hand.
    //
    // A finished user is sent where they were going. That used to be an
    // interstitial whose only real action was a "Go to dashboard" button — a
    // redirect wearing a screen. Re-running the analysis lives with the CV, not
    // on a door they were only passing through.
    if (data?.position === "completed") { router.replace("/market"); return }
    // Finished on a job, no direction: this door is how every "Pick a role" link
    // reaches the picker. Plain /onboarding/result is their tailor receipt.
    if (data?.position === "direction") { router.replace("/onboarding/result?step=2"); return }
    if (data?.position === "result") router.replace("/onboarding/result")
  }, [router, state.data, state.isError, state.isFetchedAfterMount])

  // A job picked on this screen rides to the result page, which turns it into
  // that job's tailored CV once the CV is read (JobChoice `carriedJobId`).
  const resultPath = (jobId: string | null) =>
    jobId ? `/onboarding/result?job=${encodeURIComponent(jobId)}` : "/onboarding/result"

  async function handleUpload(file: File, pickedJobId: string | null) {
    if (!token) return
    setBusy(true)
    setError(null)
    setFailure({ code: null, retryable: false })
    setTransferPct(0)
    try {
      const { initial } = await beginCVUpload(token, file, "pdf_upload", setTransferPct)
      const uploadJobId = initial.status === "processing" ? initial.job_id : null
      await onboarding.saveExperience(token, {
        entry_mode: "uploaded_cv",
        upload_job_id: uploadJobId,
        file_metadata: { name: file.name, mime: file.type, size_bytes: file.size },
      })
      refresh()
      router.push(resultPath(pickedJobId))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The CV could not be accepted.")
      if (reason instanceof CVUploadFailure) setFailure({ code: reason.code, retryable: reason.retryable })
      setBusy(false)
      setTransferPct(null)
    }
  }

  // A typed description takes the SAME path an uploaded CV takes — one
  // text→baseline module, one scoring model. It used to run a parallel pipeline
  // that ended on an estimate range and a "profile preview" screen; that shadowed
  // the Upload Guarantee without inheriting it, and put a second definition of
  // "how good is this person" beside the canonical Myro Score.
  async function handleDescription(description: string, jobId: string | null) {
    if (!token) return
    setBusy(true)
    setError(null)
    try {
      await onboarding.approveBaseline(token, description, crypto.randomUUID())
      refresh()
      router.push(resultPath(jobId))
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The description could not be saved.")
      setBusy(false)
    }
  }

  // A finished user is redirected above and never renders this page, so there is
  // no "already done" branch to hold here.
  if (!ready || state.isLoading || profile.isLoading || state.data?.position === "completed" || state.data?.position === "direction") return null

  return (
    <main className="min-h-dvh bg-[var(--tm-bg)] text-[var(--tm-text)]">
      <header className="border-b border-[var(--tm-border-soft)]">
        <div className="mx-auto flex h-16 max-w-5xl items-center px-5 sm:px-8">
          <MyroLogo size={25} /><span className="ml-2 text-base font-semibold">Myro</span>
        </div>
      </header>
      <div className="mx-auto flex min-h-[calc(100dvh-80px)] max-w-5xl flex-col px-5 py-6 sm:px-8 sm:py-8">
        {/* No progress rail here: this screen is both of its steps at once, a
            CV and a job. The rail starts on /onboarding/result. */}
        <div className="flex flex-1 justify-center py-2 sm:py-6">
          {state.isError ? (
            <section className="w-full max-w-lg text-center" aria-labelledby="onboarding-load-error">
              <h1 id="onboarding-load-error" className="text-balance text-2xl font-semibold text-[var(--tm-text)]">Couldn&apos;t load your next step</h1>
              <p className="mt-3 text-pretty text-sm leading-6 text-[var(--tm-text-muted)]">Your progress is saved. Reconnect to continue from the same place.</p>
              <Button size="lg" className="mt-6" onClick={() => void state.refetch()}>Try again</Button>
            </section>
          ) : (
          <ExperienceStep
            token={token}
            busy={busy}
            error={error}
            errorCode={failure.code}
            retryable={failure.retryable}
            progressPct={transferPct}
            onUpload={(file, jobId) => void handleUpload(file, jobId)}
            onReject={({ file, code, message }) => {
              if (token) recordCVUploadPickRejected(token, file, code, message)
            }}
            onDescribe={(description, jobId) => void handleDescription(description, jobId)}
            // The generator opens from the URL, not from a stored stage. "Which
            // screen am I on" is the client's own intent here — persisting it as
            // server state is what grew a second answer to where the user is.
            onGuideMe={() => router.push("/onboarding/result?guide=1")}
          />
          )}
        </div>
      </div>
    </main>
  )
}
