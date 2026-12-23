import type { CVContact, CVStructured } from "@/lib/api"
import type { UserProfile } from "@/lib/api"
import type { Issue } from "@/components/cv/builder/issue-model"
import type { PdfPageContact } from "@/components/cv/builder/pdf-page"
import { primaryLocation } from "@/lib/career-target"

export type MobileCVSection =
  | "contact"
  | "summary"
  | "experience"
  | "projects"
  | "skills"
  | "education"
  | "achievements"
  | "certifications"

export const EMPTY_CONTACT: CVContact = {
  name: "",
  title: "",
  email: "",
  phone: "",
  location: "",
  linkedin: "",
}

export function withContact(cv: CVStructured): CVStructured {
  return {
    ...cv,
    contact: { ...EMPTY_CONTACT, ...(cv.contact ?? {}) },
  }
}

export function previewContact(cv: CVStructured, profile: UserProfile | null): PdfPageContact {
  const contact = { ...EMPTY_CONTACT, ...(cv.contact ?? {}) }
  return {
    name: contact.name.trim() || profile?.full_name?.trim() || "Your name",
    title: contact.title.trim() || cv.experience[0]?.role || "",
    email: contact.email.trim(),
    phone: contact.phone.trim(),
    location: contact.location.trim() || primaryLocation(profile),
    linkedin: contact.linkedin.trim() || profile?.linkedin_url || "",
  }
}

export function sectionSummary(section: MobileCVSection, cv: CVStructured): string {
  if (section === "contact") {
    const count = Object.values(cv.contact ?? EMPTY_CONTACT).filter(value => value.trim()).length
    return count === 1 ? "1 detail" : `${count} details`
  }
  if (section === "summary") return cv.summary?.trim() ? "Added" : "Empty"
  if (section === "experience") return `${cv.experience.length} ${cv.experience.length === 1 ? "role" : "roles"}`
  if (section === "projects") return `${cv.projects.length} ${cv.projects.length === 1 ? "project" : "projects"}`
  if (section === "skills") {
    const count = (cv.skills_line ?? "").split(/[,|]/).filter(value => value.trim()).length
    return `${count} ${count === 1 ? "skill" : "skills"}`
  }
  if (section === "education") return `${cv.education.length} ${cv.education.length === 1 ? "entry" : "entries"}`
  if (section === "achievements") {
    const count = (cv.achievements ?? []).length
    return `${count} ${count === 1 ? "achievement" : "achievements"}`
  }
  return `${cv.certs.length} ${cv.certs.length === 1 ? "certification" : "certifications"}`
}

export function moveItem<T>(items: T[], from: number, direction: -1 | 1): T[] {
  const to = from + direction
  if (to < 0 || to >= items.length) return items
  const next = [...items]
  const [item] = next.splice(from, 1)
  next.splice(to, 0, item)
  return next
}

/** Map a CV diagnosis issue to the mobile editor tab that fixes it (spec #77 C2). */
export function sectionOf(issue: Issue): MobileCVSection | null {
  if (issue.target === "certs") return "certifications"
  if (issue.target === "achievements") return "achievements"
  if (issue.target) return issue.target
  if (issue.fix) {
    const kind = issue.fix.iid.split(":")[0]
    return kind === "summary" ? "summary" : kind === "proj_bullet" ? "projects" : "experience"
  }
  return null
}

export type MobileJobPrimaryStep = "tailor" | "export" | "apply"

/**
 * Single primary button progression on a phone job CV (matches desktop
 * PlaygroundHeader 1→2→3 and spec #80 one-main-button law):
 *   1. Tailor with Mentor until tailored
 *   2. Export (download tailored PDF) once tailored
 *   3. Apply at company once downloaded and an apply URL exists
 */
export function mobileJobPrimaryStep(opts: {
  tailored: boolean
  downloaded: boolean
  hasApplyUrl: boolean
}): MobileJobPrimaryStep {
  if (!opts.tailored) return "tailor"
  if (opts.downloaded && opts.hasApplyUrl) return "apply"
  return "export"
}
