"use client"

/**
 * Structured CV editor on the reviewer desk (/admin/checks).
 * Lets the reviewer edit a user's Main CV (or write one from scratch) directly
 * inside Myro and save it through PUT /admin/human-checks/{id}/cv so it renders
 * immediately as their Myro CV + PDF/DOCX.
 */

import { Plus, Trash2 } from "lucide-react"

import { Button } from "@/components/ui/button"
import type { CVStructured } from "@/lib/api"

export interface EditableCV {
  contact: {
    name: string
    title: string
    email: string
    phone: string
    location: string
    linkedin: string
  }
  summary: string
  experience: { company: string; role: string; dates: string; location: string; bulletsText: string }[]
  projects: { name: string; dates: string; bulletsText: string }[]
  education: { institution: string; degree: string; dates: string; grade: string; location: string; bulletsText: string }[]
  skillsLine: string
  achievementsText: string
  certsText: string
}

const splitLines = (text: string) =>
  text
    .split("\n")
    .map((l) => l.replace(/^[•\-*]\s*/, "").trim())
    .filter(Boolean)

export function toEditableCV(cv: CVStructured | null | undefined): EditableCV {
  return {
    contact: {
      name: cv?.contact?.name ?? "",
      title: cv?.contact?.title ?? "",
      email: cv?.contact?.email ?? "",
      phone: cv?.contact?.phone ?? "",
      location: cv?.contact?.location ?? "",
      linkedin: cv?.contact?.linkedin ?? "",
    },
    summary: cv?.summary ?? "",
    experience: (cv?.experience ?? []).map((e) => ({
      company: e.company ?? "",
      role: e.role ?? "",
      dates: e.dates ?? "",
      location: e.location ?? "",
      bulletsText: (e.bullets ?? []).join("\n"),
    })),
    projects: (cv?.projects ?? []).map((p) => ({
      name: p.name ?? "",
      dates: p.dates ?? "",
      bulletsText: (p.bullets ?? []).join("\n"),
    })),
    education: (cv?.education ?? []).map((ed) => ({
      institution: ed.institution ?? "",
      degree: ed.degree ?? "",
      dates: ed.dates ?? "",
      grade: ed.grade ?? "",
      location: ed.location ?? "",
      bulletsText: (ed.bullets ?? []).join("\n"),
    })),
    skillsLine: cv?.skills_line ?? "",
    achievementsText: (cv?.achievements ?? []).join("\n"),
    certsText: (cv?.certs ?? []).join("\n"),
  }
}

export function toCVStructured(e: EditableCV): CVStructured {
  return {
    contact: {
      name: e.contact.name.trim(),
      title: e.contact.title.trim(),
      email: e.contact.email.trim(),
      phone: e.contact.phone.trim(),
      location: e.contact.location.trim(),
      linkedin: e.contact.linkedin.trim(),
    },
    summary: e.summary.trim() || null,
    experience: e.experience
      .filter((r) => r.company.trim() || r.role.trim() || r.bulletsText.trim())
      .map((r) => ({
        company: r.company.trim(),
        role: r.role.trim(),
        dates: r.dates.trim(),
        location: r.location.trim(),
        bullets: splitLines(r.bulletsText),
      })),
    projects: e.projects
      .filter((p) => p.name.trim() || p.bulletsText.trim())
      .map((p) => ({
        name: p.name.trim(),
        dates: p.dates.trim(),
        bullets: splitLines(p.bulletsText),
      })),
    education: e.education
      .filter((ed) => ed.institution.trim() || ed.degree.trim())
      .map((ed) => ({
        institution: ed.institution.trim(),
        degree: ed.degree.trim(),
        dates: ed.dates.trim(),
        grade: ed.grade.trim(),
        location: ed.location.trim(),
        bullets: splitLines(ed.bulletsText),
      })),
    skills_line: e.skillsLine.trim() || null,
    achievements: splitLines(e.achievementsText),
    certs: splitLines(e.certsText),
  }
}

export function CVReviewerEditor({
  value,
  onChange,
}: {
  value: EditableCV
  onChange: (next: EditableCV) => void
}) {
  const set = (patch: Partial<EditableCV>) => onChange({ ...value, ...patch })
  const setContact = (patch: Partial<EditableCV["contact"]>) =>
    onChange({ ...value, contact: { ...value.contact, ...patch } })

  return (
    <div className="rv-blocks">
      <div className="rv-grid-2">
        <label className="rv-field">
          <span>Full name</span>
          <input className="tm-input" value={value.contact.name} onChange={(e) => setContact({ name: e.target.value })} />
        </label>
        <label className="rv-field">
          <span>Headline / Title</span>
          <input className="tm-input" value={value.contact.title} onChange={(e) => setContact({ title: e.target.value })} />
        </label>
        <label className="rv-field">
          <span>Email</span>
          <input className="tm-input" value={value.contact.email} onChange={(e) => setContact({ email: e.target.value })} />
        </label>
        <label className="rv-field">
          <span>Phone</span>
          <input className="tm-input" value={value.contact.phone} onChange={(e) => setContact({ phone: e.target.value })} />
        </label>
        <label className="rv-field">
          <span>Location</span>
          <input className="tm-input" value={value.contact.location} onChange={(e) => setContact({ location: e.target.value })} />
        </label>
        <label className="rv-field">
          <span>LinkedIn</span>
          <input className="tm-input" value={value.contact.linkedin} onChange={(e) => setContact({ linkedin: e.target.value })} />
        </label>
      </div>

      <label className="rv-field">
        <span>Summary</span>
        <textarea
          className="tm-input rv-area"
          rows={3}
          value={value.summary}
          onChange={(e) => set({ summary: e.target.value })}
        />
      </label>

      <div className="rv-section-bar">
        <span className="rv-meta">Experience ({value.experience.length})</span>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() =>
            set({
              experience: [
                ...value.experience,
                { company: "", role: "", dates: "", location: "", bulletsText: "" },
              ],
            })
          }
        >
          <Plus size={14} aria-hidden="true" />
          Add role
        </Button>
      </div>

      {value.experience.map((role, i) => (
        <div key={i} className="rv-item-box">
          <div className="rv-grid-2">
            <label className="rv-field">
              <span>Role</span>
              <input
                className="tm-input"
                value={role.role}
                onChange={(e) =>
                  set({
                    experience: value.experience.map((r, j) => (j === i ? { ...r, role: e.target.value } : r)),
                  })
                }
              />
            </label>
            <label className="rv-field">
              <span>Company</span>
              <input
                className="tm-input"
                value={role.company}
                onChange={(e) =>
                  set({
                    experience: value.experience.map((r, j) => (j === i ? { ...r, company: e.target.value } : r)),
                  })
                }
              />
            </label>
            <label className="rv-field">
              <span>Dates</span>
              <input
                className="tm-input"
                value={role.dates}
                onChange={(e) =>
                  set({
                    experience: value.experience.map((r, j) => (j === i ? { ...r, dates: e.target.value } : r)),
                  })
                }
              />
            </label>
            <label className="rv-field">
              <span>Location</span>
              <input
                className="tm-input"
                value={role.location}
                onChange={(e) =>
                  set({
                    experience: value.experience.map((r, j) => (j === i ? { ...r, location: e.target.value } : r)),
                  })
                }
              />
            </label>
          </div>
          <label className="rv-field">
            <span>Bullets (one per line)</span>
            <textarea
              className="tm-input rv-area"
              rows={4}
              value={role.bulletsText}
              onChange={(e) =>
                set({
                  experience: value.experience.map((r, j) => (j === i ? { ...r, bulletsText: e.target.value } : r)),
                })
              }
            />
          </label>
          <div className="rv-item-foot">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => set({ experience: value.experience.filter((_, j) => j !== i) })}
            >
              <Trash2 size={14} aria-hidden="true" />
              Remove role
            </Button>
          </div>
        </div>
      ))}

      <div className="rv-section-bar">
        <span className="rv-meta">Projects ({value.projects.length})</span>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => set({ projects: [...value.projects, { name: "", dates: "", bulletsText: "" }] })}
        >
          <Plus size={14} aria-hidden="true" />
          Add project
        </Button>
      </div>

      {value.projects.map((proj, i) => (
        <div key={i} className="rv-item-box">
          <div className="rv-grid-2">
            <label className="rv-field">
              <span>Project name</span>
              <input
                className="tm-input"
                value={proj.name}
                onChange={(e) =>
                  set({ projects: value.projects.map((p, j) => (j === i ? { ...p, name: e.target.value } : p)) })
                }
              />
            </label>
            <label className="rv-field">
              <span>Dates</span>
              <input
                className="tm-input"
                value={proj.dates}
                onChange={(e) =>
                  set({ projects: value.projects.map((p, j) => (j === i ? { ...p, dates: e.target.value } : p)) })
                }
              />
            </label>
          </div>
          <label className="rv-field">
            <span>Bullets (one per line)</span>
            <textarea
              className="tm-input rv-area"
              rows={3}
              value={proj.bulletsText}
              onChange={(e) =>
                set({
                  projects: value.projects.map((p, j) => (j === i ? { ...p, bulletsText: e.target.value } : p)),
                })
              }
            />
          </label>
          <div className="rv-item-foot">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => set({ projects: value.projects.filter((_, j) => j !== i) })}
            >
              <Trash2 size={14} aria-hidden="true" />
              Remove project
            </Button>
          </div>
        </div>
      ))}

      <div className="rv-section-bar">
        <span className="rv-meta">Education ({value.education.length})</span>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() =>
            set({
              education: [
                ...value.education,
                { institution: "", degree: "", dates: "", grade: "", location: "", bulletsText: "" },
              ],
            })
          }
        >
          <Plus size={14} aria-hidden="true" />
          Add education
        </Button>
      </div>

      {value.education.map((ed, i) => (
        <div key={i} className="rv-item-box">
          <div className="rv-grid-2">
            <label className="rv-field">
              <span>Institution</span>
              <input
                className="tm-input"
                value={ed.institution}
                onChange={(e) =>
                  set({
                    education: value.education.map((x, j) => (j === i ? { ...x, institution: e.target.value } : x)),
                  })
                }
              />
            </label>
            <label className="rv-field">
              <span>Degree</span>
              <input
                className="tm-input"
                value={ed.degree}
                onChange={(e) =>
                  set({
                    education: value.education.map((x, j) => (j === i ? { ...x, degree: e.target.value } : x)),
                  })
                }
              />
            </label>
            <label className="rv-field">
              <span>Dates</span>
              <input
                className="tm-input"
                value={ed.dates}
                onChange={(e) =>
                  set({
                    education: value.education.map((x, j) => (j === i ? { ...x, dates: e.target.value } : x)),
                  })
                }
              />
            </label>
            <label className="rv-field">
              <span>Grade / CGPA</span>
              <input
                className="tm-input"
                value={ed.grade}
                onChange={(e) =>
                  set({
                    education: value.education.map((x, j) => (j === i ? { ...x, grade: e.target.value } : x)),
                  })
                }
              />
            </label>
          </div>
          <div className="rv-item-foot">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => set({ education: value.education.filter((_, j) => j !== i) })}
            >
              <Trash2 size={14} aria-hidden="true" />
              Remove education
            </Button>
          </div>
        </div>
      ))}

      <label className="rv-field">
        <span>Skills line (comma-separated)</span>
        <input
          className="tm-input"
          value={value.skillsLine}
          onChange={(e) => set({ skillsLine: e.target.value })}
        />
      </label>

      <label className="rv-field">
        <span>Achievements (one per line)</span>
        <textarea
          className="tm-input rv-area"
          rows={3}
          value={value.achievementsText}
          onChange={(e) => set({ achievementsText: e.target.value })}
        />
      </label>

      <label className="rv-field">
        <span>Certifications (one per line)</span>
        <textarea
          className="tm-input rv-area"
          rows={2}
          value={value.certsText}
          onChange={(e) => set({ certsText: e.target.value })}
        />
      </label>
    </div>
  )
}
