import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const books = [
    { id: 101, title: '百年孤独', author: '加西亚·马尔克斯', img: '/get/cover/101.jpg', formats: ['EPUB'], comments: '<p>保留的简介</p>' },
    { id: 102, title: '百年孤独', author: '加西亚·马尔克斯', formats: ['PDF'], comments: '' },
];

test.beforeEach(async ({ request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true, loggedIn: true } });
});

test('the local library keeps both books selected when the server reports a format conflict', async ({ page }, info) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const conflictingBooks = [books[0], { ...books[1], formats: ['EPUB', 'PDF'] }];
    await page.route(/\/api\/library\?/, route => route.fulfill({
        contentType: 'application/x-ndjson',
        body: [{ err: 'ok', total: conflictingBooks.length }, ...conflictingBooks].map(book => JSON.stringify(book)).join('\n') + '\n',
    }));
    await page.route('**/api/book/merge', route => route.fulfill({
        json: { err: 'format.conflict', formats: ['EPUB'] },
    }));

    await page.goto('/library/local');
    await page.getByRole('button', { name: '选择图书' }).click();
    await page.getByRole('checkbox', { name: /编号 101/ }).check();
    const openMerge = page.getByRole('button', { name: '合并图书', exact: true });
    await expect(openMerge).toBeDisabled();
    await page.getByRole('checkbox', { name: /编号 102/ }).check();
    await openMerge.click();

    const dialog = page.getByRole('dialog', { name: '合并图书' });
    const confirm = dialog.getByRole('button', { name: '合并所选图书' });
    await expect(confirm).toBeDisabled();
    await expect(dialog.getByText('保留的简介')).toBeVisible();
    await dialog.getByTestId('merge-target-101').getByRole('radio').check();
    await confirm.click();
    await expect(dialog.getByRole('alert')).toContainText('EPUB');
    if (process.env.TALEBOOK_MERGE_SCREENSHOTS) {
        await page.screenshot({
            path: info.outputPath('book-merge-library-mobile.png'),
            animations: 'disabled',
            style: '#nuxt-devtools-container { display: none }',
        });
    }
    await page.setViewportSize({ width: 320, height: 720 });
    const cancel = dialog.getByRole('button', { name: '取消' });
    await expect(cancel).toBeInViewport();
    await cancel.click();
    await expect(openMerge).toBeFocused();
    await expect(page.getByRole('checkbox', { name: /编号 101/ })).toBeChecked();
    await expect(page.getByRole('checkbox', { name: /编号 102/ })).toBeChecked();
});

test('the admin table submits the selected metadata source and reloads after a merge', async ({ page }, info) => {
    let merged = false;
    await page.route(/\/api\/admin\/book\/list\?/, route => route.fulfill({
        json: { err: 'ok', items: merged ? [books[0]] : books, total: merged ? 1 : books.length },
    }));
    await page.route('**/api/book/merge', route => {
        merged = true;
        return route.fulfill({ json: { err: 'ok', book_id: 101, formats: ['EPUB', 'PDF'] } });
    });

    await page.goto('/admin/books');
    const rows = page.locator('tbody tr');
    await rows.filter({ hasText: '101' }).getByRole('checkbox').check();
    await rows.filter({ hasText: '102' }).getByRole('checkbox').check();
    await page.getByRole('button', { name: /合并图书/ }).click();

    const dialog = page.getByRole('dialog', { name: '合并图书' });
    await dialog.getByTestId('merge-target-101').getByRole('radio').check();
    if (process.env.TALEBOOK_MERGE_SCREENSHOTS) {
        await page.screenshot({
            path: info.outputPath('book-merge-admin-desktop.png'),
            animations: 'disabled',
            style: '#nuxt-devtools-container { display: none }',
        });
    }
    const request = page.waitForRequest('**/api/book/merge');
    await dialog.getByRole('button', { name: '合并所选图书' }).click();
    expect((await request).postDataJSON()).toEqual({ idlist: [101, 102], target_id: 101 });
    const result = page.getByRole('dialog', { name: '图书已合并' });
    await expect(result.getByRole('link', { name: '查看保留的图书' })).toHaveAttribute('href', '/book/101');
    await result.getByRole('button', { name: '关闭' }).click();
    await expect(result).toBeHidden();
    await expect(rows.filter({ hasText: '102' })).toHaveCount(0);
});
