const assert = require('node:assert/strict');
const { createRequire } = require('node:module');
const path = require('node:path');
const { test } = require('node:test');

const base = process.env.READEST_BASE_URL;
const bookId = process.env.READEST_BOOK_ID || '1';
const screenshotDir = process.env.READEST_SCREENSHOT_DIR;
const fromApp = createRequire(path.join(__dirname, '../../app/package.json'));
const readUrl = base ? new URL(`/read/${bookId}`, base).href : '';

test('Readest uses the Talebook locale only while System Language is selected', { skip: !base }, async () => {
  const { chromium } = fromApp('playwright');
  const browser = await chromium.launch({
    channel: process.env.READEST_BROWSER_CHANNEL || undefined,
  });
  try {
    const context = await browser.newContext({ locale: 'en-US', viewport: { width: 1150, height: 780 } });
    const page = await context.newPage();
    const languageSelect = page.locator('[data-setting-id="settings.language.interfaceLanguage"] select');

    async function assertReadestLanguage(language, toolbarTitle) {
      await page.waitForFunction(({ language, toolbarTitle }) =>
        document.documentElement.lang.split('-')[0] === language &&
        [...document.querySelectorAll('button[title]')].some(button => button.title === toolbarTitle),
      { language, toolbarTitle });
      assert.equal(page.url(), readUrl);
    }

    async function openReadest(hostLanguage, language, toolbarTitle) {
      const response = await page.goto(readUrl);
      assert.equal(response.status(), 200);
      const launch = await page.locator('meta[name="talebook-reader-launch"]').getAttribute('content');
      assert.equal(new URLSearchParams(launch).get('mokeSystemLanguage'), hostLanguage);
      await page.waitForFunction(() => document.querySelector('foliate-view')?.renderer?.getContents()
        .some(({ doc }) => doc?.body?.innerText.trim()));
      await assertReadestLanguage(language, toolbarTitle);
      assert.equal(await page.evaluate(() => navigator.language), 'en-US');
    }

    async function selectTalebookLanguage(label, expectedCookie) {
      await page.goto(base);
      await page.getByRole('button', { name: /^(Language|语言|Язык)$/, exact: true }).first().click();
      await page.getByText(label, { exact: true }).click();
      await page.waitForFunction(expected => document.cookie.split('; ')
        .includes(`i18n_redirected=${expected}`), expectedCookie);
    }

    async function openLanguageSettings() {
      await page.keyboard.press('Shift+F');
      await page.locator('button[data-tab="Language"]').click();
      await languageSelect.waitFor();
    }

    await openReadest(null, 'en', 'Go to Library');
    await selectTalebookLanguage('简体中文', 'zh-CN');
    await openReadest('zh-CN', 'zh', '前往书库');

    await selectTalebookLanguage('Русский', 'ru-RU');
    await openReadest('ru-RU', 'ru', 'Перейти в библиотеку');
    await openLanguageSettings();
    await languageSelect.selectOption('en');
    await assertReadestLanguage('en', 'Go to Library');

    await selectTalebookLanguage('简体中文', 'zh-CN');
    await openReadest('zh-CN', 'en', 'Go to Library');
    await openLanguageSettings();
    assert.equal(await languageSelect.inputValue(), 'en');
    if (screenshotDir) await page.screenshot({ path: path.join(screenshotDir, 'readest-manual-language.png') });
    await languageSelect.selectOption('');
    await assertReadestLanguage('zh', '前往书库');
    if (screenshotDir) await page.screenshot({ path: path.join(screenshotDir, 'readest-system-language.png') });
    await openReadest('zh-CN', 'zh', '前往书库');
  } finally {
    await browser.close();
  }
});
