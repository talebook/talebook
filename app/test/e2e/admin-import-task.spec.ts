import { test, expect } from '@playwright/test';
import { mdiWeatherNight } from '@mdi/js';

test('stop task by keyboard, retain results, and allow retry at narrow width', async ({ page, request }, testInfo) => {
    await request.post(`${process.env.MOCK_API_URL || 'http://127.0.0.1:8080'}/_test/reset`, { data: { installed: true } });
    let task = { active: true, kind: 'scan', cancelled: false, processed: 12, failed: 1 };
    let failCancel = true;
    await page.route('**/api/admin/import/task', async route => {
        if (route.request().method() === 'DELETE') {
            if (failCancel) return route.fulfill({ json: { err: 'error', msg: '停止失败，请重试' } });
            // Accepting cancellation leaves the task active until the next poll sees it finish.
            task = { ...task, cancelled: true };
        }
        return route.fulfill({ json: { err: 'ok', task } });
    });
    await page.setViewportSize({ width: 1440, height: 900 });
    page.on('pageerror', error => console.error(error.message));
    await page.goto('/admin/imports', { waitUntil: 'domcontentloaded' });
    await expect(page.locator('.loading-page')).toBeHidden({ timeout: 45000 });
    const stop = page.getByRole('button', { name: '停止当前任务' });
    await expect(stop).toBeVisible({ timeout: 45_000 });
    await expect(page.getByText('已处理 12 项，失败 1 项')).toBeVisible();
    await stop.focus();
    await page.keyboard.press('Enter');
    await expect(page.getByText('停止失败，请重试')).toBeVisible();
    await page.getByRole('button', { name: '关闭', exact: true }).click();
    await expect(page.getByRole('dialog')).toBeHidden();
    await expect(stop).toBeEnabled();
    failCancel = false;
    await stop.focus();
    await page.keyboard.press('Space');
    await expect(page.getByText('正在停止，当前书籍处理完成后结束。')).toBeVisible();
    await expect(stop).toBeDisabled();
    await page.screenshot({ path: testInfo.outputPath('scan-stopping-desktop.png'), fullPage: true });
    task = { ...task, active: false };
    await expect(stop).toBeHidden();
    await expect(page.getByText(/任务已停止，已完成结果保留/)).toBeVisible();
    await page.setViewportSize({ width: 320, height: 760 });
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.getByRole('banner').getByRole('button').filter({
        has: page.locator(`path[d="${mdiWeatherNight}"]`),
    }).click();
    await expect(page.locator('.v-application')).toHaveClass(/v-theme--dark/);
    // Let the existing theme transition settle before capturing colors.
    await page.waitForTimeout(400);
    await expect(page.getByRole('button', { name: '扫描书籍' })).toBeEnabled();
    const region = page.getByRole('status').filter({ hasText: '任务已停止' });
    const bounds = await region.boundingBox();
    expect(bounds?.width).toBeLessThanOrEqual(320);
    await page.screenshot({ path: testInfo.outputPath('scan-stopped-mobile.png'), fullPage: true });
    await page.route('**/api/admin/scan/run', async route => {
        task = { active: true, kind: 'scan', cancelled: false, processed: 0, failed: 0 };
        await route.fulfill({ json: { err: 'ok' } });
    });
    await page.getByRole('button', { name: '扫描书籍' }).click();
    await expect(page.getByText('已处理 0 项，失败 0 项')).toBeVisible();
    await expect(stop).toBeEnabled();
    task = { ...task, active: false, processed: 3 };
    await expect(page.getByText('任务已完成，已处理 3 项，失败 0 项；请查看下方扫描记录。')).toBeVisible();
    await expect(stop).toBeHidden();
});

test('configure and retry mailbox pull, then review email attachments', async ({ page, request }, testInfo) => {
    await request.post(`${process.env.MOCK_API_URL || 'http://127.0.0.1:8080'}/_test/reset`, { data: { installed: true } });
    let settings = { enabled: false, host: '', port: 993, username: '', has_password: false, error: '' };
    let pullAttempts = 0;
    let approveAttempts = 0;
    let rows = [];
    await page.route('**/api/admin/import/email/settings', async route => {
        if (route.request().method() === 'POST') {
            const { password, ...saved } = route.request().postDataJSON();
            expect(password).toBe('mail-app-password');
            settings = { ...saved, has_password: true, error: '' };
        }
        await route.fulfill({ json: { err: 'ok', settings } });
    });
    await page.route('**/api/admin/import/email/pull', async route => {
        settings.error = ++pullAttempts === 1 ? 'mailbox' : '';
        if (pullAttempts === 2) {
            rows = ['approve.epub', 'reject.txt'].map((filename, id) => ({
                id, hash: String(id), title: filename, author: '', book_id: 0, status: 'email_pending',
                data: { email: { filename, sender: 'reader@example.org', size: 1024 } },
            }));
        }
        await route.fulfill({ json: { err: 'ok', settings } });
    });
    await page.route('**/api/admin/scan/list?**', async route => {
        const filter = new URL(route.request().url()).searchParams.get('filter');
        const pending = rows.filter(row => row.status === 'email_pending');
        const failed = rows.filter(row => row.status === 'failed');
        const done = rows.filter(row => row.status === 'imported');
        const rejected = rows.filter(row => row.status === 'email_rejected');
        const items = { todo: pending, failed, done, rejected }[filter] || rows;
        await route.fulfill({ json: {
            err: 'ok', items, total: items.length, scan_dir: '/data/books/imports',
            summary: { todo: pending.length, done: done.length, failed: failed.length, rejected: rejected.length },
        } });
    });
    await page.route('**/api/admin/import/email/review', async route => {
        const { hash, action } = route.request().postDataJSON();
        const row = rows.find(row => row.hash === hash);
        row.status = action === 'reject' ? 'email_rejected' : ++approveAttempts === 1 ? 'failed' : 'imported';
        row.data.email_error = row.status === 'failed' ? 'content_conflict' : null;
        await route.fulfill({ json: {
            err: row.status === 'failed' ? 'email_import.content_conflict' : 'ok', status: row.status,
        } });
    });

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto('/admin/imports', { waitUntil: 'domcontentloaded' });
    const mailButton = page.getByRole('button', { name: '邮箱收书', exact: true });
    await expect(mailButton).toBeVisible({ timeout: 75_000 });
    await mailButton.press('Enter');
    const dialog = page.getByRole('dialog', { name: '邮箱收书' });
    await dialog.getByLabel('IMAP 服务器').fill('imap.example.org');
    await dialog.getByLabel('邮箱账号').fill('books');
    await dialog.getByLabel('IMAP 密码或应用专用密码').fill('mail-app-password');
    await dialog.getByLabel('启用定时拉取', { exact: true }).check();
    await dialog.getByRole('button', { name: '保存设置' }).click();
    await expect(dialog.getByLabel('IMAP 密码或应用专用密码')).toHaveValue('');
    await dialog.getByRole('button', { name: '立即拉取' }).click();
    await expect(dialog.getByText(/无法读取收件箱/)).toBeVisible();
    await page.setViewportSize({ width: 320, height: 800 });
    expect((await dialog.boundingBox()).width).toBeLessThanOrEqual(320);
    await page.screenshot({ path: testInfo.outputPath('email-import-pull-failed-mobile.png') });
    await dialog.getByRole('button', { name: '重试拉取' }).click();
    await expect(dialog).toBeHidden();
    await expect(mailButton).toBeFocused();
    await page.setViewportSize({ width: 1440, height: 900 });
    await expect(page.getByText('邮件发件人 reader@example.org · 1 KiB')).toHaveCount(2);
    await page.screenshot({ path: testInfo.outputPath('email-import-review-desktop.png') });

    page.once('dialog', confirmation => confirmation.accept());
    await page.getByRole('row').filter({ hasText: 'reject.txt' }).getByRole('button', { name: '拒绝', exact: true }).click();
    await page.getByRole('row').filter({ hasText: 'approve.epub' }).getByRole('button', { name: '批准入库' }).click();
    await expect(page.getByText('书库已有同名同格式的不同文件。邮件附件已保留，处理冲突后可重试。')).toBeVisible();
    await page.getByRole('dialog').getByRole('button', { name: '关闭' }).click();
    await page.getByRole('tab', { name: /失败/ }).click();
    await expect(page.getByText('附件内容冲突', { exact: true })).toBeVisible();
    await page.getByRole('button', { name: '重试入库' }).click();
    await expect.poll(() => approveAttempts).toBe(2);
    await page.getByRole('tab', { name: /已拒绝/ }).click();
    await expect(page.getByText('已拒绝', { exact: true })).toBeVisible();
});

test('keeps the current page after an older refresh completes during batch import', async ({ page, request }) => {
    await request.post(`${process.env.MOCK_API_URL || 'http://127.0.0.1:8080'}/_test/reset`, { data: { installed: true } });
    await page.route('**/api/admin/import/task', route => route.fulfill({ json: {
        err: 'ok', task: { active: true, kind: 'import', cancelled: false, processed: 12, failed: 0 },
    } }));
    const local = { id: 1, hash: 'local', path: 'batch-page-one.txt', title: 'First page', status: 'ready', book_id: 0 };
    const mail = {
        id: 101, hash: 'mail', title: 'Second page', status: 'email_pending', book_id: 0,
        data: { email: { filename: 'second-page.epub', sender: 'reader@example.org', size: 1024 } },
    };
    let holdRefresh = false;
    let markRefreshStarted: () => void;
    let releaseRefresh: () => void;
    const refreshStarted = new Promise<void>(resolve => { markRefreshStarted = resolve; });
    const refreshGate = new Promise<void>(resolve => { releaseRefresh = resolve; });
    await page.route('**/api/admin/scan/list?**', async route => {
        const onFirstPage = new URL(route.request().url()).searchParams.get('page') !== '2';
        let item = onFirstPage ? local : mail;
        if (onFirstPage && holdRefresh) {
            holdRefresh = false;
            markRefreshStarted();
            await refreshGate;
            item = { ...local, path: 'late-page-one.txt' };
        }
        await route.fulfill({ json: {
            err: 'ok', items: [item], total: 101, scan_dir: '/data/books/imports',
            summary: { todo: 101, done: 0, failed: 0 },
        } });
    });

    await page.goto('/admin/imports', { waitUntil: 'domcontentloaded' });
    await expect(page.getByText(local.path, { exact: true })).toBeVisible({ timeout: 75_000 });
    await expect(page.getByText('已处理 12 项，失败 0 项')).toBeVisible();
    holdRefresh = true;
    try {
        await page.getByRole('button', { name: '刷新', exact: true }).click();
        await refreshStarted;
        await page.getByRole('button', { name: /下一页|Next page/ }).click();
        await expect(page.getByText(mail.data.email.filename, { exact: true })).toBeVisible();
        const staleResponse = page.waitForResponse(response =>
            response.url().includes('/api/admin/scan/list?') && new URL(response.url()).searchParams.get('page') === '1');
        releaseRefresh();
        await (await staleResponse).finished();
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        await expect(page.getByText(mail.data.email.filename, { exact: true })).toBeVisible();
        await expect(page.getByText('late-page-one.txt', { exact: true })).toHaveCount(0);
    } finally {
        releaseRefresh();
    }
});

test('refreshes committed attachments after a scheduled pull partially fails', async ({ page, request }) => {
    await request.post(`${process.env.MOCK_API_URL || 'http://127.0.0.1:8080'}/_test/reset`, { data: { installed: true } });
    await page.clock.install();
    let partialFailure = false;
    const candidate = {
        id: 1, hash: 'mail-candidate', title: 'First book', author: '', book_id: 0, status: 'email_pending',
        data: { email: { filename: 'first.epub', sender: 'reader@example.org', size: 1024 } },
    };
    await page.route('**/api/admin/import/email/settings', route => route.fulfill({ json: {
        err: 'ok',
        settings: {
            enabled: true, host: 'imap.example.org', port: 993, username: 'books', has_password: true,
            last_pull_at: null,
            queue_revision: partialFailure ? 1 : 0,
            error: partialFailure ? 'mailbox' : null,
        },
    } }));
    await page.route('**/api/admin/scan/list?**', route => route.fulfill({ json: {
        err: 'ok', items: partialFailure ? [candidate] : [], total: partialFailure ? 1 : 0,
        scan_dir: '/data/books/imports',
        summary: { todo: partialFailure ? 1 : 0, done: 0, failed: 0, rejected: 0 },
    } }));

    const initialStatus = page.waitForResponse('**/api/admin/import/email/settings');
    const initialList = page.waitForResponse('**/api/admin/scan/list?**');
    await page.goto('/admin/imports', { waitUntil: 'domcontentloaded' });
    await Promise.all([initialStatus, initialList]);
    await expect(page.getByRole('button', { name: '邮箱收书', exact: true })).toBeVisible();
    await expect(page.getByText(candidate.data.email.filename, { exact: true })).toHaveCount(0);

    partialFailure = true;
    await page.clock.fastForward(15_000);
    await expect(page.getByRole('button', { name: '邮箱收书拉取失败', exact: true })).toBeVisible();
    await expect(page.getByText(candidate.data.email.filename, { exact: true })).toBeVisible();
});
