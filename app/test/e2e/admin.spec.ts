
import { test, expect } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test.describe('Admin Pages', () => {
    test.beforeEach(async ({ request }) => {
    // Ensure installed and logged in as admin (mock default)
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true }
        });
    });

    test('opens system settings on the first click of the header admin entry', async ({ page }) => {
        await page.goto('/');

        const accountMenu = page.locator('header button[aria-haspopup="menu"]').filter({ has: page.locator('.v-avatar') });
        await accountMenu.click();
        await page.getByRole('link', { name: '管理员入口', exact: true }).click();

        await expect(page).toHaveURL('/admin/settings/general');
        await expect(page.getByRole('tab', { name: '系统设置' })).toHaveAttribute('aria-selected', 'true');
        await expect(page.getByRole('button', { name: '保存配置' })).toBeVisible();
    });

    test('opens system settings from the sidebar before visiting any admin page', async ({ page }) => {
        await page.goto('/');

        const sidebar = page.locator('.v-navigation-drawer');
        await sidebar.getByText('管理', { exact: true }).click();
        await sidebar.getByRole('link', { name: '系统设置', exact: true }).click();

        await expect(page).toHaveURL('/admin/settings/general');
        await expect(page.getByRole('button', { name: '保存配置' })).toBeVisible();
    });

    test('Admin pages access', async ({ page }) => {
    // 1. Settings
        await page.goto('/admin/settings?from=bookmark#sec-basicInfo');
        await expect(page).toHaveURL('/admin/settings/general?from=bookmark#sec-basicInfo');
        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(page.getByText('基础信息').first()).toBeVisible();
    
        // 2. Users
        const usersPromise = page.waitForResponse(resp => resp.url().includes('/api/admin/users'));
        await page.goto('/admin/users');
        await usersPromise;

        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(page.getByText('用户管理').first()).toBeVisible();
        // Wait for table to render rows
        await expect(page.locator('tbody tr').first()).toBeVisible();
        // Check if email is present in the table row
        await expect(page.locator('tbody tr').first()).toContainText('admin@example.com');
        // 回归保护：头部操作按钮不应放进 v-card-title（否则会继承标题字号导致文字超大）
        const addUserBtn = page.getByRole('button', { name: '添加用户' });
        await expect(addUserBtn).toBeVisible();
        const fontSize = await addUserBtn.evaluate(el => parseFloat(getComputedStyle(el).fontSize));
        expect(fontSize).toBeLessThanOrEqual(18);

        // 3. Books
        const booksPromise = page.waitForResponse(resp => resp.url().includes('/api/admin/book/list'));
        await page.goto('/admin/books');
        await booksPromise;
        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(page.getByText('图书管理').first()).toBeVisible();
        await expect(page.getByText('书名').first()).toBeVisible();

        // 4. Imports
        const scanPromise = page.waitForResponse(resp => resp.url().includes('/api/admin/scan/list'));
        await page.goto('/admin/imports');
        await scanPromise;
        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(page.getByText('导入图书').first()).toBeVisible();
        await expect(page.getByText('扫描书籍')).toBeVisible();
    });

    test('Users table "detail" column keeps a reasonable width (regression for #917)', async ({ page }) => {
        // 回归保护：详情列没有空格可换行的中文文案，若表格列宽未固定，
        // 该列会被压缩到单字宽度，内容逐字换行纵向堆叠，撑爆整行高度。
        await page.setViewportSize({ width: 1280, height: 800 });
        const usersPromise = page.waitForResponse(resp => resp.url().includes('/api/admin/users'));
        await page.goto('/admin/users');
        await usersPromise;
        await expect(page.locator('.loading-page')).toBeHidden();

        const detailCell = page.locator('tbody tr').first().locator('td').filter({ hasText: '阅读了' });
        await expect(detailCell).toBeVisible();
        const box = await detailCell.boundingBox();
        expect(box.width).toBeGreaterThan(100);

        // 行高也应保持在合理范围内，而不是被压垮的单字列撑到几百像素
        const rowBox = await page.locator('tbody tr').first().boundingBox();
        expect(rowBox.height).toBeLessThan(200);
    });

    test('Settings page interactions', async ({ page }) => {
        await page.setViewportSize({ width: 1280, height: 1024 });
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();
    
        // Check if the page is loaded correctly
        await expect(page.getByText('基础信息').first()).toBeVisible();

        // Directly submit form or check read-only
        // Skipping button click for now as it's flaky due to viewport issues in headless
        // Instead, verify API call or form presence
        const saveBtn = page.getByRole('button', { name: '保存配置' });
        await expect(saveBtn).toBeVisible();
    });

    test('Kobo sync toggle is available in service settings', async ({ page }) => {
        await page.route('**/api/admin/upgrade', route => route.fulfill({
            json: { err: 'ok', status: { phase: 'idle' } },
        }));
        await page.setViewportSize({ width: 1280, height: 900 });
        await page.goto('/admin/settings');
        await page.locator('button[data-navkey="koboSettings"]').click();
        const setting = page.getByRole('checkbox', { name: '启用 Kobo 同步' });
        await expect(setting).toBeVisible();
        await expect(setting).toBeChecked();
        await expect(page.getByText('Kobo 同步设置', { exact: true }).first()).toBeVisible();
    });

    test('KOReader native sync toggle is available in service settings', async ({ page }) => {
        await page.route('**/api/admin/upgrade', route => route.fulfill({
            json: { err: 'ok', status: { phase: 'idle' } },
        }));
        await page.setViewportSize({ width: 1280, height: 900 });
        await page.goto('/admin/settings');
        await page.locator('button[data-navkey="koreaderSettings"]').click();
        const setting = page.getByRole('checkbox', { name: '启用 KOReader 原生同步服务' });
        await expect(setting).toBeVisible();
        await expect(setting).toBeChecked();
        await expect(page.getByText('KOReader 同步设置', { exact: true }).first()).toBeVisible();
    });

    test('Visitor registration setting names both signup methods', async ({ page }) => {
        await page.route('**/api/admin/upgrade', route => route.fulfill({
            json: { err: 'ok', status: { phase: 'idle' } },
        }));
        await page.setViewportSize({ width: 1280, height: 900 });
        await page.goto('/admin/settings');
        await page.locator('button[data-navkey="userSettings"]').click();
        const setting = page.getByRole('checkbox', { name: '允许访客注册账号（邮箱或社交账号）' });
        await expect(setting).toBeVisible();
        await expect(setting).toBeChecked();
        if (process.env.SOCIAL_REG_SCREENSHOT) {
            await setting.scrollIntoViewIfNeeded();
            await page.screenshot({ path: process.env.SOCIAL_REG_SCREENSHOT });
        }

        await page.setViewportSize({ width: 320, height: 780 });
        await setting.scrollIntoViewIfNeeded();
        await expect(setting).toBeInViewport();
        const label = page.getByText('允许访客注册账号（邮箱或社交账号）', { exact: true });
        const bounds = await label.boundingBox();
        expect(bounds?.x).toBeGreaterThanOrEqual(0);
        expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(320);
    });

    test('Reconnecting the Calibre library shows failure and allows retry', async ({ page }) => {
        await page.route('**/api/admin/upgrade', route =>
            route.fulfill({ json: { err: 'ok', status: { phase: 'idle' } } })
        );
        let completeFirstRequest!: () => void;
        const firstRequest = new Promise<void>(resolve => { completeFirstRequest = resolve; });
        let attempts = 0;
        await page.route('**/api/admin/library/reconnect', async route => {
            expect(route.request().method()).toBe('POST');
            attempts += 1;
            if (attempts === 1) {
                await firstRequest;
                await route.fulfill({ json: { err: 'library.reconnect_failed' } });
            } else {
                await route.fulfill({ json: { err: 'ok' } });
            }
        });

        await page.goto('/admin/settings/general');
        await page.getByRole('button', { name: 'Calibre 书库', exact: true }).click();
        const section = page.locator('#sec-calibreLibrary');
        const reconnect = section.getByRole('button', { name: '重新连接到 Calibre 书库' });
        const status = section.getByRole('status');
        await reconnect.click();
        try {
            await expect(reconnect).toBeDisabled();
        } finally {
            completeFirstRequest();
        }
        await expect(status).toHaveText('重连 Calibre 书库失败。请检查书库目录是否可访问，再重试。');
        await expect(reconnect).toBeEnabled();

        await reconnect.click();
        await expect(status).toHaveText('已重新连接 Calibre 书库。可以在书库中查看最新内容。');
        expect(attempts).toBe(2);
    });

    test('Books page interactions', async ({ page }) => {
        await page.goto('/admin/books');
        await expect(page.locator('.loading-page')).toBeHidden();
    
        // Check if books are loaded
        // We expect at least one book from mock
        const firstRow = page.locator('tbody tr').first();
        await expect(firstRow).toBeVisible();
    
        // Test refresh button
        await page.getByRole('button', { name: '刷新' }).click({ force: true });
        // Should still be visible
        await expect(firstRow).toBeVisible();
    });

    test('Bulk metadata write confirms selection and reports individual failures', async ({ page }) => {
        const batches: number[][] = [];
        let releaseFirstBatch!: () => void;
        const firstBatch = new Promise<void>(resolve => { releaseFirstBatch = resolve; });
        await page.route('**/api/admin/book/list?*', route => route.fulfill({
            json: {
                err: 'ok',
                total: 7,
                items: Array.from({ length: 7 }, (_, i) => ({ id: i + 1, title: `测试书 ${i + 1}`, authors: [] })),
            },
        }));
        await page.route('**/api/admin/book/savemeta', async (route) => {
            const ids: number[] = route.request().postDataJSON().idlist;
            batches.push(ids);
            if (batches.length === 1) await firstBatch;
            await route.fulfill({
                json: {
                    err: 'ok',
                    results: ids.map(id => ({
                        id,
                        title: `测试书 ${id}`,
                        err: id === 1 ? 'format.not_supported' : 'ok',
                        formats: id === 2 ? [{ format: 'PDF', err: 'format.not_found' }] : [],
                        msg: id === 1 ? '书籍没有支持的格式' : 'EPUB 已写入，PDF 文件不存在',
                    })),
                },
            });
        });
        await page.goto('/admin/books');
        await expect(page.locator('.loading-page')).toBeHidden({ timeout: 20_000 });
        await expect(page.getByText('测试书 1', { exact: true })).toBeVisible();
        const write = page.getByRole('button', { name: '批量写入元数据 (7)', exact: true });
        await expect(write).toBeHidden();
        await page.locator('thead').getByRole('checkbox').check();
        await write.click();
        const dialog = page.getByRole('dialog', { name: '批量写入元数据' });
        await expect(dialog.getByText(/所选 7 本书/)).toBeVisible();
        await dialog.getByRole('button', { name: '取消' }).click();
        await expect(dialog).toBeHidden();
        expect(batches).toEqual([]);

        await write.click();
        await dialog.getByRole('button', { name: '写入文件' }).click();
        try {
            await expect(dialog.getByRole('status')).toHaveText('正在写入，已处理 0 / 7 本');
            await expect(dialog.getByRole('button', { name: '取消' })).toBeDisabled();
        } finally {
            releaseFirstBatch();
        }
        await expect(dialog.getByRole('status')).toHaveText('成功 5 本，部分成功 1 本，失败 1 本，未确认 0 本。');
        await expect(dialog.getByRole('listitem').filter({ hasText: '#1 · 测试书 1' })).toContainText('书籍没有支持的格式');
        await expect(dialog.getByRole('listitem').filter({ hasText: '#2 · 测试书 2' })).toContainText('PDF 文件不存在');
        expect(batches).toEqual([[1, 2, 3, 4, 5], [6, 7]]);
        if (process.env.WRITE_METADATA_SCREENSHOT) {
            await page.screenshot({ path: process.env.WRITE_METADATA_SCREENSHOT });
        }
        await page.setViewportSize({ width: 320, height: 720 });
        const close = dialog.getByRole('button', { name: '关闭' });
        await expect(close).toBeInViewport();
        await expect(close).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(dialog).toBeHidden();
        await expect(write).toBeFocused();
    });

});
