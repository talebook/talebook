import { test, expect } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test.describe('Admin Users - View Permission', () => {
    test.beforeEach(async ({ request }) => {
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true }
        });
    });

    test('shows the browse permission in the add-user dialog', async ({ page }) => {
        const usersPromise = page.waitForResponse(resp => resp.url().includes('/api/admin/users'));
        await page.goto('/admin/users');
        await usersPromise;
        await expect(page.locator('.loading-page')).toBeHidden();

        await page.getByRole('button', { name: '添加用户' }).click();
        const dialog = page.getByRole('dialog');
        await expect(dialog.getByText('浏览', { exact: true })).toBeVisible();
        await dialog.getByRole('button', { name: '取消' }).click();
    });

    test('disables the browse permission with uppercase V', async ({ page }) => {
        const usersPromise = page.waitForResponse(resp => resp.url().includes('/api/admin/users'));
        await page.goto('/admin/users');
        await usersPromise;
        await expect(page.locator('.loading-page')).toBeHidden();

        let permissionPayload = null;
        await page.route('**/api/admin/users', async (route, request) => {
            if (request.method() === 'POST') {
                permissionPayload = request.postDataJSON();
                await route.fulfill({
                    status: 200,
                    contentType: 'application/json',
                    body: JSON.stringify({ err: 'ok', msg: 'ok' }),
                });
                return;
            }
            await route.continue();
        });

        const adminRow = page.locator('tbody tr', { hasText: 'admin@example.com' });
        await adminRow.getByRole('button', { name: '操作' }).click();
        const browseItem = page.locator('.v-overlay-container .v-list-item', { hasText: '浏览' });
        await expect(browseItem).toBeVisible();
        await browseItem.getByRole('button', { name: '关闭' }).click();
        await expect.poll(() => permissionPayload).toEqual({ id: 1, permission: 'V' });
    });
});
