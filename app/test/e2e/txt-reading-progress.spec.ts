import { expect, test, type BrowserContext } from '@playwright/test';

const readerPath = '/book/2/readtxt';
const mockUrl = process.env.PLAYWRIGHT_MOCK_URL || 'http://127.0.0.1:8080';
const chapters = [
    { title: '第一章', start: 0, end: 100 },
    { title: '第二章', start: 100, end: 200 },
    { title: '第三章', start: 200, end: -1 },
];

async function mockTxtBook(context: BrowserContext, saved: Record<string, unknown> | null = {}, queued = false) {
    const state = { saved, writes: 0, chapterStarts: [] as number[] };
    await context.route('**/api/book/2', route => route.fulfill({ json: { err: 'ok', book: { files: [{ format: 'txt' }] } } }));
    await context.route('**/api/book/txt/init?*', route => {
        const firstRequest = new URL(route.request().url()).searchParams.get('test') === '0';
        return route.fulfill({ json: queued && firstRequest
            ? { err: 'ok', msg: '已加入队列', data: { wait: 0, que: 0, name: '纯文本测试' } }
            : { err: 'ok', msg: '已解析', data: { name: '纯文本测试', content: chapters } },
        });
    });
    await context.route('**/api/read/txt?*', route => {
        const start = Number(new URL(route.request().url()).searchParams.get('start'));
        state.chapterStarts.push(start);
        return route.fulfill({ json: { err: 'ok', content: `正文 ${start}` } });
    });
    await context.route('**/api/book/2/progress', route => {
        if (route.request().method() === 'POST') {
            state.saved = route.request().postDataJSON().progress;
            state.writes++;
        }
        return route.fulfill({ json: state.saved === null
            ? { err: 'user.need_login' }
            : { err: 'ok', progress: state.saved },
        });
    });
    return state;
}

test.beforeEach(async ({ request }) => {
    await request.post(`${mockUrl}/_test/reset`, { data: { installed: true, loggedIn: true } });
});

test('saves the loaded TXT chapter and restores it after closing the tab', async ({ context, page }) => {
    const state = await mockTxtBook(context);
    await page.goto(readerPath);
    await expect(page.locator('.novel-content')).toContainText('第一章');
    await page.getByRole('button', { name: '下一章' }).click();
    await expect(page.locator('.novel-content')).toContainText('第二章');
    await expect.poll(() => state.saved).toEqual({ kind: 'txt', chapter_start: 100 });
    await page.close();

    const reopened = await context.newPage();
    await reopened.goto(readerPath);
    await expect(reopened.locator('.novel-content')).toContainText('第二章');
    await reopened.screenshot({ path: test.info().outputPath('txt-resumed.png'), fullPage: true });
    expect(state.chapterStarts).toEqual([0, 100, 100]);
    expect(state.writes).toBe(1);

    await reopened.getByRole('button', { name: '上一章' }).click();
    await expect.poll(() => state.saved).toEqual({ kind: 'txt', chapter_start: 0 });
});

test('restores the saved chapter when TXT preparation completes in the background', async ({ context, page }) => {
    const state = await mockTxtBook(context, { kind: 'txt', chapter_start: 200 }, true);
    await page.clock.install();
    await page.goto(readerPath);
    await expect(page.locator('.prepare-card')).toContainText('仍在准备目录');
    await page.clock.runFor(5000);
    await expect(page.locator('.novel-content')).toContainText('第三章');
    expect(state.chapterStarts).toEqual([200]);
    expect(state.writes).toBe(0);
});

test('falls back to the first chapter and skips saving a failed chapter load', async ({ context, page }) => {
    const state = await mockTxtBook(context, { kind: 'txt', chapter_start: 999 });
    await page.route('**/api/read/txt?*start=100*', route => route.fulfill({ json: { err: 'error', msg: '正文不可用' } }));
    await page.goto(readerPath);
    await expect(page.locator('.novel-content')).toContainText('第一章');
    await page.getByRole('button', { name: '下一章' }).click();
    await expect(page.locator('.novel-content')).toContainText('正文不可用');
    expect(state.writes).toBe(0);
});

test('can read as a guest without opening a login prompt for progress', async ({ context, page, request }) => {
    await request.post(`${mockUrl}/_test/reset`, { data: { installed: true, loggedIn: false } });
    const state = await mockTxtBook(context, null);
    await page.goto(readerPath);
    await expect(page.locator('.novel-content')).toContainText('第一章');
    await page.getByRole('button', { name: '下一章' }).click();
    await expect(page.locator('.novel-content')).toContainText('第二章');
    await expect(page.locator('.login-prompt')).toBeHidden();
    expect(state.writes).toBe(0);
});

test('keeps existing EPUB progress and redirects a legacy TXT link to the EPUB reader', async ({ context, page }) => {
    const epubProgress = { cfi: 'epubcfi(/6/4!/4/2/1:0)', percentage: 40 };
    const state = await mockTxtBook(context, epubProgress);
    await page.goto(readerPath);
    await expect(page.locator('.novel-content')).toContainText('第一章');
    await page.getByRole('button', { name: '下一章' }).click();
    await expect(page.locator('.novel-content')).toContainText('第二章');
    expect(state.writes).toBe(0);

    await page.route('**/api/book/2', route => route.fulfill({ json: { err: 'ok', book: { files: [{ format: 'txt' }, { format: 'epub' }] } } }));
    await page.route('**/read/2', route => route.fulfill({ body: 'EPUB reader host', contentType: 'text/html' }));
    await page.reload();
    await expect(page).toHaveURL(/\/read\/2$/);
    await expect(page.locator('body')).toHaveText('EPUB reader host');
    expect(state.chapterStarts).toEqual([0, 100]);
    expect(state.saved).toEqual(epubProgress);
});
