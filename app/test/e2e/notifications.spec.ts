import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test('updates the notification bell and open list across browser sessions', async ({ page, browser }) => {
    const sender = await browser.newContext({ baseURL: mockApi });
    try {
        await sender.request.post('/_test/reset', { data: { installed: true, loggedIn: true } });

        await page.clock.install();
        await page.goto('/library/apps');
        await expect(page.getByRole('button', { name: '语言' })).toBeVisible();
        const bell = page.getByRole('button', { name: '站内通知' });
        await expect(bell).toHaveCount(0);

        let navigations = 0;
        page.on('framenavigated', frame => {
            if (frame === page.mainFrame()) navigations++;
        });
        const saveSettings = async (nickname: string) => {
            const response = await sender.request.post('/api/user/update', { data: { nickname } });
            expect(await response.json()).toMatchObject({ err: 'ok' });
            await page.clock.runFor(10_000);
        };

        await saveSettings('First update');
        await expect(bell).toBeVisible();
        await bell.click();
        const notices = page.getByText('Settings saved.', { exact: true });
        await expect(notices).toHaveCount(1);

        await saveSettings('Second update');
        await expect(notices).toHaveCount(2);
        await expect(notices.last()).toBeVisible();
        await expect(page.getByRole('status').filter({ hasText: '2 条未读站内通知' })).toHaveCount(1);

        const response = await sender.request.get('/api/user/messages');
        const { messages } = await response.json();
        expect(messages).toHaveLength(2);
        const markedRead = await sender.request.post('/api/user/messages', { data: { id: messages[0].id } });
        expect(await markedRead.json()).toMatchObject({ err: 'ok' });
        await page.clock.runFor(10_000);
        await expect(notices).toHaveCount(1);
        await expect(bell).toBeVisible();

        await page.getByRole('button', { name: '好的', exact: true }).click();
        await expect(bell).toHaveCount(0);
        await expect(notices).toHaveCount(0);
        expect(navigations).toBe(0);
    } finally {
        await sender.close();
    }
});
