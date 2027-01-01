import json
import shutil
import subprocess
import unittest
from pathlib import Path

from jinja2 import Environment, FileSystemLoader


TEMPLATES = Path(__file__).resolve().parents[1] / "webserver/resources"

SCENARIOS = r"""
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const { guest, account } = JSON.parse(fs.readFileSync(0, 'utf8'))

const legacyKey = 'lastReadPosition_/library/get/extract/1/'
const guestKey = 'candle-reader:guest-progress:/library/api/book/1'
const old = 'epubcfi(/6/4[two]!/4/2/1:0)'
const newer = 'epubcfi(/6/6[three]!/4/2/1:0)'

function open(script, entries = [[legacyKey, old]]) {
  const storage = new Map(entries)
  const reads = []
  const requests = []
  let click, progress
  const button = { hidden: true, addEventListener(_, handler) { click = handler } }
  const location = { reloads: 0, reload() { this.reloads++ } }

  vm.runInNewContext(script, {
    Reader: class { constructor(_, { progress_callbacks }) { progress = progress_callbacks } },
    document: { getElementById: id => id === 'restore-legacy-progress' ? button : { style: {} } },
    window: { location },
    localStorage: {
      getItem(key) { reads.push(key); return storage.get(key) ?? null },
      setItem(key, value) { storage.set(key, value) },
    },
    fetch: async (url, options) => {
      requests.push({ url, options })
      return { json: async () => ({ err: 'ok', progress: { cfi: newer } }) }
    },
    AbortSignal: {},
  })

  return { storage, reads, requests, click, progress, button, location }
}

async function verify() {
  const upgrade = open(guest)
  assert.equal(upgrade.progress.load(), null)
  assert.equal(upgrade.button.hidden, false)
  assert.equal(upgrade.storage.has(guestKey), false)
  assert.equal(upgrade.location.reloads, 0)
  upgrade.click()
  assert.deepEqual([...upgrade.storage], [[legacyKey, old], [guestKey, old]])
  assert.equal(upgrade.location.reloads, 1)
  assert.equal(upgrade.requests.length, 0)

  const existing = open(guest, [[legacyKey, old], [guestKey, newer]])
  assert.equal(existing.progress.load(), newer)
  assert.equal(existing.button.hidden, true)
  assert.deepEqual(existing.reads, [guestKey])

  const otherTab = open(guest)
  assert.equal(otherTab.progress.load(), null)
  otherTab.storage.set(guestKey, newer)
  otherTab.click()
  assert.equal(otherTab.storage.get(guestKey), newer)
  assert.equal(otherTab.location.reloads, 0)
  assert.equal(otherTab.button.hidden, true)

  const turning = open(guest)
  assert.equal(turning.progress.load(), null)
  turning.progress.save(newer)
  assert.equal(turning.storage.get(guestKey), newer)
  assert.equal(turning.button.hidden, true)

  const differentBook = open(guest, [['lastReadPosition_/library/get/extract/2/', old]])
  assert.equal(differentBook.progress.load(), null)
  assert.equal(differentBook.button.hidden, true)

  const signedIn = open(account)
  assert.equal(await signedIn.progress.load(), newer)
  await signedIn.progress.save(old)
  assert.deepEqual(signedIn.reads, [])
  assert.deepEqual([...signedIn.storage], [[legacyKey, old]])
  assert.deepEqual(signedIn.requests.map(({ url }) => url), Array(2).fill('/library/api/book/1/progress'))
  assert.deepEqual(signedIn.requests.map(({ options }) => options.headers['X-Talebook-Progress-Account']),
    ['test-account', 'test-account'])
  assert.equal(signedIn.requests[1].options.method, 'POST')
  assert.deepEqual(JSON.parse(signedIn.requests[1].options.body), { progress: { cfi: old } })
}

verify().catch(error => { console.error(error); process.exitCode = 1 })
"""


@unittest.skipUnless(shutil.which("node"), "requires Node.js to exercise the reader host script")
class TestCandleGuestProgress(unittest.TestCase):
    def test_legacy_restore_is_explicit_book_scoped_and_guest_only(self):
        template = Environment(loader=FileSystemLoader(TEMPLATES)).get_template("book/creader.html")
        context = {
            "book": {"id": 1, "title": "Upgrade fixture"},
            "RES": "/library",
            "BASE_PATH": "/library",
            "epub_dir": "/get/extract/1",
            "is_ready": True,
        }
        guest = template.render(**context, reader_user_json="null", reader_progress_account="")
        account = template.render(**context, reader_user_json='{"id":1}', reader_progress_account="test-account")
        restore = '<button type="button" id="restore-legacy-progress" hidden>'
        self.assertIn(restore + "恢复旧阅读位置</button>", guest)
        self.assertNotIn(restore, account)

        def host_script(html):
            script = html.split('<script type="module"', 1)[1].split(">", 1)[1].split("</script>", 1)[0]
            return "\n".join(line for line in script.splitlines() if not line.strip().startswith("import "))

        result = subprocess.run(
            ["node", "-e", SCENARIOS],
            input=json.dumps({"guest": host_script(guest), "account": host_script(account)}),
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
