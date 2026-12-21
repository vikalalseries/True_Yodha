/**
 * An account without a name (UX-28) must not read "?" on the avatar or "there"
 * in the greeting: the email stands in for the initial, and the greeting stands
 * alone.
 */
import assert from "node:assert/strict"
import test from "node:test"

import { renderToStaticMarkup } from "react-dom/server"

import { RailGreeting } from "../components/mission-control/command-rail"
import { accountInitials, firstNameOf } from "../lib/account-initials"

test("a name gives the first two words' initials", () => {
  assert.equal(accountInitials("Asha Verma Rao", "a@x.com"), "AV")
  assert.equal(accountInitials("  asha  ", null), "A")
})

test("no name falls back to the email's first letter", () => {
  assert.equal(accountInitials(null, "dfg@gmail.com"), "D")
  assert.equal(accountInitials("", "dfg@gmail.com"), "D")
  assert.equal(accountInitials("   ", "9lives@x.com"), "9")
})

test("neither a name nor an email gives nothing to show", () => {
  assert.equal(accountInitials(null, null), null)
  assert.equal(accountInitials(undefined, "  "), null)
})

test("first name is null for a missing or blank name", () => {
  assert.equal(firstNameOf("Asha Verma"), "Asha")
  assert.equal(firstNameOf(""), null)
  assert.equal(firstNameOf("   "), null)
  assert.equal(firstNameOf(null), null)
})

const rail = (name: string | null) =>
  renderToStaticMarkup(<RailGreeting greeting="Good evening" name={name} />)

test("the greeting names the person when it can", () => {
  assert.match(rail("Asha"), /Good evening, <strong>Asha<\/strong>/)
})

test("the greeting stands alone for an account with no name", () => {
  const html = rail(null)
  assert.match(html, /Good evening/)
  assert.doesNotMatch(html, /there/)
  assert.doesNotMatch(html, /Good evening,/)
})
