import { expect, test } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test.beforeEach(async ({ page, request }) => {
    await request.post(`${mockApi}/_test/reset`, { data: { installed: true } });
    await page.context().clearCookies();
});

test('explores related books by metadata dimension and returns to the previous level', async ({ page }) => {
    await page.goto('/book/1');
    await page.getByTestId('book-action-explore').click();

    await expect(page.getByTestId('book-explore-dialog')).toBeVisible();
    for (const dimension of ['author', 'publisher', 'tag', 'series']) {
        await expect(page.getByTestId(`book-explore-value-${dimension}`).first()).toBeVisible();
    }
    await expect(page.getByTestId('book-explore-back')).toHaveCount(0);

    await page.getByTestId('book-explore-value-series').click();
    await expect(page.getByTestId('book-explore-dimension')).toContainText('新经典文库');
    await expect(page.getByTestId('book-explore-book')).toHaveCount(2);
    await expect(page.getByTestId('book-explore-dialog').getByText('霍乱时期的爱情')).toBeVisible();

    // Walk one level deeper from a related book, then come back.
    await page.getByTestId('book-explore-open-2').click();
    await expect(page.getByTestId('book-explore-current')).toContainText('霍乱时期的爱情');
    await page.getByTestId('book-explore-value-author').click();
    await expect(page.getByTestId('book-explore-book')).toHaveCount(2);
    await page.getByTestId('book-explore-back').click();
    await expect(page.getByTestId('book-explore-value-author')).toBeVisible();
    await page.getByTestId('book-explore-back').click();
    await expect(page.getByTestId('book-explore-book')).toHaveCount(2);
});

test('opens a related book detail page from the exploration panel', async ({ page }) => {
    await page.goto('/book/1');
    await page.getByTestId('book-action-explore').click();
    await page.getByTestId('book-explore-value-series').click();
    await page.getByTestId('book-explore-book').first().click();

    await expect(page).toHaveURL(/\/book\/2$/);
});

test('shows the empty state when a dimension has no other visible books', async ({ page }) => {
    await page.route(/\/api\/book\/\d+\/explore\//, route => route.fulfill({
        json: {
            err: 'ok',
            book_id: 1,
            dimension: 'series',
            value: '新经典文库',
            total: 0,
            start: 0,
            size: 12,
            has_more: false,
            books: [],
        },
    }));

    await page.goto('/book/1');
    await page.getByTestId('book-action-explore').click();
    await page.getByTestId('book-explore-value-series').click();

    await expect(page.getByTestId('book-explore-empty')).toBeVisible();
    await expect(page.getByTestId('book-explore-book')).toHaveCount(0);
});

test('shows a retryable error when the exploration request fails', async ({ page }) => {
    let failed = false;
    await page.route(/\/api\/book\/1\/explore$/, async route => {
        if (!failed) {
            failed = true;
            await route.fulfill({ json: { err: 'exception', msg: 'boom' } });
            return;
        }
        await route.continue();
    });

    await page.goto('/book/1');
    await page.getByTestId('book-action-explore').click();
    await expect(page.getByTestId('book-explore-error')).toBeVisible();

    await page.getByTestId('book-explore-retry').click();
    await expect(page.getByTestId('book-explore-value-author')).toBeVisible();
    await expect(page.getByTestId('book-explore-error')).toHaveCount(0);
});

test.describe('mobile layout', () => {
    test.use({ viewport: { width: 390, height: 844 } });

    test('keeps the exploration panel usable on a narrow screen', async ({ page }) => {
        await page.goto('/book/1');
        await page.getByTestId('book-action-explore').click();
        await page.getByTestId('book-explore-value-tag').first().click();

        await expect(page.getByTestId('book-explore-book')).toHaveCount(2);
        const panel = await page.getByTestId('book-explore-dialog').boundingBox();
        expect(panel?.width ?? 0).toBeLessThanOrEqual(390);
    });
});
