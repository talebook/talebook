import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const [baseURL, phase, outputDirectory] = process.argv.slice(2);
const installing = phase === 'first-install';
const username = 'tb569';
const password = 'Tb569SmokeTest9';
const title = 'Windows Container Sample';
const sample = 'TB-569 Windows container smoke test.\n';
const syncBody = 'Existing WebDAV sync file from before container recreation.\n'.repeat(24_000);
const syncPath = '/books/reader/existing.txt';
const davHeaders = { Authorization: 'Basic ' + Buffer.from(`${username}:${password}`).toString('base64') };
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const browser = await chromium.launch({ channel: 'msedge', args: ['--no-proxy-server'] });

try {
    const context = await browser.newContext({ baseURL, locale: 'en-US' });
    const page = await context.newPage();
    await expect.poll(async () => {
        try {
            const response = await context.request.get('/api/admin/install', { timeout: 3000 });
            if (response.ok()) return (await response.json()).err;
            return `HTTP ${response.status()}`;
        } catch (error) {
            return error.message;
        }
    }, { timeout: 90_000 }).toBe(installing ? 'not_intalled' : 'installed');

    if (installing) {
        await page.goto('/');
        await expect(page).toHaveURL(/\/install$/, { timeout: 30_000 });
        const form = page.locator('form').filter({ has: page.locator('[autocomplete=new-username]') });
        await form.locator('input[type=text]').first().fill('Windows smoke library');
        await form.locator('[autocomplete=new-username]').fill(username);
        await form.locator('[autocomplete=new-password]').fill(password);
        await form.locator('[autocomplete=new-email]').fill('tb569@example.com');
        await page.screenshot({ path: join(outputDirectory, 'first-install.png') });
        const [installed] = await Promise.all([
            page.waitForResponse(response => new URL(response.url()).pathname === '/api/admin/install' &&
                response.request().method() === 'POST'),
            form.locator('[type=submit]').click(),
        ]);
        const submitted = new URLSearchParams(installed.request().postData() ?? '');
        const required = ['title', 'username', 'password', 'email'];
        expect(required.filter(name => !submitted.get(name)), 'Missing installation form fields').toEqual([]);
        const result = await installed.json();
        expect(result.err, result.msg).toBe('ok');
    }

    await page.goto('/login?next=/book/1');
    const login = page.locator('form').filter({ has: page.locator('[autocomplete=current-password]') });
    await login.locator('[autocomplete=username]').fill(username);
    await login.locator('[autocomplete=current-password]').fill(password);
    const [signedIn] = await Promise.all([
        page.waitForResponse(response => new URL(response.url()).pathname === '/api/user/sign_in' &&
            response.request().method() === 'POST'),
        login.locator('[type=submit]').click(),
    ]);
    expect((await signedIn.json()).err).toBe('ok');
    await expect(page.locator('h1.book-title')).toHaveText(title, { timeout: 30_000 });
    const detail = await context.request.get('/api/book/1');
    expect((await detail.json()).book.authors).toEqual(['Talebook QA']);
    const download = await context.request.get('/api/book/1.txt');
    expect(download.status()).toBe(200);
    const digest = sha256(await download.body());
    expect(digest).toBe(sha256(sample));

    await page.goto('/book/1/readtxt');
    await expect(page.locator('.novel-content')).toContainText(sample.trim(), { timeout: 90_000 });
    await page.screenshot({ path: join(outputDirectory, `${phase}-reader.png`) });
    console.log(`${phase}: browser rendered book details and TXT reader; TXT SHA256=${digest}`);

    const [upgrade] = await Promise.all([
        page.waitForResponse(response => new URL(response.url()).pathname === '/api/admin/upgrade' &&
            response.request().method() === 'GET'),
        page.goto('/admin/settings/general'),
    ]);
    expect(upgrade.ok()).toBe(true);
    expect(await upgrade.json()).toMatchObject({ err: 'mode', status: { disabled: 'mode', phase: 'idle' } });
    await expect(page.locator('button[data-navkey="basicInfo"]')).toBeVisible();
    const upgradePanel = page.locator('#sec-updateCheck section').first();
    await expect(upgradePanel).toContainText(/This mode cannot install application updates|此运行模式不支持应用内升级/);
    await expect(upgradePanel.getByText(/First update the container image once|首次启用需要先更新一次容器镜像/)).toHaveCount(0);
    await expect(upgradePanel.getByRole('button', { name: /^(Check version|检查版本)$/ })).toBeDisabled();
    await expect(upgradePanel.getByRole('button', { name: /^(Check image version|检查镜像版本)$/ })).toBeEnabled();
    await upgradePanel.screenshot({ path: join(outputDirectory, `${phase}-settings.png`) });
    console.log(`${phase}: browser rendered system settings and verified Windows upgrade capabilities`);

    if (phase === 'after-restart') {
        const response = await context.request.post('/api/admin/settings', { data: { WEBDAV_SYNC_FOLDER: true } });
        expect((await response.json()).err).toBe('ok');
        const written = await context.request.put(syncPath, { headers: davHeaders, data: syncBody });
        expect(written.status(), await written.text()).toBe(201);
        const sync = await context.request.get(syncPath, { headers: davHeaders });
        expect(sha256(await sync.body())).toBe(sha256(syncBody));
        console.log('WebDAV wrote and read the existing file before migration.');
    }
    if (phase === 'after-recreate') {
        const migrated = await context.request.get(syncPath, { headers: davHeaders });
        expect(migrated.status()).toBe(200);
        expect(sha256(await migrated.body())).toBe(sha256(syncBody));
        const path = '/books/reader/after-recreate.txt';
        const written = await context.request.put(path, { headers: davHeaders, data: 'New sync file\n' });
        expect(written.status(), await written.text()).toBe(201);
        expect(await (await context.request.get(path, { headers: davHeaders })).text()).toBe('New sync file\n');

        const log = await context.request.get('/api/admin/log');
        expect(await log.json()).toMatchObject({ err: 'ok', file: 'C:/talebook-data/log/talebook.log' });
        const logDownload = await context.request.get('/api/admin/log/download');
        expect(logDownload.status()).toBe(200);
        expect(await logDownload.text()).toContain('Windows persistence fixture');

        const logo = await context.request.get('/logo/link.png');
        expect(logo.status()).toBe(200);
        expect((await logo.body()).toString('base64')).toBe('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/B9sAAAAASUVORK5CYII=');
        const defaultLogo = await context.request.get('/logo/favicon.ico');
        expect(defaultLogo.status()).toBe(200);
        expect((await defaultLogo.body()).length).toBeGreaterThan(0);

        const plugins = await (await context.request.get('/api/admin/plugins')).json();
        expect(plugins.err).toBe('ok');
        const keys = plugins.definitions.map(plugin => plugin.plugin_key);
        expect(keys).toContain('talebook.source.webdav');
        expect(keys).not.toContain('talebook.source.venera');
        console.log('Recreated container read the migrated file, wrote a new WebDAV file, downloaded its saved log, served custom and fallback icons, and omitted Venera.');

        const voices = await (await context.request.get('/api/audio-voices')).json();
        expect(voices.err, voices.msg).toBe('ok');
        expect(new Set(voices.catalog.voices.map(voice => voice.engine))).toEqual(new Set(['edgetts', 'qwen3tts']));
        const preview = await context.request.get(voices.catalog.voices.find(voice => voice.preview_url).preview_url);
        expect(preview.headers()['content-type']).toContain('audio/mpeg');
        expect((await preview.body()).length).toBeGreaterThan(100);

        await page.goto('/audio-studio?create=1');
        await page.getByTestId('select-audiobook-book-1').click();
        await expect(page.getByTestId('selected-book-panel')).toContainText('TXT');
        await page.locator('.studio-create button[type=submit]').click();
        const studio = page.frameLocator('iframe.studio-document');
        await studio.getByRole('radio', { name: /高级制作|Advanced production/ }).check();
        await studio.locator('#createJob').click();
        await studio.getByRole('button', { name: /继续校对剧本|Review script/ }).click({ timeout: 45000 });
        await expect(studio.locator('.rail')).toBeVisible({ timeout: 45000 });
        await studio.locator('[data-panel="project"]').click();
        await studio.getByLabel(/项目语音模型|Project speech model/).selectOption({ label: 'Qwen3 TTS' });
        await studio.locator('#generate').click();
        await expect(studio.locator('#batchScope')).toHaveValue('0');
        const [accepted] = await Promise.all([
            page.waitForResponse(response => new URL(response.url()).pathname === '/api/book/1/audio-studio/versions' &&
                response.request().method() === 'POST'),
            studio.getByRole('button', { name: /生成项目|Generate project/ }).click(),
        ]);
        const created = await accepted.json();
        expect(created.err, created.msg).toBe('ok');
        expect(created.job.config.engine).toBe('qwen3tts');
        const jobID = created.job.id;
        await expect.poll(async () => {
            const response = await context.request.get('/api/audio-jobs');
            const result = await response.json();
            const job = result.jobs.find(item => item.id === jobID);
            if (job?.status === 'failed') throw new Error(`Audiobook generation failed: ${job.error_message}`);
            return job?.status;
        }, { timeout: 90_000 }).toBe('completed');

        await studio.locator('#tab-releases').click();
        await studio.getByRole('button', { name: /设为已发布|Publish version/ }).click({ timeout: 15000 });
        const [publication] = await Promise.all([
            page.waitForResponse(response => new URL(response.url()).pathname === `/api/audio/${created.job.edition_id}` &&
                response.request().method() === 'PATCH'),
            studio.getByRole('button', { name: /确认发布|Confirm publication/ }).click(),
        ]);
        expect(await publication.json()).toMatchObject({ err: 'ok' });
        await page.goto(`/audio/${created.job.edition_id}`);
        const media = page.waitForResponse(response => response.url().includes('/media/audio/') &&
            [200, 206].includes(response.status()));
        await page.getByTestId('play-audiobook').click();
        const chapter = await media;
        expect(chapter.headers()['content-type']).toContain('audio/mpeg');
        expect((await chapter.body()).length).toBeGreaterThan(100);
        await expect(page.getByTestId('player-toggle')).toHaveAttribute('aria-label', /暂停|Pause/);
        await page.screenshot({ path: join(outputDirectory, 'audiobook-playback.png') });
        console.log('Voicebook generated and published MP3 from TXT through the loopback provider. Edge played the chapter.');
    }
} finally {
    await browser.close();
}
