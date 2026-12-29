// The normal Python browser callback opens an isolated, live pending proposal.
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const url = new URL(process.argv[2])
assert.equal(url.hostname, '127.0.0.1')
async function review() {
  const browser = await chromium.launch({headless:true})
  try {
    const page = await browser.newPage()
    const response = await page.goto(url.href)
    assert(response.ok())
    const state = await page.evaluate(async () => (await fetch('/api/state')).json())
    assert.equal(state.focus.proposal_id, url.searchParams.get('proposal'))
    await page.waitForSelector('canvas, img, svg', {state:'visible',timeout:8000})
  } finally {await browser.close()}
}
review().catch(err => { console.error(err); process.exitCode = 1 })
