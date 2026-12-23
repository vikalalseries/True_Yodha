import assert from "node:assert/strict"
import test from "node:test"
import Image, { size } from "../app/opengraph-image"

// Every share of himyro.com fetches this image. From at least 2026-12-17 to
// 12-23 all 215 requests were a 502: Satori (next/og) cannot parse
// `conic-gradient` or a sized `radial-gradient(1100px 700px at …)`, and it
// says so only while the PNG streams, after the 200 header is sent.
test("the site's share image renders as a PNG of the declared size", async () => {
  const response = await Image()
  const png = Buffer.from(await response.arrayBuffer())

  assert.deepEqual([...png.subarray(1, 4)], [0x50, 0x4e, 0x47])
  assert.equal(png.readUInt32BE(16), size.width)
  assert.equal(png.readUInt32BE(20), size.height)
})
