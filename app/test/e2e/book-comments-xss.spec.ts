import { test, expect } from '@playwright/test';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const mockDir = path.join(__dirname, 'mocks');
const apiIndex = JSON.parse(fs.readFileSync(path.join(mockDir, 'api_index.json'), 'utf-8'));
const apiBook = JSON.parse(fs.readFileSync(path.join(mockDir, 'api_book_1.json'), 'utf-8'));
const mockApiUrl = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

const payload = [
    '<p>安全简介 <strong>加粗</strong></p>',
    '<img src=x onerror="window.__commentXss=1">',
    '<svg onload="window.__commentXss=2"><text>隐藏</text></svg>',
    '<script>window.__commentXss=3</script>',
    '<a href="javascript:alert(4)" onclick="alert(5)">危险链接</a>',
    '<a href="https://example.com" onclick="alert(6)">正常链接</a>',
].join('');

async function expectSafeComments(comments: ReturnType<typeof commentsLocator>) {
    await expect(comments).toBeVisible();
    await expect(comments).toContainText('安全简介');
    await expect(comments.locator('strong')).toHaveText('加粗');
    await expect(comments.locator('img')).toHaveCount(0);
    await expect(comments.locator('svg')).toHaveCount(0);
    await expect(comments.locator('script')).toHaveCount(0);
    await expect(comments.locator('a')).toHaveAttribute('href', 'https://example.com');
    const html = await comments.innerHTML();
    expect(html).not.toContain('onerror');
    expect(html).not.toContain('onload');
    expect(html).not.toContain('javascript:');
}

function commentsLocator(page: import('@playwright/test').Page) {
    return page.locator('.book-comments').first();
}

test.beforeEach(async ({ page, request }) => {
    await request.post(`${mockApiUrl}/_test/reset`, { data: { installed: true } });
    await page.addInitScript(() => {
        window.localStorage.removeItem('talebook.activeTheme');
    });
});

test('library card list renders sanitized book comments without executing scripts', async ({ page, request }) => {
    const indexData = {
        ...apiIndex,
        random_books: [],
        new_books: [{ ...apiBook.book, comments: payload }],
    };
    await request.post(`${mockApiUrl}/_test/reset`, {
        data: { installed: true, indexData },
    });

    await page.goto('/');
    const comments = commentsLocator(page);
    await expectSafeComments(comments);
    await page.waitForTimeout(200);
    expect(await page.evaluate(() => (window as unknown as Record<string, unknown>).__commentXss)).toBeUndefined();
});

test('book detail page renders sanitized book comments without executing scripts', async ({ page }) => {
    await page.route('**/api/book/1', async (route) => {
        await route.fulfill({
            json: {
                ...apiBook,
                book: { ...apiBook.book, comments: payload },
            },
        });
    });

    await page.goto('/');
    await page.locator('a[href="/book/1"]').first().click();
    await expect(page).toHaveURL(/\/book\/1$/);
    const comments = commentsLocator(page);
    await expectSafeComments(comments);
    await page.waitForTimeout(200);
    expect(await page.evaluate(() => (window as unknown as Record<string, unknown>).__commentXss)).toBeUndefined();
});
