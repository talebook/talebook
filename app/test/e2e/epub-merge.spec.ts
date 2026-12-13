import { expect, test } from '@playwright/test';

const books = [
    { id: 1, title: '第一卷', authors: ['作者'], formats: ['EPUB'] },
    { id: 2, title: '第二卷', authors: ['作者'], formats: ['EPUB'] },
    { id: 3, title: '纯文本', authors: ['作者'], formats: ['TXT'] },
];

test('previews the reordered EPUBs and retries a failed save', async ({ page, request }, testInfo) => {
    const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
    await page.setViewportSize({ width: 320, height: 840 });
    await page.route('**/api/plugins/tools/books?*', async route => {
        const id = new URL(route.request().url()).searchParams.get('book_id');
        await route.fulfill({ json: { err: 'ok', books: id ? books.filter(book => book.id === Number(id)) : books } });
    });
    const exec = '**/api/plugins/talebook.tool.epub-merge/exec/tool.';
    await page.route(exec + 'describe', route => route.fulfill({ json: { err: 'ok', options: { default_title_suffix: '（合并版）' } } }));
    await page.route(exec + 'preview', async route => {
        const { book_ids: ids } = route.request().postDataJSON();
        const ordered = ids.map((id: number) => {
            const book = books.find(item => item.id === id)!;
            return { ...book, chapters: [{ title: book.title + '的开篇', children: [] }] };
        });
        await route.fulfill({ json: { err: 'ok', title: ordered[0].title + '（合并版）', books: ordered } });
    });
    let runs = 0;
    await page.route(exec + 'run', async route => {
        runs++;
        expect(route.request().postDataJSON()).toEqual({ book_ids: [2, 1], params: { title: '' } });
        await route.fulfill({
            json: runs === 1 ? { err: 'booktools.failed', msg: '暂时无法入库，请重试' } : { err: 'ok', book_id: 42 },
        });
    });

    await page.goto('/plugins/epub-merge?book_id=1');
    const mergedOrder = page.getByRole('list', { name: '合并顺序' });
    const preview = page.getByRole('button', { name: '预览', exact: true });
    const save = page.getByRole('button', { name: '另存为新书' });
    const select = page.getByRole('combobox', { name: '选择书籍' });
    await expect(mergedOrder.getByText('第一卷', { exact: true })).toBeVisible({ timeout: 15000 });
    await expect(preview).toBeDisabled();
    await select.fill('第二卷');
    await expect(page.getByRole('option', { name: /纯文本/ })).toHaveCount(0);
    await page.getByRole('option', { name: /第二卷/ }).click();
    await page.getByRole('button', { name: '加入合并' }).click();
    await preview.click();
    await expect(page.getByText('已预览《第一卷（合并版）》')).toBeVisible();
    await expect(save).toBeEnabled();

    await mergedOrder.getByRole('button', { name: '上移《第二卷》' }).click();
    await expect(mergedOrder.getByRole('button', { name: '下移《第二卷》' })).toBeFocused();
    await expect(save).toBeDisabled();
    await preview.click();
    await expect(page.getByText('已预览《第二卷（合并版）》')).toBeVisible();
    await mergedOrder.locator('summary').first().click();
    await expect(mergedOrder.getByText('第二卷的开篇')).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
    await page.screenshot({ path: testInfo.outputPath('epub-merge-preview.png'), fullPage: true });

    await save.click();
    await expect(page.getByText('暂时无法入库，请重试')).toBeVisible();
    await expect(save).toBeEnabled();
    await save.click();
    await expect(page.getByRole('link', { name: '查看新书' })).toHaveAttribute('href', '/book/42');
    await expect(save).toBeDisabled();
});
