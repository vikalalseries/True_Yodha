/**
 * Deep Market Read-Order and Lane-Yield module (ADR-0028).
 *
 * Owns the product-locked /market read cascade and Match Run lane yielding in
 * one place:
 *
 *   J0 (profile + feed) → hero → demand → analytics → chipCounts
 *
 * Every stage opens only from the preceding stage's settled state for the
 * active session token (never from timers or idle callbacks) and yields
 * secondary J1/J2 work while a paid Match Run holds the LLM + DB budget.
 */

export type MarketStage = "feed" | "hero" | "demand" | "analytics"

export interface ReadOrderState {
  settledToken: Partial<Record<MarketStage, string>>
}

export interface ReadOrderInputs {
  token: string | null
  profileSettled: boolean
  laneYielding: boolean
}

export interface MarketReadGates {
  j0Settled: boolean
  heroEnabled: boolean
  demandEnabled: boolean
  analyticsEnabled: boolean
  chipCountsEnabled: boolean
  feedStateEnabled: boolean
  hostedEnabled: boolean
  laneYielding: boolean
}

export function createReadOrderState(): ReadOrderState {
  return { settledToken: {} }
}

export function markStageSettled(
  state: ReadOrderState,
  stage: MarketStage,
  token: string | null,
): ReadOrderState {
  if (!token) return state
  if (state.settledToken[stage] === token) return state
  return {
    settledToken: {
      ...state.settledToken,
      [stage]: token,
    },
  }
}

export function deriveMarketGates(
  state: ReadOrderState,
  inputs: ReadOrderInputs,
): MarketReadGates {
  const { token, profileSettled, laneYielding } = inputs
  if (!token) {
    return {
      j0Settled: false,
      heroEnabled: false,
      demandEnabled: false,
      analyticsEnabled: false,
      chipCountsEnabled: false,
      feedStateEnabled: false,
      hostedEnabled: false,
      laneYielding,
    }
  }

  const isSettled = (stage: MarketStage) => state.settledToken[stage] === token
  const j0Settled = profileSettled && isSettled("feed")
  const heroEnabled = j0Settled
  const heroSettled = heroEnabled && isSettled("hero")
  const demandEnabled = heroSettled
  const demandSettled = demandEnabled && isSettled("demand")
  const analyticsEnabled = demandSettled
  const analyticsSettled = analyticsEnabled && isSettled("analytics")
  // Chip counts are the final secondary stage — yield while a paid Match Run
  // holds the DB so per-chip analytics queries never compete with ranking.
  const chipCountsEnabled = analyticsSettled && !laneYielding
  const feedStateEnabled = j0Settled && !laneYielding
  // Hosted-lane availability (Myro Supported chip + full-time hosted band) is
  // J1: starts after J0 settles and yields during a Match Run so it never
  // competes with the initial feed/picks paint.
  const hostedEnabled = j0Settled && !laneYielding

  return {
    j0Settled,
    heroEnabled,
    demandEnabled,
    analyticsEnabled,
    chipCountsEnabled,
    feedStateEnabled,
    hostedEnabled,
    laneYielding,
  }
}
