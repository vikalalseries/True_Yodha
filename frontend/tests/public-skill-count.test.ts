import assert from "node:assert/strict"
import { readFile } from "node:fs/promises"
import test from "node:test"

import { TAXONOMY_SKILL_COUNT } from "../lib/public-stats-display"

type Node = { children?: Node[] }

// The stated figure must match the shipped taxonomy, so an upgrade cannot leave it behind.
test("the public skill count is the number of skills in the taxonomy", async () => {
  const file = new URL("../public/data/skill_taxonomy.json", import.meta.url)
  const { children } = JSON.parse(await readFile(file, "utf8")) as { children: Node[] }
  // A skill is a node with no children of its own.
  const leaves = (nodes: Node[]): number =>
    nodes.reduce((sum, node) => sum + (node.children ? leaves(node.children) : 1), 0)
  assert.equal(leaves(children), TAXONOMY_SKILL_COUNT)
})
