import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const books = [
    { id: 101, title: '百年孤独', author: '加西亚·马尔克斯', img: '/get/cover/101.jpg', formats: ['EPUB'], comments: '<p>保留的简介</p>', can_merge: true },
    { id: 102, title: '百年孤独', author: '加西亚·马尔克斯', formats: ['PDF'], comments: '', can_merge: true },
];
const networkBook = { id: 103, title: '已保存的网络书', author: '测试作者', formats: ['TXT'], can_merge: false };

test.beforeEach(async ({ request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true, loggedIn: true } });
});

test('the local library keeps both eligible books selected after a format conflict', async ({ page, request }, info) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true, loggedIn: true, admin: false } });
    await page.setViewportSize({ width: 390, height: 844 });
    const otherReaderBook = { id: 104, title: '其他读者的书', author: '另一位作者', formats: ['TXT'], can_merge: false };
    const conflictingBooks = [books[0], { ...books[1], formats: ['EPUB', 'PDF'] }, networkBook, otherReaderBook];
    await page.route(/\/api\/library\?/, route => route.fulfill({
        contentType: 'application/x-ndjson',
        body: [{ err: 'ok', total: conflictingBooks.length }, ...conflictingBooks].map(book => JSON.stringify(book)).join('\n') + '\n',
    }));
    await page.route('**/api/book/merge', route => route.fulfill({
        json: { err: 'format.conflict', formats: ['EPUB'] },
    }));

    await page.goto('/library/local');
    await page.getByRole('button', { name: '选择图书' }).click();
    await expect(page.getByText(networkBook.title, { exact: true })).toBeVisible();
    await expect(page.getByText(otherReaderBook.title, { exact: true })).toBeVisible();
    await expect(page.getByRole('checkbox', { name: /编号 (103|104)/ })).toHaveCount(0);
    await page.getByRole('checkbox', { name: /编号 101/ }).press('Space');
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

test('the local library retries cleanup with the same request after a failed retry', async ({ page }, info) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route(/\/api\/library\?/, route => route.fulfill({
        contentType: 'application/x-ndjson',
        body: [{ err: 'ok', total: books.length }, ...books].map(book => JSON.stringify(book)).join('\n') + '\n',
    }));
    let attempts = 0;
    await page.route('**/api/book/merge', route => {
        attempts += 1;
        if (attempts === 2) return route.fulfill({ json: { err: 'internal' } });
        return route.fulfill({ json: { err: 'ok', book_id: 102, cleanup_pending: attempts === 1 } });
    });

    await page.goto('/library/local');
    await page.getByRole('button', { name: '选择图书' }).click();
    await page.getByRole('checkbox', { name: /编号 102/ }).check();
    await page.getByRole('checkbox', { name: /编号 101/ }).check();
    await page.getByRole('button', { name: '合并图书', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: '合并图书' });
    await dialog.getByTestId('merge-target-102').getByRole('radio').check();
    const initialRequest = page.waitForRequest('**/api/book/merge');
    await dialog.getByRole('button', { name: '合并所选图书' }).click();
    const original = await initialRequest;
    expect(original.postDataJSON()).toEqual({ idlist: [102, 101], target_id: 102 });

    const result = page.getByRole('dialog', { name: '图书已合并' });
    const retry = result.getByRole('button', { name: '重试收尾' });
    await expect(retry).toBeFocused();
    await expect(result.getByRole('status')).toContainText('回收站或暂存文件待整理');
    await expect(result.getByRole('link', { name: '查看保留的图书' })).toHaveAttribute('href', '/book/102');
    if (process.env.TALEBOOK_MERGE_SCREENSHOTS) {
        await page.screenshot({
            path: info.outputPath('book-merge-cleanup-mobile.png'),
            animations: 'disabled',
            style: '#nuxt-devtools-container { display: none }',
        });
    }
    await page.setViewportSize({ width: 320, height: 720 });
    const failedRequest = page.waitForRequest('**/api/book/merge');
    await retry.click();
    expect((await failedRequest).postData()).toBe(original.postData());
    await expect(result.getByRole('alert')).toContainText('暂时无法完成收尾，请重试');
    await expect(retry).toBeEnabled();

    const successfulRequest = page.waitForRequest('**/api/book/merge');
    await retry.click();
    expect((await successfulRequest).postData()).toBe(original.postData());
    await expect(retry).toHaveCount(0);
    await expect(result.getByRole('link', { name: '查看保留的图书' })).toBeFocused();
});

test('the admin table retries cleanup with the same request and reloads after a merge', async ({ page }, info) => {
    let merged = false;
    const adminBooks = [...books, networkBook];
    await page.route(/\/api\/admin\/book\/list\?/, route => route.fulfill({
        json: { err: 'ok', items: merged ? [books[0], networkBook] : adminBooks, total: merged ? 2 : adminBooks.length },
    }));
    await page.route('**/api/book/merge', route => {
        const cleanupPending = !merged;
        merged = true;
        return route.fulfill({ json: { err: 'ok', book_id: 101, formats: ['EPUB', 'PDF'], cleanup_pending: cleanupPending } });
    });

    await page.goto('/admin/books');
    const rows = page.locator('tbody tr');
    await rows.filter({ hasText: '101' }).getByRole('checkbox').check();
    await rows.filter({ hasText: '102' }).getByRole('checkbox').check();
    const mergeButton = page.getByRole('button', { name: /合并图书/ });
    await expect(mergeButton).toBeVisible();
    const networkCheckbox = rows.filter({ hasText: '103' }).getByRole('checkbox');
    await networkCheckbox.check();
    await expect(mergeButton).toHaveCount(0);
    await expect(page.getByRole('status').filter({ hasText: '取消选择已保存的网络书或仅索引图书后再合并' })).toBeVisible();
    await networkCheckbox.uncheck();
    await mergeButton.click();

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
    const original = await request;
    expect(original.postDataJSON()).toEqual({ idlist: [101, 102], target_id: 101 });
    const result = page.getByRole('dialog', { name: '图书已合并' });
    await expect(result.getByRole('link', { name: '查看保留的图书' })).toHaveAttribute('href', '/book/101');
    await expect(result.getByRole('status')).toContainText('回收站或暂存文件待整理');
    const retryRequest = page.waitForRequest('**/api/book/merge');
    const retry = result.getByRole('button', { name: '重试收尾' });
    await retry.click();
    expect((await retryRequest).postData()).toBe(original.postData());
    await expect(retry).toHaveCount(0);
    await result.getByRole('button', { name: '关闭' }).click();
    await expect(result).toBeHidden();
    await expect(rows.filter({ hasText: '102' })).toHaveCount(0);
});
