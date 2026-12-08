import { test, expect } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test.describe('Admin Settings (GitHub-style layout)', () => {
    test.beforeEach(async ({ request }) => {
        // 保证已安装并以管理员身份登录（mock 默认）
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true }
        });
    });

    test('保留已有友情链接顺序，并在保存后按新顺序展示', async ({ page, request }) => {
        const legacyLinks = [
            { text: '图书馆', href: 'https://example.org/library' },
            { text: '书评', href: 'https://example.org/reviews' },
            { text: '出版社', href: 'https://example.org/publisher' },
        ];
        const initialOrder = legacyLinks.map(link => link.text);
        await request.post(`${mockApi}/_test/reset`, {
            data: { installed: true, friendLinks: legacyLinks },
        });

        await page.route('**/api/admin/upgrade', route =>
            route.fulfill({ json: { err: 'ok', status: { phase: 'idle' } } })
        );
        const sidebarLinks = page.locator('nav a[href^="https://example.org/"]');
        await page.goto('/', { waitUntil: 'domcontentloaded' });
        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(sidebarLinks).toHaveText(initialOrder);

        const section = page.locator('#sec-friendshipLinks');
        const rows = section.getByRole('group');
        const labels = rows.getByRole('textbox', { name: '名称' });
        const expectOrder = async (order: string[]) => {
            await expect(labels).toHaveCount(order.length);
            for (const [index, name] of order.entries()) {
                await expect(labels.nth(index)).toHaveValue(name);
            }
        };

        await page.goto('/admin/settings/general', { waitUntil: 'domcontentloaded' });
        await expect(page.locator('.loading-page')).toBeHidden();
        await expectOrder(initialOrder);
        await expect(rows.first().getByRole('button', { name: '上移' })).toBeDisabled();
        await expect(rows.last().getByRole('button', { name: '下移' })).toBeDisabled();

        const moveUp = rows.last().getByRole('button', { name: '上移' });
        await moveUp.press('Enter');
        await expectOrder(['图书馆', '出版社', '书评']);
        const publisherRow = section.getByRole('group', { name: '出版社' });
        await expect(publisherRow.getByRole('button', { name: '上移' })).toBeFocused();
        await publisherRow.getByRole('button', { name: '下移' }).click();
        await expectOrder(initialOrder);

        await rows.first().getByRole('button', { name: '下移' }).click();
        const newOrder = ['书评', '图书馆', '出版社'];
        await expectOrder(newOrder);

        const saved = page.waitForResponse(response =>
            response.url().endsWith('/api/admin/settings') && response.request().method() === 'POST'
        );
        await page.getByRole('button', { name: '保存配置' }).click();
        const response = await saved;
        expect(await response.json()).toMatchObject({ err: 'ok' });
        expect(response.request().postDataJSON().FRIENDS).toEqual([legacyLinks[1], legacyLinks[0], legacyLinks[2]]);

        await page.reload({ waitUntil: 'domcontentloaded' });
        await expectOrder(newOrder);

        const desktopViewport = page.viewportSize()!;
        await page.setViewportSize({ width: 320, height: 720 });
        const middleRow = rows.nth(1);
        await middleRow.scrollIntoViewIfNeeded();
        await expect(middleRow.getByRole('button', { name: '上移' })).toBeInViewport();
        await expect(middleRow.getByRole('button', { name: '下移' })).toBeInViewport();
        await expect(middleRow.getByRole('button', { name: '删除友情链接' })).toBeInViewport();
        expect(await middleRow.evaluate(row => row.scrollWidth <= row.clientWidth)).toBe(true);
        await page.setViewportSize(desktopViewport);

        await page.goto('/', { waitUntil: 'domcontentloaded' });
        await page.reload({ waitUntil: 'domcontentloaded' });
        await expect(page.locator('.loading-page')).toBeHidden();
        await expect(sidebarLinks).toHaveText(newOrder);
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

    test('有声书版本设置展示默认备份保留数', async ({ page }) => {
        await page.goto('/admin/settings');
        await expect(page.locator('.loading-page')).toBeHidden();

        await page.locator('.settings-nav-item', { hasText: '有声书版本设置' }).click();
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
