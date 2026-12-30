import { test, expect } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test.describe('Download Quota Admin UI', () => {
    test.beforeEach(async ({ request }) => {
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true }
        });
    });

    test('saves reader and guest download quota settings', async ({ page }) => {
        await page.goto('/admin/settings/general');
        await expect(page.locator('.loading-page')).toBeHidden({ timeout: 45000 });

        await page.locator('.settings-nav-item', { hasText: '下载配额' }).click();
        const section = page.locator('#sec-downloadQuota');
        await expect(section).toBeVisible();

        const readerToggle = section.getByRole('checkbox', { name: '启用读者每日下载配额' });
        const readerLimit = section.getByRole('spinbutton', { name: '读者每日下载上限（0 表示不限制）' });
        const guestToggle = section.getByRole('checkbox', { name: '启用访客每日下载配额' });
        const guestLimit = section.getByRole('spinbutton', { name: '访客每日下载上限（0 表示不限制）' });

        await expect(readerToggle).not.toBeChecked();
        await expect(readerLimit).toHaveValue('0');
        await expect(guestToggle).not.toBeChecked();
        await expect(guestLimit).toHaveValue('10');
        await expect(section.getByText('同一读者同一本书同一格式在 1 小时内的续传、分段和重试只计一次')).toBeVisible();
        await expect(section.getByText('IPv6 按 /64 网段归并')).toBeVisible();

        await readerToggle.check();
        await readerLimit.fill('5');
        await guestToggle.check();
        await guestLimit.fill('3');

        const saved = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/settings') && response.request().method() === 'POST'
        );
        await page.getByRole('button', { name: '保存配置' }).click();
        const response = await saved;
        expect(response.ok()).toBe(true);
        expect(await response.json()).toMatchObject({ err: 'ok' });
        expect(response.request().postDataJSON()).toMatchObject({
            ENABLE_DOWNLOAD_QUOTA: true,
            GLOBAL_DOWNLOAD_QUOTA: 5,
            ENABLE_GUEST_DOWNLOAD_QUOTA: true,
            GUEST_DOWNLOAD_QUOTA: 3,
        });

        await page.reload();
        await expect(page.locator('.loading-page')).toBeHidden({ timeout: 15000 });
        await expect(page.locator('#sec-downloadQuota').getByRole('checkbox', { name: '启用读者每日下载配额' })).toBeChecked();
        await expect(page.locator('#sec-downloadQuota').getByRole('spinbutton', { name: '读者每日下载上限（0 表示不限制）' })).toHaveValue('5');
        await expect(page.locator('#sec-downloadQuota').getByRole('checkbox', { name: '启用访客每日下载配额' })).toBeChecked();
        await expect(page.locator('#sec-downloadQuota').getByRole('spinbutton', { name: '访客每日下载上限（0 表示不限制）' })).toHaveValue('3');
    });

    test('shows per-reader quota usage and edits follow, unlimited and custom modes', async ({ page }) => {
        await page.goto('/admin/users');
        await expect(page.locator('.loading-page')).toBeHidden({ timeout: 45000 });

        const adminRow = page.locator('tbody tr', { hasText: 'admin@example.com' });
        const readerRow = page.locator('tbody tr', { hasText: 'demo@example.com' });

        await expect(adminRow.getByText('管理员不受限')).toBeVisible();
        await expect(readerRow.getByText('跟随全局（不限制）')).toBeVisible();
        await expect(readerRow.getByText('今日已用 2 次 · 不限制')).toBeVisible();

        await readerRow.getByRole('button', { name: '操作' }).click();
        await page.getByRole('listitem').filter({ hasText: '修改下载配额' }).click();
        const dialog = page.getByRole('dialog', { name: '修改「demo」的下载配额' });
        await expect(dialog).toBeVisible();
        await dialog.locator('.v-select').click();
        await page.getByRole('option', { name: '自定义次数' }).click();
        await dialog.getByRole('spinbutton', { name: '每日下载次数' }).fill('7');

        const customSaved = page.waitForRequest(request =>
            request.url().endsWith('/api/admin/users') &&
            request.method() === 'POST' &&
            request.postDataJSON()?.download_quota === 7
        );
        const customResponse = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/users') && response.request().method() === 'POST'
        );
        await dialog.getByRole('button', { name: '保存' }).click();
        await customSaved;
        expect(await (await customResponse).json()).toMatchObject({ err: 'ok' });
        await expect(dialog).toBeHidden();
        await expect(readerRow.getByText('每日 7 次')).toBeVisible();
        await expect(readerRow.getByText('今日已用 2 次 · 剩余 5 次')).toBeVisible();

        await readerRow.getByRole('button', { name: '操作' }).click();
        await page.getByRole('listitem').filter({ hasText: '修改下载配额' }).click();
        const unlimitedDialog = page.getByRole('dialog', { name: '修改「demo」的下载配额' });
        await unlimitedDialog.locator('.v-select').click();
        await page.getByRole('option', { name: '不限制', exact: true }).click();
        const unlimitedResponse = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/users') &&
            response.request().method() === 'POST' &&
            response.request().postDataJSON()?.download_quota === 0
        );
        await unlimitedDialog.getByRole('button', { name: '保存' }).click();
        expect(await (await unlimitedResponse).json()).toMatchObject({ err: 'ok' });
        await expect(unlimitedDialog).toBeHidden();
        await expect(readerRow.getByText('不限制', { exact: true })).toBeVisible();
        await expect(readerRow.getByText('今日已用 2 次 · 不限制')).toBeVisible();

        await readerRow.getByRole('button', { name: '操作' }).click();
        await page.getByRole('listitem').filter({ hasText: '修改下载配额' }).click();
        const followDialog = page.getByRole('dialog', { name: '修改「demo」的下载配额' });
        await followDialog.locator('.v-select').click();
        await page.getByRole('option', { name: '跟随全局' }).click();
        const followResponse = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/users') &&
            response.request().method() === 'POST' &&
            response.request().postDataJSON()?.download_quota === -1
        );
        await followDialog.getByRole('button', { name: '保存' }).click();
        expect(await (await followResponse).json()).toMatchObject({ err: 'ok' });
        await expect(followDialog).toBeHidden();
        await expect(readerRow.getByText('跟随全局（不限制）')).toBeVisible();
    });

    test('new user dialog sends selected custom download quota', async ({ page }) => {
        await page.goto('/admin/users');
        await expect(page.locator('.loading-page')).toBeHidden({ timeout: 45000 });

        await page.getByRole('button', { name: '添加用户' }).click();
        const dialog = page.getByRole('dialog', { name: '添加用户' });
        await dialog.getByRole('textbox', { name: '用户名' }).fill('quota_reader');
        await dialog.getByRole('textbox', { name: '密码' }).fill('password123');
        await dialog.getByRole('textbox', { name: '昵称' }).fill('配额读者');
        await dialog.getByRole('textbox', { name: '邮箱' }).fill('quota_reader@example.com');
        await dialog.locator('.v-select').click();
        await page.getByRole('option', { name: '自定义次数' }).click();
        await dialog.getByRole('spinbutton', { name: '每日下载次数' }).fill('4');

        const requestPromise = page.waitForRequest(request =>
            request.url().endsWith('/api/admin/users') && request.method() === 'POST'
        );
        await dialog.getByRole('button', { name: '确认' }).click();
        const payload = (await requestPromise).postDataJSON();
        expect(payload).toMatchObject({ username: 'quota_reader', download_quota: 4 });
        await expect(dialog).toBeHidden();
    });
});
