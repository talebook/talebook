import { test, expect, type Locator, type Page } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

function loginPrompt(page: Page) {
    return page.locator('.login-prompt .v-overlay__content');
}

async function signIn(form: Locator) {
    await form.getByLabel('用户名').fill('admin');
    await form.getByLabel('密码').fill('admin');
    await form.getByRole('button', { name: '登录', exact: true }).click();
}

test.describe('Login and return to the source page', () => {
    test.beforeEach(async ({ request }) => {
        await request.post(`${mockApi}/_test/reset`, { data: { installed: true, loggedIn: false } });
    });

    test('redirects a protected page to login and returns with its query and fragment', async ({ page }) => {
        const source = '/me/shelf?tag=a%26b&tab=reading#books';
        await page.goto(source);

        await expect(page).toHaveURL(url =>
            url.pathname === '/login' && url.searchParams.get('redirect') + url.hash === source,
        );
        await expect(loginPrompt(page)).toHaveCount(0);
        await expect(page.getByText('查看个人书架和扫描导入的分类。')).toHaveCount(0);

        await signIn(page.locator('.login-container'));

        await expect(page).toHaveURL(url => url.pathname + url.search + url.hash === source);
        await expect(page.getByText('查看个人书架和扫描导入的分类。')).toBeVisible();
        await expect(page.getByTestId('header-login')).toHaveCount(0);
    });

    test('allows browser Back from login to the previous page', async ({ page }) => {
        await page.goto('/library/apps');
        await page.goto('/me/shelf');
        await expect(page).toHaveURL(url => url.pathname === '/login');

        await page.goBack();

        await expect(page).toHaveURL(/\/library\/apps$/);
        await expect(loginPrompt(page)).toBeHidden();
    });

    test('opens from the header without leaving the current page', async ({ page }) => {
        await page.goto('/library/apps');
        await expect(page.getByText('登录后可查看当前实例的连接地址和服务状态。')).toBeVisible();

        await page.getByTestId('header-login').click();
        await expect(loginPrompt(page)).toBeVisible();
        await expect(page).toHaveURL(/\/library\/apps$/);

        await page.getByTestId('login-prompt-close').click();
        await expect(loginPrompt(page)).toBeHidden();
        await expect(page).toHaveURL(/\/library\/apps$/);

        await page.getByTestId('header-login').click();
        await signIn(loginPrompt(page));
        await expect(loginPrompt(page)).toBeHidden();
        await expect(page).toHaveURL(/\/library\/apps$/);
        await expect(page.getByText('登录后可查看当前实例的连接地址和服务状态。')).toHaveCount(0);
    });

    test('returns to the page that made an API call requiring login', async ({ page }) => {
        const source = '/library/apps?tab=opds#webdav';
        await page.route('**/api/user/messages', route => route.fulfill({
            json: { err: 'user.need_login', msg: '请先登录' },
        }));

        await page.goto(source);

        await expect(page).toHaveURL(url =>
            url.pathname === '/login' && url.searchParams.get('redirect') === source,
        );
        await expect(loginPrompt(page)).toHaveCount(0);

        await page.unroute('**/api/user/messages');
        await signIn(page.locator('.login-container'));
        await expect(page).toHaveURL(url => url.pathname + url.search + url.hash === source);
    });

    test('redirects a page that discovers it needs login during data loading', async ({ page }) => {
        await page.route('**/api/admin/log?*', route => route.fulfill({
            json: { err: 'user.need_login', msg: '请先登录' },
        }));

        await page.goto('/admin/logs');
        await expect(page).toHaveURL(url =>
            url.pathname === '/login' && url.searchParams.get('redirect') === '/admin/logs',
        );
        await expect(page.locator('.login-container')).toBeVisible();
    });

    test('returns focus to the control that opened the prompt', async ({ page }) => {
        await page.goto('/library/apps');
        const trigger = page.getByTestId('header-login');
        await trigger.focus();
        await page.keyboard.press('Enter');
        await expect(loginPrompt(page).getByLabel('用户名')).toBeFocused();

        await page.keyboard.press('Escape');
        await expect(loginPrompt(page)).toBeHidden();
        await expect(trigger).toBeFocused();
    });

    test('returns to the address in a legacy next link', async ({ page }) => {
        await page.goto('/login?next=/me/shelf');
        await expect(loginPrompt(page)).toHaveCount(0);
        await page.getByTestId('header-login').click();
        await expect(loginPrompt(page)).toHaveCount(0);

        await signIn(page.locator('.login-container'));

        await expect(page).toHaveURL(/\/me\/shelf$/);
        await expect(page.getByText('查看个人书架和扫描导入的分类。')).toBeVisible();
    });

    test('returns an existing session directly to the requested page', async ({ page, request }) => {
        await request.post(`${mockApi}/_test/reset`, { data: { installed: true, loggedIn: true } });
        await page.goto('/login?redirect=%2Fme%2Fshelf');
        await expect(page).toHaveURL(/\/me\/shelf$/);
    });

    test('passes the return address through the social login completion page', async ({ page }) => {
        await page.route('**/api/user/info', async route => {
            const response = await route.fetch();
            const data = await response.json();
            data.sys.socials = [{ value: 'github', text: 'GitHub' }];
            await route.fulfill({ response, json: data });
        });
        const source = '/me/shelf?tag=a%26b&tab=all#books';
        await page.goto('/login?' + new URLSearchParams({ redirect: source }));

        const link = page.locator('.login-container').getByRole('link', { name: 'GitHub', exact: true });
        await expect(link).toBeVisible();
        const authUrl = new URL((await link.getAttribute('href'))!, page.url());
        expect(authUrl.pathname).toBe('/auth/login/github');
        const callback = new URL(authUrl.searchParams.get('next')!, page.url());
        expect(callback.pathname).toBe('/api/done/');
        expect(callback.searchParams.get('redirect')).toBe(source);
    });
});
