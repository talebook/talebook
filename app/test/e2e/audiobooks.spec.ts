import { expect, test, type Locator, type Page } from '@playwright/test';

async function gotoWithColdStartRetry(page: Page, url: string, ready: () => Locator) {
    await page.goto(url);
    try {
        await expect(ready()).toBeVisible({ timeout: 45_000 });
    } catch {
        await page.reload({ waitUntil: 'networkidle' });
        await expect(ready()).toBeVisible({ timeout: 45_000 });
    }
}

test.describe('Audiobook production and playback', () => {
    test.beforeEach(async ({ request, page }) => {
        page.on('response', (response) => {
            if (response.status() >= 400) console.info(`[browser-response] ${response.status()} ${response.url()}`);
        });
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        const response = await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true },
        });
        expect(response.ok()).toBeTruthy();
    });

    test('opens the library tab from old links and places the studio directly below the library', async ({ page }) => {
        test.setTimeout(120_000);
        await gotoWithColdStartRetry(page, '/audios?q=1', () => page.getByTestId('audiobook-beta'));
        await expect(page).toHaveURL('/library/audios?q=1');
        await expect(page.getByRole('tab', { name: '有声书', selected: true })).toBeVisible();
        const nav = page.getByRole('navigation');
        await expect(nav.locator('a[href="/audios"]')).toHaveCount(0);
        const links = await nav.locator('a').evaluateAll(items => items.map(item => item.getAttribute('href')));
        expect(links.indexOf('/library/local')).toBeGreaterThanOrEqual(0);
        expect(links[links.indexOf('/library/local') + 1]).toBe('/audio-studio');
        await expect(page.getByTestId('audiobook-beta')).toHaveText('Beta');
        await expect(page.getByTestId('create-audiobook-entry')).toHaveCount(0);
        await expect(page.getByTestId('create-audiobook-empty')).toHaveAttribute('href', '/audio-studio?create=1');

        await page.goto('/book/1/audios');
        await expect(page.getByTestId('audiobook-beta')).toHaveText('Beta');

        await page.goto('/audio-jobs');
        await expect(page).toHaveURL('/audio-studio');
        await expect(page.getByRole('heading', { name: '有声书工作室' })).toBeVisible();
        await expect(page.getByRole('button', { name: '创建新项目' })).toBeVisible();
        await expect(page.getByText('执行记录')).toHaveCount(0);
        await expect(page.locator('iframe.studio-document')).toHaveCount(0);
        const studio = page.getByRole('navigation').getByRole('link', { name: '有声书工作室', exact: true });
        await expect(studio).toHaveAttribute('href', '/audio-studio');
        await expect(page.getByRole('banner').filter({ has: page.getByRole('combobox') })).toBeVisible();
        await page.getByRole('navigation').getByRole('link', { name: '首页', exact: true }).click({ trial: true });
    });

    test('saves the studio switch in user settings and keeps administrator access', async ({ page }) => {
        await page.goto('/admin/settings/general');
        const access = page.getByRole('checkbox', { name: /允许普通用户使用有声书工作室/ });
        await expect(access).toBeChecked();
        await access.uncheck();
        const saved = page.waitForResponse(response => response.url().includes('/admin/settings') && response.request().method() === 'POST');
        await page.getByRole('button', { name: '保存配置' }).click();
        expect((await saved).request().postDataJSON().ALLOW_AUDIOBOOK_STUDIO).toBe(false);
        await page.reload();
        await expect(access).not.toBeChecked();
        await expect(page.getByRole('navigation').locator('a[href="/audio-studio"]')).toBeVisible();
    });

    test('respects the user setting on links and direct requests without closing the listening library', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        const reset = (options: object) => request.post(`${mockApi}/_test/reset`, { data: { audiobookPublished: true, ...options } });
        await reset({ admin: false });
        await page.goto('/library/audios');
        await expect(page.getByTestId('create-audiobook-entry')).toBeVisible();
        const studio = page.getByRole('navigation').locator('a[href="/audio-studio"]');
        await studio.click();
        await expect(page.getByRole('heading', { name: '有声书工作室' })).toBeVisible();

        for (const options of [{ admin: false, allowAudioStudio: false }, { loggedIn: false }]) {
            await reset(options);
            await page.goto('/audio-studio/1?create=1');
            await expect(page).toHaveURL('/library/audios');
            await expect(studio).toHaveCount(0);
            await expect(page.getByTestId('create-audiobook-entry')).toHaveCount(0);
            await expect(page.locator('a[href^="/audio/"]').first()).toBeVisible();
            await page.goto('/book/1/audios');
            await expect(page.getByTestId('play-audiobook')).toBeVisible();
            await expect(page.getByTestId('generate-audiobook')).toHaveCount(0);
        }
        await reset({ allowAudioStudio: false });
        await page.goto('/audio-studio');
        await expect(page.getByRole('button', { name: '创建新项目' })).toBeVisible();
    });

    test('switches the chapters and title between two live performances of one book', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/_test/reset`, {
            data: { admin: false, audiobookPublished: true, secondPerformance: true },
        });
        await page.goto('/book/1/audios');
        await expect(page.locator('.edition-select')).toBeVisible();
        await page.locator('.edition-select .v-field').click();
        await page.getByRole('option', { name: /第二种演绎/ }).click();
        await expect(page.locator('.chapter-list')).toContainText('多人版开篇');
        await expect(page.getByRole('heading', { name: '百年孤独 · 多人版' })).toBeVisible();
        await page.goto('/book/1/audios?edition=989');
        await expect(page.locator('.chapter-list')).toContainText('多人版开篇');
    });

    test('opens the same project wizard from the original book and from a bookmark', async ({ page }) => {
        await page.goto('/audios/create?book=1');
        await expect(page).toHaveURL('/audio-studio/1?create=1');
        const wizard = page.frameLocator('iframe.studio-document');
        await expect(wizard.locator('.source-book')).toContainText('百年孤独');
        await expect(wizard.getByRole('radio', { name: /高级制作/ })).toBeChecked();
        const nav = wizard.locator('.wizard-nav');
        await page.setViewportSize({ width: 1024, height: 900 });
        const top = () => nav.evaluate(node => node.getBoundingClientRect().top);
        const tall = await top();
        await page.setViewportSize({ width: 1024, height: 600 });
        await expect.poll(top).toBeLessThan(tall);
        await wizard.getByRole('radio', { name: /快速制作/ }).check();
        await expect(wizard.getByRole('button', { name: /开始生成/ })).toBeVisible();
        await nav.getByRole('button', { name: '关闭' }).click();
        await expect(page).toHaveURL('/book/1');
    });

    test('excludes comics from every audiobook creation entry', async ({ page, request }) => {
        test.setTimeout(120_000);
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

        await page.goto('/book/14');
        await expect(page.getByTestId('open-audiobook')).toHaveCount(0);

        await page.goto('/audio-studio?create=1');
        await expect(page.getByTestId('select-audiobook-book-1')).toBeVisible();
        await expect(page.getByTestId('select-audiobook-book-14')).toHaveCount(0);
        const response = await request.post(`${mockApi}/api/book/14/audio-jobs`, {
            data: { mode: 'quick', engine: 'edgetts' },
        });
        expect((await response.json()).err).toBe('media_type.not_supported');
    });

    test('guides unsupported formats to EPUB conversion before creation', async ({ page }) => {
        await page.goto('/audios/create?book=3');
        const wizard = page.frameLocator('iframe.studio-document');
        await expect(wizard.locator('.source-book')).toContainText('安徒生童话');
        await expect(wizard.getByRole('radio')).toHaveCount(0);
        await expect(wizard.locator('.wizard-nav > .back:first-child')).toHaveText('书籍详情');
        await wizard.locator('.wizard-foot').getByRole('button', { name: /转换为 EPUB/ }).click();
        await expect(page).toHaveURL('/book/3?convert=epub');
    });

    test('routes active jobs instead of creating duplicates', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        const created = await request.post(`${mockApi}/api/book/1/audio-jobs`, {
            data: { mode: 'advanced', engine: 'edgetts', speed: 'x1.0' },
        });
        expect(created.ok()).toBeTruthy();
        expect((await created.json()).err).toBe('ok');

        await page.goto('/book/1/audios');
        await expect(page.getByTestId('view-active-audio-job')).toHaveAttribute('href', '/audio-job/1');
        await expect(page.getByTestId('generate-audiobook')).toHaveCount(0);
        await page.goto('/book/1/audios?create=1');
        await expect(page).toHaveURL('/audio-job/1');
        await expect(page.locator('[data-job-id="1"]')).toBeVisible();
    });

    test('shows the real book and expands every generation step', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        const created = await request.post(`${mockApi}/api/book/1/audio-jobs`, {
            data: { mode: 'quick', engine: 'edgetts', speed: 'x1.0' },
        });
        expect(created.ok()).toBeTruthy();

        await page.goto('/audio-jobs');
        await page.locator('a[href="/audio-studio/legacy/1"]').click();
        const card = page.locator('[data-job-id="1"]');
        const bookLink = page.getByRole('link', { name: '打开《百年孤独》的有声书页面' });
        await expect(card).toBeVisible({ timeout: 15_000 });
        await expect(page.locator('.upload-btn')).toHaveCount(0);
        await expect(bookLink).toHaveAttribute('href', '/book/1/audios', { timeout: 15_000 });
        await expect(bookLink).toContainText('加西亚·马尔克斯');
        await expect(bookLink.locator('img')).toHaveAttribute('src', /thumb_60x80\/1\.jpg/);
        await expect(card.getByTestId('job-plan-toggle-1')).toContainText(/正在逐章合成音频|生成完成/);

        await page.getByTestId('job-plan-toggle-1').click();
        const plan = page.getByTestId('job-plan-1');
        await expect(plan).toBeVisible();
        await expect(plan).toContainText('检查书籍与脚本');
        await expect(plan).toContainText('审查角色与对白');
        await expect(plan).toContainText('逐章生成音频');
        await expect(plan).toContainText('整理与校验产物');
        await expect(plan).toContainText('完成有声版本');
        await expect(plan).toContainText('第一章 雾中的来客');
        await expect(plan).toContainText('第二章 灯塔来信');
        await expect(plan).toContainText('分段');

        await page.setViewportSize({ width: 390, height: 844 });
        await expect(plan).toBeVisible();
        await expect(plan.getByText('第一章 雾中的来客')).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
    });

    test('opens a project from book details and plays a completed legacy edition', async ({ page, request }) => {
        await page.goto('/book/1');
        await page.getByTestId('open-audiobook').click();
        await expect(page).toHaveURL('/book/1/audios');
        await expect(page.getByTestId('generate-audiobook')).toHaveAttribute('href', '/audio-studio/1?create=1');
        await page.getByTestId('generate-audiobook').click();
        await expect(page.frameLocator('iframe.studio-document').getByRole('heading', { name: '创建有声书' })).toBeVisible();

        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/api/book/1/audio-jobs`, { data: { mode: 'quick' } });
        await page.goto('/audio-job/1');
        await expect(page.getByText('已完成', { exact: true })).toBeVisible({ timeout: 10_000 });

        await page.getByRole('link', { name: '查看有声书' }).click();
        await expect(page.getByText('第一章 雾中的来客')).toBeVisible();
        await page.getByTestId('play-audiobook').click();
        await expect(page.getByTestId('audiobook-player')).toBeVisible();
        await expect(page.getByTestId('audiobook-player')).toContainText('第一章 雾中的来客');

        await page.goto('/audio-studio/legacy/1');
        await page.getByTestId('view-script-1').click();
        await expect(page.getByText('角色配音表')).toBeVisible();
        await expect(page.getByTestId('confirm-workspace')).toHaveCount(0);
        await expect.poll(async () => page.evaluate(() => Boolean(localStorage.getItem('talebook:audiobook-player:v1')))).toBe(true);

        await page.reload();
        await expect(page.getByTestId('audiobook-player')).toBeVisible();
        await expect(page.getByTestId('audiobook-player')).toContainText('第一章 雾中的来客');
    });

    test('deletes the entire audiobook while keeping the ebook', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, audiobookVersions: true },
        });
        await request.post(`${mockApi}/api/book/1/audio-jobs`, {
            data: { mode: 'quick', engine: 'edgetts', speed: 'x1.0' },
        });
        await page.goto('/book/1/audios');

        await page.getByTestId('play-audiobook').click();
        await expect(page.getByTestId('audiobook-player')).toBeVisible();
        await expect.poll(async () => page.evaluate(() => Boolean(localStorage.getItem('talebook:audiobook-player:v1')))).toBe(true);

        await page.getByTestId('delete-audiobook').click();
        const dialog = page.getByTestId('delete-audiobook-dialog');
        await expect(dialog).toContainText('所有有声版本、历史、处理任务、剧本、日志和收听记录都会永久删除');
        await expect(dialog).toContainText('本次操作不会删除原始电子书文件');
        await dialog.getByRole('button', { name: '取消' }).click();
        await expect(dialog).toHaveCount(0);
        await expect(page.locator('.chapter-list').getByText('第一章 雾中的来客')).toBeVisible();

        await page.setViewportSize({ width: 390, height: 844 });
        await page.getByTestId('delete-audiobook').click();
        await expect(dialog).toBeVisible();
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
        await page.getByTestId('confirm-delete-audiobook').click();

        await expect(dialog).toHaveCount(0);
        await expect(page.getByText('这本书还没有可收听版本')).toBeVisible();
        await expect(page.getByTestId('delete-audiobook')).toHaveCount(0);
        await expect(page.getByTestId('audiobook-player')).toHaveCount(0);
        await expect.poll(async () => page.evaluate(() => localStorage.getItem('talebook:audiobook-player:v1'))).toBeNull();
        const jobs = await request.get(`${mockApi}/api/audio-jobs`);
        expect((await jobs.json()).jobs).toEqual([]);
    });

    test('reviews the script of an existing advanced job from its bookmark', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/api/book/1/audio-jobs`, { data: { mode: 'advanced' } });
        await page.goto('/audio-job/1');

        await expect(page.getByTestId('generation-state')).toHaveText('等待脚本确认', { timeout: 10_000 });
        // The concrete job route parameter opens the review workspace as
        // soon as inspection finishes; no second click should be necessary.
        await expect(page.getByText('角色配音表')).toBeVisible();
        await expect(page.getByText('旁白', { exact: true }).first()).toBeVisible();
        await expect(page.getByTestId('script-normalization-report')).toContainText('章节 4 → 2');
        await expect(page.getByTestId('script-normalization-report')).toContainText('清理 8 个非内容块');
        expect(await page.getByTestId('script-normalization-report').evaluate(element => element.scrollHeight <= element.clientHeight)).toBeTruthy();

        await page.getByRole('tab', { name: '单章对白' }).click();
        const editor = page.locator('.script-editor textarea');
        await editor.fill('[旁白] 海雾散开了。\n[林夏] 我们出发吧。');
        await page.getByTestId('save-chapter').click();
        await page.getByTestId('confirm-workspace').click();
        await expect(page.locator('[data-job-id="1"]').getByRole('link', { name: '查看有声书' })).toBeVisible({ timeout: 10_000 });
    });

    test('manages historical editions and links to studio casting', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, audiobookVersions: true },
        });
        await page.goto('/book/1/audios');

        await expect(page.getByTestId('edition-management')).toContainText('候选与历史版本');
        await expect(page.getByTestId('publish-edition-2')).toBeVisible({ timeout: 15_000 });
        await expect(page.getByTestId('rollback-edition-3')).toBeVisible({ timeout: 15_000 });
        await page.getByTestId('publish-edition-2').click();
        await expect(page.getByTestId('publish-edition-2')).toHaveCount(0);

        await page.getByTestId('generate-audiobook').click();
        await expect(page.frameLocator('iframe.studio-document').getByRole('radio', { name: /高级制作/ })).toBeVisible();
    });

    test('creates a script revision, regenerates one chapter, and replaces only after completion', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, audiobookPublished: true },
        });
        await page.goto('/book/1/audios');
        await page.getByTestId('create-audio-revision').click();

        await expect(page).toHaveURL('/audio-job/1');
        await expect(page.getByTestId('script-normalization-report')).toHaveCount(0);
        await page.getByRole('tab', { name: '单章对白' }).click();
        await page.locator('.script-editor textarea').fill('[旁白] 海雾散开以后，码头终于露出了清晰的轮廓。');
        await page.getByTestId('regenerate-current-chapter').click();
        await expect(page.locator('[data-job-id="1"]').getByTestId('generation-state')).toContainText('已完成', { timeout: 10_000 });

        await page.goto('/book/1/audios');
        await expect(page.getByTestId('publish-edition-4')).toHaveText('替换当前版本');
        await page.getByTestId('publish-edition-4').click();
        await expect(page.getByTestId('publish-edition-4')).toHaveCount(0);
        await expect(page.getByTestId('edition-management')).toContainText('历史');
    });

    test('cleans only backups beyond the configured retention count', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, audiobookVersions: true, audiobookBackupCount: 5 },
        });
        page.once('dialog', dialog => dialog.accept());
        await page.goto('/book/1/audios');

        const cleanup = page.getByTestId('cleanup-audio-backups');
        await expect(cleanup).toContainText('2');
        await cleanup.click();
        await expect(cleanup).toBeDisabled();
        await expect(page.getByTestId('edition-management')).toContainText('现有 3 个历史备份');
    });

    test('blocks generation and explains when disk capacity is insufficient', async ({ page, request }) => {
        const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, audiobookCapacityOk: false },
        });
        await page.goto('/book/1/audios');

        await expect(page.getByTestId('audiobook-capacity-warning')).toContainText('新的生成任务已暂停');
        await expect(page.getByTestId('generate-audiobook')).toHaveCount(0);
    });
});
