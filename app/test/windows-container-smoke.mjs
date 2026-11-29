import { createHash } from 'node:crypto';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const [baseURL, phase, outputDirectory] = process.argv.slice(2);
const installing = phase === 'first-install';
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
        await page.goto('/install');
        const form = page.locator('form');
        await form.locator('input[type=text]').first().fill('Windows smoke library');
        await form.locator('[autocomplete=new-username]').fill('tb569');
        await form.locator('[autocomplete=new-password]').fill('Tb569SmokeTest9');
        await form.locator('[autocomplete=new-email]').fill('tb569@example.com');
        await page.screenshot({ path: join(outputDirectory, 'first-install.png') });
        const [installed] = await Promise.all([
            page.waitForResponse(response => new URL(response.url()).pathname === '/api/admin/install' &&
                response.request().method() === 'POST'),
            form.locator('[type=submit]').click(),
        ]);
        expect((await installed.json()).err).toBe('ok');
    }

    await page.goto('/book/1');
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
} finally {
    await browser.close();
}
