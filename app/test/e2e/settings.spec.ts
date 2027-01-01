import { test, expect } from '@playwright/test';
import { builtinThemeNames } from '../../utils/builtin-theme-overlay';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test.describe('Admin Settings (GitHub-style layout)', () => {
    test.beforeEach(async ({ request }) => {
        // 保证已安装并以管理员身份登录（mock 默认）
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true }
        });
    });

    test('路径页签与保存栏在滚动时保持可见', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        const bar = page.locator('.settings-titlebar');
        await expect(page.getByRole('heading', { name: '系统设置', exact: true })).toHaveCount(0);
        await expect(page.getByRole('tab', { name: '系统设置' })).toHaveAttribute('aria-selected', 'true');
        await expect(bar.getByRole('button', { name: '保存配置' })).toBeVisible();

        // 路径页签贴在应用顶栏下方，保存栏继续贴在页签下方。
        await page.evaluate(() => window.scrollTo({ top: 1200 }));
        await expect.poll(async () => {
            return await bar.evaluate(el => Math.round(el.getBoundingClientRect().top));
        }, { timeout: 3000 }).toBeLessThanOrEqual(104);
    });

    for (const theme of ['default', ...builtinThemeNames]) {
        for (const mode of ['light', 'dark']) {
            test(`系统设置说明栏使用页签背景（${theme}/${mode}）`, async ({ baseURL, context, page, request }) => {
                if (theme !== 'default') {
                    const response = await request.post(`${mockApi}/api/themes/activate`, { data: { name: theme } });
                    expect(await response.json()).toMatchObject({ err: 'ok' });
                }
                await context.addCookies([{ name: 'theme', value: mode, url: baseURL }]);

                await page.goto('/admin/settings/general');
                const bar = page.locator('.settings-titlebar');
                await expect(bar.getByText('管理当前 Talebook 实例的全局设置。', { exact: true })).toBeVisible({ timeout: 20_000 });
                if (theme === 'default') {
                    await expect(page.locator('.v-application')).toHaveClass(new RegExp(`v-theme--${mode}\\b`));
                } else {
                    await expect(page.locator('body')).toHaveClass(new RegExp(`tb-current-builtin-theme-${theme}\\b`));
                    await expect(page.locator('body')).toHaveClass(new RegExp(`tb-current-builtin-theme-mode-${mode}\\b`));
                }

                const tabs = page.locator('.route-tab-shell__nav');
                const background = await tabs.evaluate(el => getComputedStyle(el).backgroundColor);
                expect(background).toMatch(/^rgb\(/);
                await expect(bar).toHaveCSS('background-color', background);
            });
        }
    }

    test('左侧分组导航与全部分类渲染', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        // 分组小标题
        for (const g of ['站点', '访问与用户', '服务与集成', '系统']) {
            await expect(page.locator('.settings-nav-group', { hasText: g })).toBeVisible();
        }

        // 系统设置包含重连所用的 Calibre 书库分类。
        await expect(page.locator('.settings-section')).toHaveCount(15);
        await expect(page.getByRole('button', { name: 'Calibre 书库', exact: true })).toBeVisible();
        await expect(page.locator('.settings-nav-item', { hasText: '互联网书籍信息源' })).toHaveCount(0);
        await expect(page.locator('.settings-nav-item', { hasText: '全局设备管理' })).toHaveCount(0);

        // 首个导航项默认高亮
        await expect(page.locator('.settings-nav-item.active')).toHaveText('基础信息');
    });

    test('升级后可保存站点默认语言，旧语言 Cookie 仍然优先', async ({ page, browser, baseURL }) => {
        const visitor = await browser.newContext({ baseURL, locale: 'en-US' });
        try {
            const visitorPage = await visitor.newPage();
            await visitorPage.goto('/');
            await expect(visitorPage.locator('html')).toHaveAttribute('lang', 'en-US');

            await page.context().addCookies([{ name: 'i18n_redirected', value: 'zh-CN', url: baseURL! }]);
            await page.goto('/admin/settings/general');
            const language = page.getByRole('combobox', { name: '站点默认语言' });
            await expect(language).toHaveValue('跟随浏览器');
            await language.press('Enter');
            await page.getByRole('option', { name: 'Русский', exact: true }).click();
            const saved = page.waitForResponse(response =>
                response.url().endsWith('/api/admin/settings') && response.request().method() === 'POST'
            );
            await page.getByRole('button', { name: '保存配置' }).click();
            expect(await (await saved).json()).toMatchObject({ err: 'ok' });

            await page.reload();
            await expect(page.locator('html')).toHaveAttribute('lang', 'zh-CN');
            await expect(language).toHaveValue('Русский');
            await page.screenshot({ path: test.info().outputPath('settings-site-language.png') });

            await visitorPage.reload();
            await expect(visitorPage.locator('html')).toHaveAttribute('lang', 'ru-RU');
            expect((await visitor.cookies()).some(cookie => cookie.name === 'i18n_redirected')).toBe(false);
        } finally {
            await visitor.close();
        }
    });

    test('保存书库主页登录限制', async ({ page }) => {
        await page.goto('/admin/settings/general');
        await expect(page.locator('.loading-page')).toBeHidden();

        const restriction = page.getByRole('checkbox', { name: '书库主页仅限登录后访问' });
        await expect(restriction).not.toBeChecked();
        await restriction.check();
        const saved = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/settings') && response.request().method() === 'POST'
        );
        await page.getByRole('button', { name: '保存配置' }).click();
        expect(await (await saved).json()).toMatchObject({ err: 'ok' });

        await page.reload();
        await expect(restriction).toBeChecked();
    });

    test('有声书设置展示默认备份保留数', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        await page.locator('.settings-nav-item', { hasText: '有声书设置' }).click();
        await expect(page.getByLabel('每本有声书保留的历史版本数')).toHaveValue('3');
    });

    test('下载文件名可选择三种预设并提交', async ({ page }) => {
        await page.route('**/api/admin/upgrade', route =>
            route.fulfill({ json: { err: 'ok', status: { phase: 'idle' } } })
        );
        await page.goto('/admin/settings/general');
        const section = page.locator('#sec-advancedSettings');
        const format = section.getByRole('combobox', { name: '下载文件名' });
        await expect(format).toBeVisible({ timeout: 30_000 });
        const defaultSelection = section.getByText('书籍 ID-书名', { exact: true });
        await expect(defaultSelection).toBeVisible();
        await defaultSelection.scrollIntoViewIfNeeded();

        await format.press('Enter');
        for (const name of ['书籍 ID-书名', '书名', '书名-作者']) {
            await expect(page.getByRole('option', { name, exact: true })).toBeVisible();
        }
        await page.getByRole('option', { name: '书名-作者', exact: true }).click();
        await expect(section.getByText('书名-作者', { exact: true })).toBeVisible();

        const saved = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/settings') && response.request().method() === 'POST'
        );
        await page.getByRole('button', { name: '保存配置' }).click();
        const response = await saved;
        expect(response.ok()).toBe(true);
        expect(await response.json()).toMatchObject({ err: 'ok' });
        expect(response.request().postDataJSON()).toMatchObject({ DOWNLOAD_FILENAME_FORMAT: 'title-author' });
        expect(response.request().postDataJSON()).not.toHaveProperty('SIMPLIFIED_METADATA_SEARCH');
    });

    test('下载验证开关旁说明 OPDS 客户端的下载限制', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        const captcha = page.locator('#sec-captchaSettings');
        const errorDialog = page.getByRole('dialog', { name: '' });
        if (await errorDialog.isVisible()) {
            await errorDialog.getByRole('button', { name: '关闭' }).click();
        }
        await page.locator('.settings-nav-item', { hasText: '人机验证设置' }).click();
        await captcha.locator('.v-select .v-field').click();
        await page.getByRole('option', { name: '图形验证码 (无需配置)' }).click();

        const download = captcha.getByRole('checkbox', { name: '下载书籍时验证' });
        const hint = captcha.getByText('开启后，无法完成人机验证的 OPDS 客户端仍可浏览书库，但无法下载书籍。');
        await expect(download).toBeVisible();
        await expect(hint).toBeVisible();

        await page.setViewportSize({ width: 320, height: 700 });
        await expect(hint).toBeVisible();
        expect(await hint.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
    });

    test('旧网络书库展示开关不再隐藏聚合入口', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        await expect(page.getByRole('checkbox', { name: '显示网络书库入口与连载状态筛选' })).toHaveCount(0);

        await page.goto('/');
        await expect(page.locator('nav').getByRole('link', { name: '书库浏览' })).toBeVisible();
        await expect(page.locator('nav').getByRole('link', { name: '网络书库' })).toHaveCount(0);
    });

    test('系统设置已移除简繁通搜开关和说明', async ({ page }) => {
        // Keep the upgrade panel idle while checking the unrelated settings controls.
        await page.route('**/api/admin/upgrade', route =>
            route.fulfill({ json: { err: 'ok', status: { phase: 'idle' } } })
        );
        await page.goto('/admin/settings/general');
        await expect(page.locator('.loading-page')).toBeHidden();
        await page.locator('.settings-nav-item', { hasText: '高级配置项' }).click();

        await expect(page.locator('#sec-advancedSettings').getByRole('combobox', { name: '下载文件名' })).toBeVisible();
        await expect(page.getByText('简繁通搜', { exact: true })).toHaveCount(0);
        await expect(page.getByText('搜索时将元数据统一为简体字形，保留原有元数据和书籍正文。')).toHaveCount(0);
    });

    test('点击导航项跳转到对应分类并高亮', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        await page.locator('.settings-nav-item', { hasText: '邮件服务' }).click();

        // 对应 section 滚动到视口顶部附近
        await expect.poll(async () => {
            return await page.locator('#sec-emailService').evaluate(el => Math.round(el.getBoundingClientRect().top));
        }, { timeout: 4000 }).toBeLessThan(180);

        await expect(page.locator('.settings-nav-item.active')).toHaveText('邮件服务');
    });

    test('滚动内容时菜单自动选中对应分类（scroll-spy）', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        await page.locator('#sec-emailService').evaluate(el => el.scrollIntoView({ block: 'start' }));

        await expect(page.locator('.settings-nav-item.active')).toHaveText('邮件服务');

        // 滚动到底部时最后一个分类被选中
        await page.evaluate(() => window.scrollTo({ top: document.documentElement.scrollHeight }));
        await expect(page.locator('.settings-nav-item.active')).toHaveText('检查更新');
    });
});

test('stores a write-only speech key, preserves it and removes it explicitly', async ({ page, request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
    const key = 'VOICEBOOK_OPENAI_API_KEY';
    const sent: Record<string, unknown>[] = [];
    await page.route('**/api/admin/settings', async route => {
        if (route.request().method() !== 'POST') return route.continue();
        const body = route.request().postDataJSON();
        sent.push(body);
        return route.fulfill({ json: { err: 'ok', rsp: { [key + '_CONFIGURED']: body[key] !== null } } });
    });
    await page.goto('/admin/settings/general');
    const settings = page.locator('#sec-audiobookSettings');
    await settings.scrollIntoViewIfNeeded();
    const field = settings.getByLabel('OpenAI API 密钥', { exact: true });
    await expect(field).toHaveAttribute('type', 'password');
    await field.fill('offline-fixture-only');
    const save = page.getByRole('button', { name: '保存配置' });
    await save.click();
    await expect(field).toHaveValue('');
    expect(sent[0][key]).toBe('offline-fixture-only');
    await save.click();
    await expect.poll(() => sent.length).toBe(2);
    expect(sent[1]).not.toHaveProperty(key);
    await settings.getByRole('button', { name: '移除 · OpenAI API 密钥' }).click();
    await expect(field).toBeDisabled();
    await save.click();
    await expect(field).toBeEnabled();
    expect(sent[2][key]).toBeNull();
});
