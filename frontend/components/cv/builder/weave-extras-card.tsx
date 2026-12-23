/**
 * WeaveExtrasCard — the CV-WIDE lines proposed for this job.
 *
 * These used to land unseen on whichever role was decided first. A summary is
 * the first thing a hiring manager reads; it gets its own card, its own Keep
 * mine / Take this, and it shows what it replaces.
 */
"use client"

import { useState } from "react"
import { Button } from "@/components/ui/button"
import { InlineWordDiff, SkillsLineDiff } from "./word-diff-view"

export function WeaveExtrasCard({
  summary,
  skillsLine,
  currentSummary,
  currentSkillsLine,
  editedSummary = null,
  editedSkillsLine = null,
  onEditSummary,
  onEditSkillsLine,
}: {
  summary: string | null
  skillsLine: string | null
  currentSummary: string
  currentSkillsLine: string
  editedSummary?: string | null
  editedSkillsLine?: string | null
  onEditSummary?: (text: string | null) => void
  onEditSkillsLine?: (text: string | null) => void
}) {
  const [editingField, setEditingField] = useState<"summary" | "skills" | null>(null)
  const [draft, setDraft] = useState("")

  const shownSummary = editedSummary ?? summary
  const shownSkills = editedSkillsLine ?? skillsLine

  function startEdit(field: "summary" | "skills", current: string) {
    setEditingField(field)
    setDraft(current)
  }

  function saveEdit(field: "summary" | "skills", base: string) {
    const clean = draft.trim()
    const next = clean && clean !== base ? clean : null
    if (field === "summary") onEditSummary?.(next)
    else onEditSkillsLine?.(next)
    setEditingField(null)
  }

  return (
    <div className="tw-role">
      <div className="tw-role-head">
        <span className="tw-role-title">Top of your CV</span>
        <span className="tw-role-co">Summary &amp; skills</span>
      </div>

      {summary && shownSummary && (
        <div className="tw-extra">
          <div className="tw-extra-head">
            <span className="tw-extra-label">Summary</span>
            {onEditSummary && editingField !== "summary" && (
              <Button
                variant="outline"
                size="sm"
                className="tw-edit-chip"
                onClick={() => startEdit("summary", shownSummary)}
              >
                Edit text
              </Button>
            )}
          </div>
          {editingField === "summary" ? (
            <div className="tw-inline-edit-wrap">
              <textarea
                className="tw-composer tw-inline-textarea"
                rows={3}
                aria-label="Edit summary"
                value={draft}
                onChange={e => setDraft(e.target.value)}
              />
              <div className="tw-inline-edit-actions">
                <Button variant="neutral" size="sm" onClick={() => setEditingField(null)}>Cancel</Button>
                <Button variant="solid" size="sm" onClick={() => saveEdit("summary", summary)}>Save line</Button>
              </div>
            </div>
          ) : (
            <p className="tw-role-text">
              {currentSummary.trim() ? (
                <InlineWordDiff before={currentSummary} after={shownSummary} />
              ) : (
                shownSummary
              )}
            </p>
          )}
        </div>
      )}

      {skillsLine && shownSkills && (
        <div className="tw-extra">
          <div className="tw-extra-head">
            <span className="tw-extra-label">Skills line</span>
            {onEditSkillsLine && editingField !== "skills" && (
              <Button
                variant="outline"
                size="sm"
                className="tw-edit-chip"
                onClick={() => startEdit("skills", shownSkills)}
              >
                Edit text
              </Button>
            )}
          </div>
          {editingField === "skills" ? (
            <div className="tw-inline-edit-wrap">
              <textarea
                className="tw-composer tw-inline-textarea"
                rows={2}
                aria-label="Edit skills line"
                value={draft}
                onChange={e => setDraft(e.target.value)}
              />
              <div className="tw-inline-edit-actions">
                <Button variant="neutral" size="sm" onClick={() => setEditingField(null)}>Cancel</Button>
                <Button variant="solid" size="sm" onClick={() => saveEdit("skills", skillsLine)}>Save line</Button>
              </div>
            </div>
          ) : (
            <p className="tw-role-text">
              {currentSkillsLine.trim() ? (
                <SkillsLineDiff before={currentSkillsLine} after={shownSkills} />
              ) : (
                shownSkills
              )}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
