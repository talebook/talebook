import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';
const emptyGroup = { legend: '其他', tags: [] };

test('shows the empty-library message when no books are visible', async ({ page, request }) => {
    const response = await request.post(`${mockApi}/_test/reset`, {
        data: { bookNav: { visible_books_count: 0, navs: [emptyGroup] } },
    });
    expect(response.ok()).toBeTruthy();

    await page.goto('/nav');
    await expect(page.getByRole('heading', { name: '本书库暂无藏书' })).toBeVisible();
    await expect(page.getByText('请先添加书籍到书库')).toBeVisible();
    await expect(page.getByRole('heading', { name: '暂无标签' })).toHaveCount(0);
});

test('shows only the no-tags message when books are visible but have no tags', async ({ page, request }) => {
    const response = await request.post(`${mockApi}/_test/reset`, {
        data: { bookNav: { visible_books_count: 3, navs: [emptyGroup] } },
    });
    expect(response.ok()).toBeTruthy();

    await page.goto('/nav');
    const emptyState = page.locator('.empty-state');
    await expect(emptyState.getByRole('heading', { name: '暂无标签', exact: true })).toBeVisible();
    await expect(emptyState).toHaveText('暂无标签');
    await expect(emptyState.getByRole('link')).toHaveCount(0);
    await expect(emptyState.getByRole('button')).toHaveCount(0);
    await expect(page.getByRole('heading', { name: '本书库暂无藏书' })).toHaveCount(0);
    await expect(page.getByRole('heading', { name: '其他', exact: true })).toHaveCount(0);
});

test('shows tag groups and counts for a mixed library', async ({ page, request }) => {
    const response = await request.post(`${mockApi}/_test/reset`, {
        data: {
            bookNav: {
                visible_books_count: 3,
                navs: [
                    { legend: '文学', tags: [{ name: '小说', count: 2 }] },
                    { legend: '其他', tags: [{ name: 'TB588', count: 1 }] },
                ],
            },
        },
    });
    expect(response.ok()).toBeTruthy();

    await page.goto('/nav');
    await expect(page.getByRole('heading', { name: '文学' })).toBeVisible();
    await expect(page.getByRole('link', { name: '小说 (2)' })).toHaveAttribute('href', '/tag/%E5%B0%8F%E8%AF%B4');
    await expect(page.getByRole('link', { name: 'TB588 (1)' })).toBeVisible();
    await expect(page.locator('.empty-state')).toHaveCount(0);
});
