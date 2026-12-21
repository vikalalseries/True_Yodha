/**
 * Signed-out internship visitors who press "Apply here" or "CV for this role"
 * return to that exact role after sign-in, without accepting arbitrary URLs.
 */
import assert from "node:assert/strict"
import test from "node:test"

import {
  clearInternshipRoleReturn,
  internshipRoleReturnPath,
  readInternshipRoleReturn,
  stashInternshipRoleReturn,
} from "../lib/internship-role-return"

function installFakeSessionStorage() {
  const store = new Map<string, string>()
  const fake = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
  }
  Object.defineProperty(globalThis, "sessionStorage", { value: fake, configurable: true })
  return store
}

test("stashes, reads, and clears both apply and cv intents", () => {
  installFakeSessionStorage()
  clearInternshipRoleReturn()
  assert.equal(readInternshipRoleReturn(), null)

  stashInternshipRoleReturn({ kind: "apply", jobId: "myro-intern-7" })
  assert.deepEqual(readInternshipRoleReturn(), { kind: "apply", jobId: "myro-intern-7" })
  assert.equal(internshipRoleReturnPath({ kind: "apply", jobId: "myro-intern-7" }), "/internships/myro-intern-7/apply")

  stashInternshipRoleReturn({ kind: "cv", jobId: "myro-intern-7" })
  assert.deepEqual(readInternshipRoleReturn(), { kind: "cv", jobId: "myro-intern-7" })
  assert.equal(internshipRoleReturnPath({ kind: "cv", jobId: "myro-intern-7" }), "/cv?jobId=myro-intern-7")

  clearInternshipRoleReturn()
  assert.equal(readInternshipRoleReturn(), null)
})

test("rejects path-smuggling or malformed job IDs on stash and read", () => {
  const store = installFakeSessionStorage()
  stashInternshipRoleReturn({ kind: "apply", jobId: "../../evil?x=1" })
  assert.equal(readInternshipRoleReturn(), null)

  store.set("myro_internship_role_return_v1", JSON.stringify({ kind: "apply", jobId: "foo/bar" }))
  assert.equal(readInternshipRoleReturn(), null)

  store.set("myro_internship_role_return_v1", JSON.stringify({ kind: "other", jobId: "ok-1" }))
  assert.equal(readInternshipRoleReturn(), null)
})
