"use client"

import { useMemo, type ReactNode } from "react"
import { usePathname } from "next/navigation"
import { useQuery, useQueryClient } from "@tanstack/react-query"

import { LevelAsk } from "@/components/career-path/level-ask"
import { skeletonForPath } from "@/components/loading/page-skeletons"
import { TargetConfirm } from "@/components/onboarding/target-confirm"
import { users, type UserProfile } from "@/lib/api"
import { careerTargetGateDecision } from "@/lib/career-skill-path"
import { dataKeys, invalidateTargetRoleData } from "@/lib/domain-data"
import { useAuth } from "@/lib/hooks/use-auth"
import { useCareerSkillPath } from "@/lib/hooks/use-career-skill-path"
import { readIdentitySnapshot } from "@/lib/identity-cache"

/**
 * Gates score, skill path, and personalized matches behind a canonical
 * CareerTargetSnapshot. CV, settings, and saved work stay readable outside this
 * wrapper. Users without a CV (no target_flow) keep browsing.
 *
 * Reads the shared `dataKeys.profile()` cache (`GET /users/me`, already fetched
 * by the app shell) first: when `has_cv === false` or `direction.missing === null`,
 * the gate passes without firing the 11-read `GET /career-skill-path` waterfall.
 *
 * A direction is a role and a level: a role with no level is asked the level
 * alone (`LevelAsk`), never sent back through the whole journey.
 */
export function RequiresCareerTarget({ children }: { children: ReactNode }) {
  const { token, ready } = useAuth()
  const pathname = usePathname()
  const queryClient = useQueryClient()

  const profileSnapshot = useMemo(
    () => readIdentitySnapshot<UserProfile>("profile", token),
    [token],
  )
  const profile = useQuery({
    queryKey: dataKeys.profile(),
    queryFn: () => users.me(token!),
    enabled: !!ready && !!token,
    staleTime: 5 * 60 * 1000,
    initialData: profileSnapshot?.data,
    initialDataUpdatedAt: profileSnapshot?.ts,
  })

  // Only fetch /career-skill-path when a CV-holder's direction is incomplete
  // (or profile failed without data). Returning users with a set direction skip it.
  const needsPath =
    !!ready &&
    !!token &&
    (profile.data
      ? profile.data.has_cv !== false && profile.data.direction?.missing !== null
      : !profile.isLoading)

  const path = useCareerSkillPath({ enabled: needsPath })
  const decision = careerTargetGateDecision({
    ready,
    token,
    profile: profile.data,
    profileLoading: profile.isLoading,
    path: path.data,
    pathLoading: needsPath && path.isLoading,
  })

  // Same picker as loading.tsx / the app shell. Hardcoding PracticeSkeleton here
  // painted the score-map ring on /market while the gate resolved.
  if (decision.state === "loading" || !token) return <>{skeletonForPath(pathname)}</>
  if (decision.state === "ask") {
    if (decision.ask === "level") {
      return (
        <div className="tm-page-enter" style={{ padding: "var(--tm-page-py) var(--tm-page-px)" }}>
          <LevelAsk token={token} result={decision.result} />
        </div>
      )
    }
    return (
      <div className="tm-page-enter" style={{ padding: "var(--tm-page-py) var(--tm-page-px)" }}>
        <TargetConfirm
          token={token}
          result={decision.result}
          onConfirmed={() => {
            invalidateTargetRoleData(queryClient)
          }}
        />
      </div>
    )
  }
  return <>{children}</>
}
