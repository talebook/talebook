import { expect, test, type Page } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

async function mockSuggestions(page: Page) {
    await page.route('**/api/search/suggestions?*', async route => {
        const { searchParams } = new URL(route.request().url());
        const name = searchParams.get('name');
        const field = searchParams.get('field');
        if (name === 'offline') {
            await route.fulfill({ status: 503 });
            return;
        }
        const items = name === '余'
            ? [{ name: '餘華', query: field === 'author' ? 'author:"=餘華"' : '餘華' }]
            : [];
        await route.fulfill({ json: { err: 'ok', items } });
    });
}

test('default desktop input supports Escape, raw and highlighted Enter, and failure fallback', async ({ page, request }, testInfo) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
    await mockSuggestions(page);
    await page.goto('/');
    const input = page.getByRole('combobox', { name: '搜索' });
    await input.fill('余');
    const suggestion = page.getByRole('option', { name: '餘華' });
    await expect(suggestion).toBeInViewport();
    await expect(suggestion).toHaveAttribute('aria-selected', 'false');
    await input.press('Escape');
    await expect(suggestion).toBeHidden();
    await expect(input).toHaveValue('余');
    await expect(input).toBeFocused();

    await input.fill('余 ');
    await expect(suggestion).toBeVisible();
    await input.press('Enter');
    await expect.poll(() => new URL(page.url()).searchParams.get('name')).toBe('余');
    await input.fill('余  ');
    await expect(suggestion).toBeVisible();
    await input.press('ArrowDown');
    await expect(suggestion).toHaveAttribute('aria-selected', 'true');
    await expect(input).toHaveAttribute('aria-activedescendant', (await suggestion.getAttribute('id'))!);
    await page.screenshot({ path: testInfo.outputPath('search-default.png') });
    await input.press('Enter');
    await expect.poll(() => new URL(page.url()).searchParams.get('name')).toBe('餘華');
    await expect(input).toHaveValue('餘華');

    await input.fill('余');
    await expect(suggestion).toBeVisible();
    await input.clear();
    await expect(input).toHaveAttribute('aria-expanded', 'false');
    const noMatch = page.waitForResponse(response => response.url().includes('/search/suggestions?name=no-match'));
    await input.fill('no-match');
    await noMatch;
    await expect(input).toHaveAttribute('aria-expanded', 'false');

    const failure = page.waitForResponse(response => response.url().includes('/search/suggestions?name=offline'));
    await input.fill('offline');
    expect((await failure).status()).toBe(503);
    await expect(suggestion).toBeHidden();
    await input.press('Enter');
    await expect.poll(() => new URL(page.url()).searchParams.get('name')).toBe('offline');
});

test('Minimal uses its native input and the button submits the typed query', async ({ page, request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true, activeTheme: 'minimal' } });
    await mockSuggestions(page);
    await page.goto('/');
    const input = page.locator('.tb-theme-hn-search').getByRole('combobox');
    await input.fill('余');
    const suggestion = page.getByRole('option', { name: '餘華' });
    await expect(suggestion).toBeVisible();
    await input.press('ArrowUp');
    await expect(suggestion).toHaveAttribute('aria-selected', 'true');
    await page.locator('.tb-theme-hn-search').getByRole('button', { name: '搜索' }).click();
    await expect.poll(() => new URL(page.url()).searchParams.get('name')).toBe('余');
});

test('Light gray requests and submits only the selected metadata field', async ({ page, request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true, activeTheme: 'light-gray' } });
    await mockSuggestions(page);
    await page.goto('/');
    const header = page.locator('.tb-theme-search');
    await expect(header.getByRole('combobox')).toHaveCount(1);
    await header.getByRole('button', { name: '搜索' }).click();
    await page.locator('.tb-theme-search-menu').getByText('作者', { exact: true }).click();
    const response = page.waitForResponse(rsp => rsp.url().includes('/search/suggestions?'));
    await header.getByRole('combobox', { name: '搜索' }).fill('余');
    expect(new URL((await response).url()).searchParams.get('field')).toBe('author');
    await page.getByRole('option', { name: '餘華' }).click();
    await expect.poll(() => new URL(page.url()).searchParams.get('name')).toBe('author:"=餘華"');
});

test.describe('default mobile search', () => {
    test.use({ hasTouch: true, isMobile: true, viewport: { width: 390, height: 844 } });

    for (const theme of ['light', 'dark']) {
        test(`keeps the focused search controls aligned in ${theme} mode`, async ({ page, request }, testInfo) => {
            await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
            await page.context().addCookies([{ name: 'theme', value: theme, url: testInfo.project.use.baseURL }]);
            await page.goto('/');
            const header = page.locator('.v-app-bar');
            await expect(header).toHaveClass(new RegExp(`v-theme--${theme}`));
            await header.getByRole('button', { name: '搜索', expanded: false }).tap();

            const form = header.locator('.v-toolbar__extension form');
            const input = form.getByRole('combobox', { name: '搜索' });
            const field = form.locator('.v-field');
            const icon = field.locator('.v-field__prepend-inner .v-icon');
            const submit = form.getByRole('button', { name: '搜索' });
            await expect(input).toBeFocused();
            const surface = await form.evaluate(element => {
                const channels = getComputedStyle(element).getPropertyValue('--v-theme-surface')
                    .split(',').map(channel => channel.trim());
                return `rgb(${channels.join(', ')})`;
            });
            await expect(field).toHaveCSS('background-color', surface);
            await expect(field.locator('.v-field__overlay')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
            await expect(field).toHaveCSS('outline-width', '2px');
            for (const control of [field, icon, submit]) {
                await expect(control).toBeInViewport({ ratio: 1 });
            }

            const fieldBox = (await field.boundingBox())!;
            const iconBox = (await icon.boundingBox())!;
            const submitBox = (await submit.boundingBox())!;
            const centerY = (box: { y: number; height: number }) => box.y + box.height / 2;
            expect(Math.abs(centerY(fieldBox) - centerY(iconBox))).toBeLessThanOrEqual(1);
            expect(Math.abs(centerY(fieldBox) - centerY(submitBox))).toBeLessThanOrEqual(1);
            expect(submitBox.x).toBeGreaterThan(fieldBox.x + fieldBox.width);
            await header.screenshot({ path: testInfo.outputPath(`tb-619-mobile-search-${theme}.png`) });

            await input.press('Tab');
            await expect(submit).toBeFocused();
            await expect(field).toHaveCSS('outline-width', '1px');
            await input.fill('Talebook');
            await submit.tap();
            await expect.poll(() => new URL(page.url()).searchParams.get('name')).toBe('Talebook');
        });
    }

    test('focuses on open, accepts a tap, and returns focus when closed', async ({ page, request }, testInfo) => {
        await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
        await mockSuggestions(page);
        await page.goto('/');
        const toggle = page.getByRole('button', { name: '搜索' });
        await toggle.tap();
        const input = page.getByRole('combobox', { name: '搜索' });
        await expect(input).toBeFocused();
        await input.fill('余');
        const suggestion = page.getByRole('option', { name: '餘華' });
        await expect(suggestion).toBeInViewport();
        await page.screenshot({ path: testInfo.outputPath('search-mobile.png') });
        await suggestion.tap();
        await expect.poll(() => new URL(page.url()).searchParams.get('name')).toBe('餘華');
        await expect(input).not.toBeFocused();
        const openToggle = page.getByRole('button', { name: '搜索', expanded: true });
        await openToggle.tap();
        await expect(input).toBeHidden();
        await expect(page.getByRole('button', { name: '搜索', expanded: false })).toBeFocused();
    });
});
