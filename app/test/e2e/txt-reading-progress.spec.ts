import { expect, test, type BrowserContext } from '@playwright/test';

const readerPath = '/book/2/readtxt';
const mockUrl = process.env.PLAYWRIGHT_MOCK_URL || 'http://127.0.0.1:8080';
const progressRoute = '**/api/book/2/progress*';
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
    await context.route(progressRoute, route => {
        if (route.request().method() === 'POST') {
            const { progress } = route.request().postDataJSON();
            if (progress.revision > Number(state.saved?.revision ?? 0)) state.saved = progress;
            state.writes++;
        }
        return route.fulfill({ json: state.saved === null
            ? { err: 'user.need_login' }
            : { err: 'ok', progress: state.saved, txt_scope: 'test-reader-book-2' },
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
    await expect.poll(() => state.saved).toMatchObject({ kind: 'txt', chapter_start: 100 });
    await page.close();

    const reopened = await context.newPage();
    await reopened.goto(readerPath);
    await expect(reopened.locator('.novel-content')).toContainText('第二章');
    await reopened.screenshot({ path: test.info().outputPath('txt-resumed.png'), fullPage: true });
    expect(state.chapterStarts).toEqual([0, 100, 100]);
    expect(state.writes).toBe(1);

    await reopened.getByRole('button', { name: '上一章' }).click();
    await expect.poll(() => state.saved).toMatchObject({ kind: 'txt', chapter_start: 0 });
});

test('keeps the latest chapter when the tab closes with an older save pending', async ({ context, page }) => {
    const state = await mockTxtBook(context);
    let releaseOlder!: () => void;
    let releaseLatest!: () => void;
    const older = new Promise<void>(resolve => { releaseOlder = resolve; });
    const latest = new Promise<void>(resolve => { releaseLatest = resolve; });
    const submitted: Array<{ chapter_start: number; revision: number }> = [];
    let olderProcessed = false;
    await context.route(progressRoute, async route => {
        if (route.request().method() !== 'POST') return route.fallback();
        const { progress } = route.request().postDataJSON();
        submitted.push(progress);
        const isOlder = progress.chapter_start === 100;
        await (isOlder ? older : latest);
        if (progress.revision > Number(state.saved?.revision ?? 0)) state.saved = progress;
        if (isOlder) olderProcessed = true;
        await route.fulfill({ json: { err: 'ok', progress: state.saved } }).catch(() => {});
    });

    try {
        await page.goto(readerPath);
        await expect(page.locator('.novel-content')).toContainText('第一章');
        await page.getByRole('button', { name: '下一章' }).click();
        await expect(page.locator('.novel-content')).toContainText('第二章');
        await expect.poll(() => submitted.map(item => item.chapter_start)).toEqual([100]);

        await page.getByRole('button', { name: '下一章' }).click();
        await expect(page.locator('.novel-content')).toContainText('第三章');
        await page.close();
        await expect.poll(() => submitted.map(item => item.chapter_start)).toEqual([100, 200]);
        expect(submitted[1].revision).toBeGreaterThan(submitted[0].revision);

        const reopened = await context.newPage();
        await reopened.goto(readerPath);
        await expect(reopened.locator('.novel-content')).toContainText('第三章');
        expect(state.saved).toEqual({});
        await expect.poll(() => submitted).toEqual([submitted[0], submitted[1], submitted[1]]);
        releaseLatest();
        await expect.poll(() => state.saved).toEqual(submitted[1]);
        releaseOlder();
        await expect.poll(() => olderProcessed).toBe(true);
        expect(state.saved).toEqual(submitted[1]);
    } finally {
        releaseLatest();
        releaseOlder();
    }
});

test('shares acknowledged TXT revisions across two tabs and restores the second tab’s chapter', async ({ context, page }) => {
    const state = await mockTxtBook(context, { kind: 'txt', chapter_start: 0, revision: 7 });
    const secondTab = await context.newPage();
    await Promise.all([page.goto(readerPath), secondTab.goto(readerPath)]);
    await expect(page.locator('.novel-content')).toContainText('第一章');
    await expect(secondTab.locator('.novel-content')).toContainText('第一章');

    const acknowledged = page.waitForResponse(response => response.url().endsWith('/progress')
        && response.request().method() === 'POST');
    await page.getByRole('button', { name: '下一章' }).click();
    expect(await (await acknowledged).json()).toMatchObject({ progress: { chapter_start: 100, revision: 8 } });
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => resolve(null))));

    await secondTab.locator('.v-navigation-drawer').getByText('第三章', { exact: true }).click();
    await expect(secondTab.locator('.novel-content')).toContainText('第三章');
    await secondTab.close();

    const reopened = await context.newPage();
    await reopened.goto(readerPath);
    await expect(reopened.locator('.novel-content')).toContainText('第三章');
    await expect.poll(() => state.saved).toMatchObject({ chapter_start: 200, revision: 9 });
});

test('retries the latest TXT write when the server returns a different write at the same revision', async ({ context, page }) => {
    const state = await mockTxtBook(context, { kind: 'txt', chapter_start: 0, revision: 7 });
    const submitted: Array<{ chapter_start: number; revision: number; write_id?: string }> = [];
    await context.route(progressRoute, route => {
        if (route.request().method() !== 'POST') return route.fallback();
        const { progress } = route.request().postDataJSON();
        submitted.push(progress);
        if (submitted.length > 1) return route.fallback();
        state.saved = { kind: 'txt', chapter_start: 100, revision: 8, write_id: 'other-tab' };
        return route.fulfill({ json: { err: 'ok', progress: state.saved } });
    });

    await page.goto(readerPath);
    await expect(page.locator('.novel-content')).toContainText('第一章');
    await page.locator('.v-navigation-drawer').getByText('第三章', { exact: true }).click();
    await expect(page.locator('.novel-content')).toContainText('第三章');
    await expect.poll(() => state.saved).toMatchObject({ chapter_start: 200, revision: 9 });
    expect(submitted).toHaveLength(2);
    expect(submitted[0].write_id).toBeTruthy();
    expect(submitted[1]).toEqual({ ...submitted[0], revision: 9 });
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

for (const [format, saved] of [
    ['TXT', { kind: 'txt', chapter_start: 200, revision: 7 }],
    ['EPUB', { cfi: 'epubcfi(/6/4!/4/2/1:0)', percentage: 40 }],
] as const) {
    test(`rechecks ${format} progress on the next chapter when the initial progress read times out`, async ({ context, page }) => {
        const state = await mockTxtBook(context, saved);
        let releaseFirst!: () => void;
        const firstRead = new Promise<void>(resolve => { releaseFirst = resolve; });
        let reads = 0;
        await page.route(progressRoute, async route => {
            if (route.request().method() !== 'GET' || ++reads > 1) return route.fallback();
            await firstRead;
            await route.abort().catch(() => {});
        });

        try {
            await page.clock.install();
            await page.goto(readerPath);
            await expect.poll(() => reads).toBe(1);
            await page.clock.runFor(3100);
            await expect(page.locator('.novel-content')).toContainText('第一章');
            releaseFirst();

            const recovered = page.waitForResponse(response => response.url().includes('/progress?format=txt')
                && response.request().method() === 'GET');
            await page.getByRole('button', { name: '下一章' }).click();
            await expect(page.locator('.novel-content')).toContainText('第二章');
            await expect.poll(() => reads).toBe(2);
            await recovered;

            if (format === 'TXT') {
                await expect.poll(() => state.saved).toMatchObject({ kind: 'txt', chapter_start: 100, revision: 8 });
                await page.reload();
                await expect(page.locator('.novel-content')).toContainText('第二章');
            } else {
                await page.reload();
                await expect(page.locator('.novel-content')).toContainText('第一章');
                expect(state.saved).toEqual(saved);
                expect(state.writes).toBe(0);
            }
        } finally {
            releaseFirst();
        }
    });
}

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
