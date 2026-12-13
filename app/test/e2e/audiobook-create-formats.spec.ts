import { expect, test } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

test.beforeAll(async ({ browser, baseURL }) => {
    const warmup = await browser.newPage();
    try {
        await warmup.goto(baseURL || 'http://127.0.0.1:3009/');
        try {
            await expect(warmup.locator('.v-main')).toBeVisible({ timeout: 10000 });
        } catch {
            // Match the project's existing cold-start handling: HTTP readiness
            // can precede the first client compilation/hydration completing.
            await warmup.reload();
            await expect(warmup.locator('.v-main')).toBeVisible({ timeout: 45000 });
        }
    } finally {
        await warmup.close();
    }
});

for (const scenario of [
    { id: 1, format: 'EPUB', summary: 'PDF', supported: true },
    { id: 2, format: 'TXT', summary: null, supported: true },
    { id: 3, format: 'MOBI', summary: 'EPUB', supported: false },
]) {
    test(`wizard uses ${scenario.format} detail when library summary has incomplete formats`, async ({ page, request, context }) => {
        await request.post('http://127.0.0.1:8089/_test/reset', { data: { installed: true } });
        if (scenario.id === 2) {
            await context.addCookies([{ name: 'theme', value: 'dark', url: 'http://127.0.0.1:3009' }]);
            await page.setViewportSize({ width: 320, height: 760 });
        }
        await page.route('**/api/library?*', async (route) => {
            const response = await route.fetch();
            const data = await response.json();
            for (const row of data.books) {
                delete row.available_formats;
                delete row.files;
                if (scenario.summary) row.available_formats = [scenario.summary];
            }
            await route.fulfill({ json: data });
        });
        await page.goto('/audio-studio?create=1');
        await page.getByTestId(`select-audiobook-book-${scenario.id}`).click();
        const create = page.getByRole('button', { name: '创建项目', exact: true });
        await expect(page.getByTestId('selected-book-panel')).toContainText(new RegExp(scenario.format, 'i'));
        if (scenario.supported) {
            await expect(create).toBeEnabled();
            expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
            const folder = resolve('../document/audiobook-progress-v2-review/attempt-registration');
            mkdirSync(folder, { recursive: true });
            await page.screenshot({ path: resolve(folder, `wizard-${scenario.format.toLowerCase()}.png`), fullPage: true });
            await create.click();
            await expect(page).toHaveURL(new RegExp(`/audio-studio/${scenario.id}[?]create=1&project=[a-f0-9]{32}$`));
            await expect(page.frameLocator('iframe.studio-document').getByRole('radio', { name: /高级制作/ })).toBeVisible();
        } else {
            await expect(create).toBeDisabled();
            await expect(page.locator('.studio-create a')).toHaveAttribute('href', '/book/3?convert=epub');
        }
    });
}
