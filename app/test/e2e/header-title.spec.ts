import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const siteTitle = 'Talebook 城市公共图书馆 · 数字阅读与特藏档案 · 文学、历史、艺术、科学与地方志 · 跨学科阅读与研究资料中心';
const themes = ['default', 'brass', 'graphite', 'light-gray', 'minimal', 'warm-red'];

for (const theme of themes) {
    test(`${theme} long site title leaves the header search usable`, async ({ page, request }, testInfo) => {
        const reset = await request.post(`${mockApi}/_test/reset`, { data: { installed: true, activeTheme: theme } });
        expect(reset.ok()).toBe(true);
        await page.route('**/api/user/info', async route => {
            const response = await route.fetch();
            const data = await response.json();
            await route.fulfill({ response, json: { ...data, sys: { ...data.sys, title: siteTitle } } });
        });
        await page.goto('/');

        const toolbar = page.locator('.v-app-bar .v-toolbar__content');
        const toggle = toolbar.getByRole('button', { name: '切换侧边导航' });
        const title = toolbar.locator('.v-toolbar-title__placeholder, .tb-theme-brand-title');
        const desktopSearch = toolbar.locator('.search-wrapper, .tb-theme-search');
        const input = page.getByRole('combobox', { name: '搜索' });

        await expect(title).toHaveText(siteTitle);
        for (const width of [640, 1440]) {
            await test.step(`${width}px viewport`, async () => {
                await page.setViewportSize({ width, height: 900 });
                await expect(toggle).toBeInViewport();
                await expect(toggle).toHaveAttribute('aria-expanded', /^(true|false)$/);
                await expect(desktopSearch).toBeInViewport();
                await expect.poll(async () => {
                    const titleBox = (await title.boundingBox())!;
                    const searchBox = (await desktopSearch.boundingBox())!;
                    return titleBox.x + titleBox.width - searchBox.x;
                }).toBeLessThanOrEqual(0);
                await expect.poll(() => title.evaluate(element => element.scrollWidth > element.clientWidth)).toBe(true);
                await expect(title).toHaveCSS('text-overflow', 'ellipsis');

                await input.click({ position: { x: 8, y: 10 } });
                await expect(input).toBeFocused();
                await input.fill('');
                await input.pressSequentially('Talebook');
                await expect(input).toHaveValue('Talebook');
                if (theme === 'default') {
                    await toolbar.screenshot({ path: testInfo.outputPath(`header-title-${width}.png`) });
                }
            });
        }

        await page.setViewportSize({ width: 390, height: 844 });
        await expect(desktopSearch).toBeHidden();
        await toolbar.getByRole('button', { name: '搜索' }).click();
        await input.click();
        await input.fill('');
        await input.pressSequentially('mobile');
        await expect(input).toHaveValue('mobile');
    });
}
