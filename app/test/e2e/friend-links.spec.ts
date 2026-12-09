import { test, expect } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const legacyLinks = [
    { text: '图书馆', href: 'https://example.org/library' },
    { text: '书评', href: 'https://example.org/reviews' },
    { text: '出版社', href: 'https://example.org/publisher' },
];

test.describe('友情链接设置', () => {
    test.beforeEach(async ({ page }) => {
        await page.route('**/api/admin/upgrade', route =>
            route.fulfill({ json: { err: 'ok', status: { phase: 'idle' } } })
        );
    });

    test('保留已有友情链接顺序，并在保存后按新顺序展示', async ({ page, request }) => {
        const initialOrder = legacyLinks.map(link => link.text);
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, friendLinks: legacyLinks },
        });

        const sidebarLinks = page.locator('nav a[href^="https://example.org/"]');
        await page.goto('/', { waitUntil: 'domcontentloaded' });
        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(sidebarLinks).toHaveText(initialOrder);

        const section = page.locator('#sec-friendshipLinks');
        const rows = section.getByRole('group');
        const labels = rows.getByRole('textbox', { name: '名称' });
        const expectOrder = async (order: string[]) => {
            await expect(labels).toHaveCount(order.length);
            for (const [index, name] of order.entries()) {
                await expect(labels.nth(index)).toHaveValue(name);
            }
        };

        await page.goto('/admin/settings/general', { waitUntil: 'domcontentloaded' });
        await expect(page.locator('.loading-page')).toBeHidden();
        await expectOrder(initialOrder);
        await expect(rows.first().getByRole('button', { name: '上移' })).toBeDisabled();
        await expect(rows.last().getByRole('button', { name: '下移' })).toBeDisabled();

        const moveUp = rows.last().getByRole('button', { name: '上移' });
        await moveUp.press('Enter');
        await expectOrder(['图书馆', '出版社', '书评']);
        const publisherRow = section.getByRole('group', { name: '出版社' });
        await expect(publisherRow.getByRole('button', { name: '上移' })).toBeFocused();
        await publisherRow.getByRole('button', { name: '下移' }).click();
        await expectOrder(initialOrder);

        await rows.first().getByRole('button', { name: '下移' }).click();
        const newOrder = ['书评', '图书馆', '出版社'];
        await expectOrder(newOrder);

        const saved = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/settings') && response.request().method() === 'POST'
        );
        await page.getByRole('button', { name: '保存配置' }).click();
        const response = await saved;
        expect(await response.json()).toMatchObject({ err: 'ok' });
        expect(response.request().postDataJSON().FRIENDS).toEqual([legacyLinks[1], legacyLinks[0], legacyLinks[2]]);

        await page.reload({ waitUntil: 'domcontentloaded' });
        await expectOrder(newOrder);

        const desktopViewport = page.viewportSize()!;
        await page.setViewportSize({ width: 320, height: 720 });
        const middleRow = rows.nth(1);
        await middleRow.scrollIntoViewIfNeeded();
        await expect(middleRow.getByRole('button', { name: '上移' })).toBeInViewport();
        await expect(middleRow.getByRole('button', { name: '下移' })).toBeInViewport();
        await expect(middleRow.getByRole('button', { name: '删除友情链接' })).toBeInViewport();
        expect(await middleRow.evaluate(row => row.scrollWidth <= row.clientWidth)).toBe(true);
        await page.setViewportSize(desktopViewport);

        await page.goto('/', { waitUntil: 'domcontentloaded' });
        await page.reload({ waitUntil: 'domcontentloaded' });
        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(sidebarLinks).toHaveText(newOrder);
    });

    test('报告移动位置并在删除后保留键盘焦点', async ({ page, request }) => {
        const links = [...legacyLinks, { text: '读书会', href: 'https://example.org/club' }];
        const response = await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, friendLinks: links },
        });
        expect(response.ok()).toBe(true);

        await page.goto('/admin/settings/general', { waitUntil: 'domcontentloaded' });
        await expect(page.locator('.loading-page')).toBeHidden();
        const section = page.locator('#sec-friendshipLinks');
        const rows = section.getByRole('group');
        const row = (name: string) => section.getByRole('group', { name, exact: true });
        const deleteButton = (name: string) => row(name).getByRole('button', { name: '删除友情链接' });
        const moveDown = row('书评').getByRole('button', { name: '下移' });
        const status = section.getByRole('status');
        await expect(status).toBeEmpty();

        await moveDown.press('Enter');
        await expect(rows.nth(2)).toHaveAccessibleName('书评');
        await expect(moveDown).toBeFocused();
        await expect(status).toMatchAriaSnapshot(`
            - status: 已将「书评」移至第 3 项，共 4 项。
        `);

        await deleteButton('书评').press('Enter');
        await expect(row('书评')).toHaveCount(0);
        await expect(deleteButton('读书会')).toBeFocused();

        await page.keyboard.press('Enter');
        await expect(row('读书会')).toHaveCount(0);
        await expect(deleteButton('出版社')).toBeFocused();

        await page.keyboard.press('Enter');
        await expect(deleteButton('图书馆')).toBeFocused();
        await page.keyboard.press('Enter');
        await expect(rows).toHaveCount(0);
        await expect(section.getByRole('button', { name: '添加' })).toBeFocused();
    });
});
