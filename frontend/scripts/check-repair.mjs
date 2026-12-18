// Run only against the disposable loopback FastAPI fixture in test_repair_learning_pg.
import { chromium } from 'playwright'
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
const [url, state, hash] = process.argv.slice(2)
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/)
const browser = await chromium.launch({ headless: true })
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 900 } })
  page.setDefaultTimeout(10000)
  await page.addInitScript(() => {
    sessionStorage.setItem('forgeflow.jwt', 'test-session')
    sessionStorage.setItem('forgeflow.user', 'local')
    sessionStorage.setItem('forgeflow.role', 'admin')
  })
  await page.route('**/*', route => {
    const requestUrl = route.request().url()
    return requestUrl.startsWith(url + '/') ? route.continue() : route.abort()
  })
  await page.goto(url + '/evals')
  const section = page.locator('section.panel').filter({ hasText: '修复经验与版本评测' })
  await section.getByText('查看 3 条任务来源').click()
  if (state === 'start') {
    await section.getByRole('button', { name: '运行对照实验' }).click()
    await section.getByText('排队中').waitFor()
  } else {
    await section.getByText('逐题结果').click()
    assert.equal(await section.getByText('批准灰度').count(), 0)
    if (hash) {
      const download = page.waitForEvent('download')
      await section.getByText('下载已验证补丁').click()
      const bytes = await readFile(await (await download).path())
      assert.equal(createHash('sha256').update(bytes).digest('hex'), hash)
    }
    await page.setViewportSize({ width: 1366, height: 1250 })
    await page.evaluate(() => window.scrollTo(0, 0))
    await section.screenshot({ path: '.pytest_cache/repair-browser.png' })
    page.once('dialog', dialog => dialog.accept())
    await section.getByText('撤回来源').first().click()
    await section.getByText(/暂无可评测草稿/).waitFor()
  }
  console.log('Repair browser test passed', state)
} finally {
  await browser.close()
}
