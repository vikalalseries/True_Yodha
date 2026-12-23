/**
 * L1 (U1-U3) phone upload recovery + ExperienceStep unreadable_text auto-open (ADR-0028).
 */
import assert from "node:assert/strict"
import test from "node:test"
import { renderToStaticMarkup } from "react-dom/server"

import { CVUploadStep } from "../components/cv/cv-upload-step"
import { ExperienceStep } from "../components/onboarding/experience-step"

test("ExperienceStep opens the typed experience box immediately on unreadable_text", () => {
  const html = renderToStaticMarkup(
    <ExperienceStep
      token={null}
      busy={false}
      error="This PDF looks scanned or image-only. Paste your CV text below."
      errorCode="unreadable_text"
      retryable={false}
      onUpload={() => {}}
      onDescribe={() => {}}
      onGuideMe={() => {}}
    />,
  )

  assert.match(html, /Describe your experience instead/)
  assert.match(html, /id="experience-description"/)
  assert.doesNotMatch(html, /No CV\? <button[^>]*>Describe your experience<\/button>/)
})

test("ExperienceStep keeps the typed box collapsed on ordinary errors", () => {
  const html = renderToStaticMarkup(
    <ExperienceStep
      token={null}
      busy={false}
      error="Network connection lost."
      errorCode="upload_post_interrupted"
      retryable={true}
      onUpload={() => {}}
      onDescribe={() => {}}
      onGuideMe={() => {}}
    />,
  )

  assert.doesNotMatch(html, /id="experience-description"/)
  assert.match(html, /No CV\? <button[^>]*>Describe your experience<\/button>/)
  assert.match(html, /Network connection lost\./)
})

test("CVUploadStep renders alert message when error is supplied", () => {
  const html = renderToStaticMarkup(
    <CVUploadStep
      busy={false}
      error="Upload failed. Check your connection."
      retryable={true}
      onUpload={() => {}}
    />,
  )

  assert.match(html, /role="alert"/)
  assert.match(html, /Upload failed\. Check your connection\./)
})
