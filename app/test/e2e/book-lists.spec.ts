import { expect, test } from '@playwright/test';
import path from 'node:path';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const token = 'a'.repeat(64);
const sharePath = `/shared-book-list/${token}`;
const exampleBook = { id: 1, title: '测试书籍', author: '测试作者', img: '/get/cover/1.jpg' };

test.describe.configure({ timeout: 60_000 });

test.beforeEach(async ({ request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
});

test('creates a private list and copies an enabled share link', async ({ page, context }) => {
    let list: { id: number; name: string; share_token: string | null } | undefined;
    await page.route(/\/api\/book-list(?:\/.*)?$/, async route => {
        const request = route.request();
        const pathname = new URL(request.url()).pathname;
        if (request.method() === 'POST') {
            list = { id: 7, name: request.postDataJSON().name, share_token: null };
            await route.fulfill({ json: { err: 'ok', list } });
        } else if (pathname.endsWith('/share') && list) {
            list.share_token = request.method() === 'PUT' ? token : null;
            await route.fulfill({ json: { err: 'ok', list } });
        } else if (pathname === '/api/book-list/7' && list) {
            await route.fulfill({ json: { err: 'ok', list, books: [exampleBook] } });
        } else {
            await route.fulfill({ json: { err: 'ok', lists: list ? [list] : [] } });
        }
    });

    await page.goto('/me/book-list');
    await page.getByRole('button', { name: '新建书单' }).click();
    await page.getByRole('textbox', { name: '书单名称' }).fill('秋季共读');
    await page.getByRole('button', { name: '保存' }).click();
    await expect(page.getByRole('link', { name: '测试书籍' })).toHaveAttribute('href', '/book/1');
    await expect(page.getByRole('button', { name: '新建书单' })).toBeFocused();
    await expect(page.getByRole('textbox', { name: '只读分享链接' })).toHaveCount(0);
    await page.getByRole('button', { name: '开启分享' }).click();
    const url = new URL(sharePath, page.url()).href;
    await expect(page.getByRole('textbox', { name: '只读分享链接' })).toHaveValue(url);
    await context.grantPermissions(['clipboard-read', 'clipboard-write']);
    await page.getByRole('button', { name: '复制链接' }).click();
    await expect(page.getByText('已复制链接')).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(url);
    if (process.env.TB628_SCREENSHOT_DIR) {
        await page.screenshot({ path: path.join(process.env.TB628_SCREENSHOT_DIR, 'TB-628-book-list.png') });
    }
    await page.getByRole('button', { name: '撤销分享' }).click();
    await expect(page.getByRole('textbox', { name: '只读分享链接' })).toHaveCount(0);
});

test('adds the current book to a list from book details', async ({ page }) => {
    await page.route('**/api/book-list', route => route.fulfill({
        json: { err: 'ok', lists: [{ id: 7, name: '秋季共读', share_token: null }] },
    }));
    await page.route('**/api/book-list/7/book/1', route => route.fulfill({ json: { err: 'ok' } }));
    await page.goto('/book/1');
    await page.getByRole('button', { name: '加入书单' }).click();
    await page.getByRole('combobox', { name: '选择书单' }).press('ArrowDown');
    await page.getByText('秋季共读', { exact: true }).click();
    const response = page.waitForResponse(item => item.url().endsWith('/api/book-list/7/book/1'));
    await page.getByRole('button', { name: '加入', exact: true }).click();
    expect((await response).request().method()).toBe('PUT');
    await expect(page.getByText('已加入书单')).toBeVisible();
});

test('renders a read-only share and refreshes after changes', async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 812 });
    let shared = true;
    let books = [exampleBook];
    await page.route(`**/api${sharePath}`, route => route.fulfill({
        json: shared ? { err: 'ok', name: '秋季共读', books } : { err: 'book_list.not_found' },
    }));
    await page.goto(sharePath);
    await expect(page.getByRole('heading', { name: '秋季共读' })).toBeVisible({ timeout: 25_000 });
    await expect(page.getByRole('link', { name: '测试书籍' })).toBeVisible();
    await expect(page.getByRole('button', { name: '重命名' })).toHaveCount(0);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
    if (process.env.TB628_SCREENSHOT_DIR) {
        await page.screenshot({ path: path.join(process.env.TB628_SCREENSHOT_DIR, 'TB-628-shared-list-mobile.png') });
    }
    books = [];
    await page.reload();
    await expect(page.getByText('此书单没有你可查看的图书。')).toBeVisible({ timeout: 15_000 });
    shared = false;
    await page.reload();
    await expect(page.getByText('分享链接无效或已撤销。')).toBeVisible({ timeout: 15_000 });
});
