import { expect, test } from '@playwright/test';

const mockApiUrl = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const bookPath = '/book/1';

test('updates the sidebar count when the last public book is made private and public again', async ({ page, request }) => {
    const reset = await request.post(`${mockApiUrl}/_test/reset`, { data: { installed: true } });
    expect(reset.ok()).toBe(true);

    let scope = 'public';
    await page.route('**/api/user/info', async (route) => {
        const response = await route.fetch();
        const data = await response.json();
        data.sys.books = scope === 'public' ? 1 : 0;
        await route.fulfill({ response, json: data });
    });
    await page.route(`**/api${bookPath}`, async (route) => {
        const response = await route.fetch();
        const data = await response.json();
        data.book.scope = scope;
        await route.fulfill({ response, json: data });
    });
    await page.route(`**/api${bookPath}/setscope`, async (route) => {
        expect(route.request().method()).toBe('POST');
        scope = scope === 'public' ? 'private' : 'public';
        await route.fulfill({ json: { err: 'ok', msg: '更新成功' } });
    });

    await page.goto(bookPath);
    const documentLoad = await page.evaluate(() => performance.timeOrigin);
    const manage = page.getByTestId('book-action-manage');
    const help = page.getByRole('button', { name: '打开帮助与关于菜单' });
    const bookCount = page.getByTestId('sidebar-help-books');
    const privateChip = page.getByTestId('private-scope-chip');

    const expectBookCount = async (count: number) => {
        await help.click();
        await expect(bookCount).toBeVisible();
        await expect(bookCount).toHaveText(`公开书籍数 ${count}`);
        await page.keyboard.press('Escape');
        await expect(bookCount).toBeHidden();
    };

    await expectBookCount(1);

    await manage.click();
    await page.getByText('设为私有', { exact: true }).click();
    await expect(privateChip).toBeVisible();
    await expectBookCount(0);

    await manage.click();
    await page.getByText('设为公开', { exact: true }).click();
    await expect(privateChip).toBeHidden();
    await expectBookCount(1);

    await expect(page).toHaveURL(bookPath);
    expect(await page.evaluate(() => performance.timeOrigin)).toBe(documentLoad);
});
