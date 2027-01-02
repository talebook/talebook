import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const configuration = { enabled: true, provider: 'turnstile', siteKey: 'test-site', scenes: { read: true, download: true } };
const targetQuery = (target: string) => Buffer.from(target).toString('base64url');

test.beforeEach(async ({ page, context, request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
    await page.route('**/api/themes/active', route => route.fulfill({ json: { err: 'ok', theme: null } }));
    await context.route('**/api/captcha/config', route => route.fulfill({ json: { err: 'ok', config: configuration, scenes: configuration.scenes } }));
    // This fixture isolates page rendering and lifecycle; Siteverify is covered by backend tests.
    await context.route('https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit', route => route.fulfill({
        contentType: 'application/javascript',
        body: `window.turnstile = {
            render(selector, options) {
                window.testTurnstile = options;
                const width = options.size === 'compact' ? 150 : 300;
                const height = options.size === 'compact' ? 140 : 65;
                document.querySelector(selector).innerHTML = '<button type="button" id="solve-challenge" style="width:' + width + 'px;height:' + height + 'px">完成验证</button>';
                document.querySelector('#solve-challenge').onclick = () => options.callback('browser-token');
                return 'test-widget';
            }, reset() {}, remove() {}
        };`,
    }));
});

test('book tool verifies reading access in another tab and retries with the original form values', async ({ page, context }) => {
    let verified = false;
    let lastRequest: unknown;
    await page.route('**/api/plugins/talebook.tool.text-replace/exec/tool.preview', route => {
        lastRequest = route.request().postDataJSON();
        if (!verified) return route.fulfill({ status: 403, json: { err: 'captcha.required', msg: '请完成人机验证' } });
        return route.fulfill({ json: { err: 'ok', book_id: 1, matches: 1, samples: [{ match: '测试' }] } });
    });
    await context.route('**/api/captcha/verify', route => {
        const request = new URLSearchParams(route.request().postData() || '');
        expect(request.get('scene')).toBe('read');
        expect(request.get('book_id')).toBe('1');
        verified = true;
        return route.fulfill({ json: { err: 'ok' } });
    });
    await context.route(url => url.pathname === '/read/1', route => route.fulfill({
        contentType: 'text/html; charset=utf-8', body: '<h1>阅读目标</h1>',
    }));

    await page.goto('/plugins/text-replace?book_id=1');
    const pattern = page.getByRole('textbox', { name: '查找内容' });
    const replacement = page.getByRole('textbox', { name: '替换为' });
    const preview = page.getByRole('button', { name: '预览', exact: true });
    await pattern.fill('测试');
    await replacement.fill('示例');
    await preview.click();
    const verification = page.getByRole('link', { name: '人机验证' });
    await expect(verification).toHaveAttribute('href', '/book/1/verify?scene=read');
    await expect(verification).toHaveAttribute('target', '_blank');
    await expect(page.getByText(/服务器异常/)).toHaveCount(0);
    const newPage = context.waitForEvent('page');
    await verification.click();
    const verifyTab = await newPage;
    await verifyTab.locator('#solve-challenge').click();
    await verifyTab.getByRole('button', { name: '验证并继续' }).click();
    await expect(verifyTab.getByRole('heading', { name: '阅读目标' })).toBeVisible();
    await verifyTab.close();
    await expect(pattern).toHaveValue('测试');
    await expect(replacement).toHaveValue('示例');
    await preview.click();
    await expect(page.locator('mark', { hasText: '测试' })).toBeVisible();
    await expect(verification).toHaveCount(0);
    expect(lastRequest).toEqual({ book_id: 1, params: { pattern: '测试', replacement: '示例', use_regex: false } });
});

test('EPUB beautify displays a disabled plugin error when options cannot load', async ({ page }) => {
    await page.route('**/api/plugins/talebook.tool.epub-beautify/exec/tool.describe', route => route.fulfill({
        json: { err: 'booktools.failed', msg: '书籍工具未启用' },
    }));
    await page.goto('/plugins/epub-beautify?book_id=1');
    await expect(page.getByText('书籍工具未启用', { exact: true })).toBeVisible();
});

test('read verification preserves reader parameters and needs server approval', async ({ page }, testInfo) => {
    let submitted = '';
    await page.route('**/api/captcha/verify', route => {
        submitted = route.request().postData() || '';
        return route.fulfill({ json: { err: 'ok' } });
    });
    await page.route(url => url.pathname === '/read/1', route => route.fulfill({ contentType: 'text/html; charset=utf-8', body: '<h1>阅读目标</h1>' }));
    await page.goto('/book/1/verify?scene=read&next_b64=' + targetQuery('/read/1?reader=readest&cfi=abc'));
    await expect(page.getByRole('heading', { name: '人机验证' })).toBeVisible();
    await page.getByRole('button', { name: '验证并继续' }).click();
    await expect(page.getByText('请完成人机验证', { exact: true }).first()).toBeVisible();
    await page.locator('#solve-challenge').click();
    const verificationStatus = page.getByTestId('book-captcha-page').getByRole('status');
    await expect(verificationStatus).toHaveText('验证已完成，请继续。');
    await page.getByRole('button', { name: '验证并继续' }).focus();
    await expect(page.getByRole('button', { name: '验证并继续' })).toBeFocused();
    await page.screenshot({ path: testInfo.outputPath('captcha-verification-ready.png'), fullPage: true });
    await page.getByRole('button', { name: '验证并继续' }).press('Enter');
    await expect(page.getByRole('heading', { name: '阅读目标' })).toBeVisible();
    expect(new URL(page.url()).searchParams.get('cfi')).toBe('abc');
    expect(new URL(page.url()).searchParams.get('reader')).toBe('readest');
    expect(new URLSearchParams(submitted).get('turnstile_token')).toBe('browser-token');
    expect(new URLSearchParams(submitted).get('scene')).toBe('read');
    expect(new URLSearchParams(submitted).get('book_id')).toBe('1');
});

test('expired proof and rejected download verification require retry on a narrow screen', async ({ page, context, baseURL }, testInfo) => {
    await context.addCookies([{ name: 'theme', value: 'dark', url: baseURL! }]);
    await page.setViewportSize({ width: 320, height: 700 });
    await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
    await page.route('**/api/captcha/verify', route => route.fulfill({ json: { err: 'captcha.invalid', msg: '验证失败，请重试' } }));
    await page.goto('/book/1/verify?scene=download&next_b64=' + targetQuery('/api/book/1.epub'));
    await page.locator('#solve-challenge').click();
    expect(await page.evaluate(() => (window as any).testTurnstile.size)).toBe('compact');
    await page.evaluate(() => (window as any).testTurnstile['expired-callback']());
    await expect(page.getByText('验证已过期，请重新验证', { exact: true })).toBeVisible();
    await page.locator('#solve-challenge').click();
    await page.getByRole('button', { name: '验证并继续' }).click();
    await expect(page.getByText('验证失败，请重试', { exact: true })).toBeVisible();
    expect(page.url()).toContain('/verify');
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await expect(page.locator('[data-testid=book-captcha-page]')).toHaveClass(/v-theme--dark/);
    await page.screenshot({ path: testInfo.outputPath('captcha-verification-mobile.png'), fullPage: true });
    await page.setViewportSize({ width: 640, height: 1400 });
    await page.evaluate(() => { document.documentElement.style.zoom = '2'; });
    const card = await page.locator('[data-testid=book-captcha-page]').boundingBox();
    expect(card!.x).toBeGreaterThanOrEqual(0);
    expect(card!.x + card!.width).toBeLessThanOrEqual(640);
});

test('SDK failure offers a working retry action', async ({ page }) => {
    let fail = true;
    await page.route('https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit', route => fail ? route.abort() : route.fallback());
    await page.goto('/book/1/verify?scene=read');
    await expect(page.getByText('验证码加载失败', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: '刷新' })).toBeVisible();
    await page.screenshot({ path: '../../captcha-verification-sdk-error.png', fullPage: true });
    fail = false;
    await page.getByRole('button', { name: '刷新' }).click();
    await expect(page.locator('#solve-challenge')).toBeVisible();
    await expect(page.getByText('验证码加载失败', { exact: true })).not.toBeVisible();
});

test('loading and misconfiguration can recover with reduced motion', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.route('**/api/captcha/config', route => route.fulfill({ json: { err: 'ok', config: null, scenes: configuration.scenes } }));
    await page.goto('/book/1/verify?scene=read');
    await expect(page.getByText('人机验证未正确配置，请联系管理员。', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: '验证并继续' })).toBeDisabled();
    let release: (() => void) | undefined;
    await page.route('**/api/captcha/config', route => {
        release = () => { void route.fulfill({ json: { err: 'ok', config: configuration, scenes: configuration.scenes } }); };
    });
    await page.getByRole('button', { name: '刷新', exact: true }).click();
    const progress = page.getByRole('progressbar', { name: '加载中...', exact: true });
    await expect(progress).toBeAttached();
    await expect(progress).toBeVisible();
    const animations = await progress.locator('.v-progress-linear__indeterminate').evaluateAll(elements => elements.map(element => getComputedStyle(element).animationName));
    expect(animations.length).toBeGreaterThan(0);
    expect(animations.every(animation => animation === 'none')).toBe(true);
    await expect.poll(() => Boolean(release)).toBe(true);
    release!();
    await expect(page.locator('#solve-challenge')).toBeVisible();
});
