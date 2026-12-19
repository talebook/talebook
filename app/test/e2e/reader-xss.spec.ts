import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const payload = '<img src=x onerror="window.__xss=1"><script>window.__xss=2</script> & "quote"';

test.beforeEach(async ({ request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true, loggedIn: false } });
});

test('TXT reader renders chapter title and content as plain text', async ({ page }) => {
    await page.route('**/api/book/2', (route) => route.fulfill({
        json: { err: 'ok', book: { files: [{ format: 'txt' }] } },
    }));
    await page.route('**/api/book/txt/init?*', (route) => route.fulfill({
        json: {
            err: 'ok',
            msg: '已解析',
            data: { name: 'XSS 测试', content: [{ title: payload, start: 0, end: -1 }] },
        },
    }));
    await page.route('**/api/read/txt?*', (route) => route.fulfill({
        json: { err: 'ok', content: `第一行 ${payload}\n第二行` },
    }));

    await page.goto('/book/2/readtxt');

    const content = page.locator('.novel-content');
    await expect(content).toBeVisible();
    await expect(content.locator('h3')).toHaveText(payload);
    await expect(content.locator('.novel-text')).toContainText(payload);
    await expect(content.locator('.novel-text')).toContainText('第二行');
    await expect(content.locator('img')).toHaveCount(0);
    await expect(content.locator('script')).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as Record<string, unknown>).__xss)).toBeUndefined();
});

test('online reader renders chapter title and paragraphs as plain text', async ({ page }) => {
    const title = '<img src=x onerror="window.__xss=1">';
    await page.addInitScript(() => {
        sessionStorage.setItem('network_toc', JSON.stringify({
            name: 'XSS 网络小说',
            sourceId: 1,
            chapters: [{ name: '<img src=x onerror="window.__xss=1">', url: 'http://x.com/c/1' }],
        }));
    });
    await page.route('**/api/book-sources/content?*', (route) => route.fulfill({
        json: { err: 'ok', title: payload, content: `${payload}\n第二段 <em>强调</em>` },
    }));

    await page.goto('/network/read?source_id=1&index=0');

    const content = page.locator('.novel-content');
    await expect(content).toBeVisible();
    await expect(content.locator('h3')).toHaveText(title);
    await expect(content.locator('p').first()).toHaveText(payload);
    await expect(content.locator('p').nth(1)).toHaveText('第二段 <em>强调</em>');
    await expect(content.locator('img')).toHaveCount(0);
    await expect(content.locator('script')).toHaveCount(0);
    await expect(content.locator('em')).toHaveCount(0);
    expect(await page.evaluate(() => (window as unknown as Record<string, unknown>).__xss)).toBeUndefined();
});
