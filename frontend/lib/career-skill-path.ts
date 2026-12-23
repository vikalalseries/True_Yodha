import { backendRequest } from "@/lib/api"
import type { OnboardingResult, TrainingMatch } from "@/lib/api"

export type SourceSeniority = "intern" | "entry" | "mid" | "senior" | "lead" | "executive"
export type SkillState = "on_cv" | "practised" | "not_evidenced"
export type DemandKind = "core" | "neighbor"
export type CertificateStatus = "none" | "issued" | "on_cv"

export const SENIORITY_LABEL: Record<SourceSeniority, string> = {
  intern: "Internship",
  entry: "Entry-level",
  mid: "Mid-level",
  senior: "Senior",
  lead: "Lead",
  executive: "Executive",
}

export interface CareerTargetSnapshot {
  id: string
  role_title: string
  career_area: string | null
  role_family: string
  seniority: SourceSeniority
  locations: string[]
  cv_baseline_id: number | null
  created_at: string | null
}

export interface DemandMeter {
  kind: DemandKind
  skill_job_count: number
  band_job_count: number
}

export interface SkillPathCard {
  skill_id: number | null
  taxonomy_key: string
  display_name: string
  state: SkillState
  current_level: number | null
  required_level: number | null
  evidence_pointer: string | null
  demand: DemandMeter | null
  /** Practice can start: the skill has a five-level ladder. */
  drillable: boolean
  certificate_status: CertificateStatus
  verification_id: string | null
  next_practice_level: number | null
}

export interface BandSkillMap {
  kind: "lower" | "anchor" | "higher"
  seniority: SourceSeniority
  job_count: number | null
  cards: SkillPathCard[]
}

export interface CareerSkillPath {
  needs_target: boolean
  /** What a missing target still needs: `role` (the whole Direction journey) or
   *  `level` (the work is chosen — ask the level alone). Null when set. */
  missing?: "role" | "level" | null
  snapshot: CareerTargetSnapshot | null
  lower: BandSkillMap | null
  anchor: BandSkillMap | null
  higher: BandSkillMap | null
  /** Finlatics programmes covering a gap in the anchor band, most-asked first.
   *  Matches only — Prep with no rooms lists the rest of the catalogue after. */
  training?: TrainingMatch[]
  next_action: {
    kind: string
    label: string
    taxonomy_key?: string | null
    skill_id?: number | null
    level?: number | null
    verification_id?: string | null
  } | null
  target_flow: OnboardingResult | null
}

export interface SkillCertificatePublic {
  skill_display_name: string
  achieved_level: number
  passed_at: string
  verification_id: string
  assessment_edition: string
}

export function certificateCvLine(cert: SkillCertificatePublic): string {
  return (
    `Myro Skill Certificate · ${cert.skill_display_name} · ` +
    `Level ${cert.achieved_level} · ${cert.passed_at.slice(0, 10)} · ${cert.verification_id}`
  )
}

export function addCertificateHref(verificationId: string): string {
  return `/cv?edit=1&addCert=${encodeURIComponent(verificationId)}`
}

/** What the target gate asks, or null when there is a target.
 *
 *  A direction is a role and a level (Shivam, 2026-10-27). Someone who chose the
 *  work and never a level is asked the level and nothing else — sending them
 *  back through the Field and Work steps is asking them to choose again. */
export function targetAsk(path: Pick<CareerSkillPath, "needs_target" | "missing"> | null | undefined): "level" | "direction" | null {
  if (!path?.needs_target) return null
  return path.missing === "level" ? "level" : "direction"
}

export const careerSkillPath = {
  get: (token: string) =>
    backendRequest<CareerSkillPath>("/career-skill-path", {
      headers: { Authorization: `Bearer ${token}` },
    }),
  publicCertificate: (verificationId: string) =>
    backendRequest<SkillCertificatePublic>(
      `/public/skill-certificates/${encodeURIComponent(verificationId)}`,
    ),
}
