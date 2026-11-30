import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const [baseURL, phase, outputDirectory] = process.argv.slice(2);
const installing = phase === 'first-install';
const username = 'tb569';
const password = 'Tb569SmokeTest9';
const title = 'Windows Container Sample';
const sample = 'TB-569 Windows container smoke test.\n';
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
    const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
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
} finally {
    await browser.close();
}
