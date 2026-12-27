import { test, expect, type Page } from '@playwright/test';
import { mdiChevronRight, mdiFolderOutline } from '@mdi/js';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const mockDir = path.join(__dirname, 'mocks');
const books = JSON.parse(fs.readFileSync(path.join(mockDir, 'books.json'), 'utf-8'));
const book = books[0];
const mockApiUrl = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

// Exercise Vue Router's in-place route change with the previous book page still mounted.
const navigateWithinApp = async (page: Page, target: string) => {
    await page.evaluate((path) => {
        const currentState = window.history.state || {};
        const nextState = {
            ...currentState,
            back: `${window.location.pathname}${window.location.search}${window.location.hash}`,
            current: path,
            forward: null,
            position: Number(currentState.position || 0) + 1,
            replaced: false,
            scroll: null,
        };
        window.history.pushState(nextState, '', path);
        window.dispatchEvent(new PopStateEvent('popstate', { state: nextState }));
    }, target);
};

test.describe('Shelf', () => {
    test.beforeEach(async ({ request }) => {
        await request.post(`${mockApiUrl}/_test/reset`, {
            data: { installed: true }
        });
    });

    test('shows empty shelf and listed books', async ({ page, request }) => {
        await page.goto('/user/shelf');
        await expect(page.getByText('书架上还没有书，快去加入吧！')).toBeVisible();

        await request.post(`${mockApiUrl}/api/book/${book.id}/shelf`, {
            data: { shelf: true }
        });

        await page.goto('/user/shelf');
        await expect(page.getByText(book.title).first()).toBeVisible();
        await expect(page.locator(`a[href="/book/${book.id}"]`).first()).toBeVisible();
        await expect(page.getByTestId('book-card-title').first()).toHaveCSS('-webkit-line-clamp', '2');
        await expect(page.getByTestId('book-card-text').first()).toHaveCSS('padding-left', '12px');
        await expect(page.getByTestId('book-card-summary')).toHaveCount(0);
    });

    test('browses imported folders with the same name under different parents', async ({ page }, testInfo) => {
        const literature = { id: 1, name: '文学' };
        const technology = { id: 2, name: '技术' };
        const literatureCollection = { id: 3, name: '文集' };
        const technologyCollection = { id: 4, name: '文集' };
        const responses = new Map([
            ['0', { folders: [literature, technology], trail: [], books: [] }],
            ['1', { folders: [literatureCollection], trail: [literature], books: [] }],
            ['2', { folders: [technologyCollection], trail: [technology], books: [] }],
            ['3', { folders: [], trail: [literature, literatureCollection], books: [books[0]] }],
            ['4', { folders: [], trail: [technology, technologyCollection], books: [books[1]] }],
        ]);
        await page.route(/\/api\/shelf\?folder=/, async route => {
            const id = new URL(route.request().url()).searchParams.get('folder') || '';
            await route.fulfill({ json: { err: 'ok', ...responses.get(id) } });
        });

        await page.goto('/me/shelf', { waitUntil: 'domcontentloaded' });
        await page.getByRole('link', { name: '导入分类' }).press('Enter');
        const literatureLink = page.getByRole('link', { name: '文学', exact: true });
        await expect(literatureLink.locator('svg path').first()).toHaveAttribute('d', mdiFolderOutline);
        await literatureLink.click();
        await page.getByRole('link', { name: '文集', exact: true }).click();
        await expect(page.getByTestId('book-card-title').filter({ hasText: books[0].title })).toBeVisible();
        await expect(page.getByRole('link', { name: '文学', exact: true })).toBeVisible();
        await expect(page.getByRole('navigation', { name: '分类路径' }).locator('svg path'))
            .toHaveAttribute('d', mdiChevronRight);

        await page.getByRole('link', { name: '导入分类' }).click();
        await page.getByRole('link', { name: '技术', exact: true }).click();
        await page.getByRole('link', { name: '文集', exact: true }).click();
        await expect(page).toHaveURL(/folder=4$/);
        await expect(page.getByTestId('book-card-title').filter({ hasText: books[1].title })).toBeVisible();
        await expect(page.getByTestId('book-card-title').filter({ hasText: books[0].title })).toHaveCount(0);
        await page.reload();
        await expect(page.getByTestId('book-card-title').filter({ hasText: books[1].title })).toBeVisible();
        await page.screenshot({ path: testInfo.outputPath('imported-folders.png') });
        await page.getByRole('navigation', { name: '我的书架' }).getByRole('link', { name: '我的书架' }).click();
        await expect(page.getByText('书架上还没有书，快去加入吧！')).toBeVisible();
    });

    test('restores shelf state after reloading book detail', async ({ page, request }) => {
        await page.goto(`/book/${book.id}`);
        await expect(page.getByText(book.title).first()).toBeVisible({ timeout: 15_000 });

        const addButton = page.getByTestId('metadata-reading-option-wanted');
        await expect(addButton).toBeVisible();
        const shelfResponse = page.waitForResponse(resp => resp.url().includes(`/api/book/${book.id}/shelf`) && resp.request().method() === 'POST');
        await addButton.evaluate((el: HTMLElement) => el.click());
        await shelfResponse;

        await expect(page.getByTestId('metadata-shelf-action')).toBeVisible();
        await expect(addButton).toHaveAttribute('aria-pressed', 'true');
        const rsp = await request.get(`${mockApiUrl}/api/shelf`);
        const data = await rsp.json();
        expect(data.books.some((item: { id: number }) => item.id === book.id)).toBe(true);

        await page.reload();
        await expect(page.getByTestId('metadata-shelf-action')).toBeVisible();
        await expect(page.getByTestId('metadata-reading-option-wanted')).toHaveAttribute('aria-pressed', 'true');
    });

    test('restores reading state after reload and keeps books independent', async ({ page }) => {
        await page.goto(`/book/${book.id}`);
        await expect(page.getByText(book.title).first()).toBeVisible({ timeout: 15_000 });

        const setReadingButton = page.getByTestId('metadata-reading-option-reading');
        await expect(setReadingButton).toBeVisible();
        const readingResponse = page.waitForResponse(resp => resp.url().includes(`/api/book/${book.id}/readstate`) && resp.request().method() === 'POST');
        await setReadingButton.evaluate((el: HTMLElement) => el.click());
        await readingResponse;

        await expect(setReadingButton).toHaveAttribute('aria-pressed', 'true');
        await expect(page.getByTestId('metadata-reading-option-finished')).toHaveAttribute('aria-pressed', 'false');

        await page.reload();
        await expect(page.getByTestId('metadata-reading-option-reading')).toHaveAttribute('aria-pressed', 'true');
        await expect(page.getByTestId('metadata-reading-option-finished')).toHaveAttribute('aria-pressed', 'false');

        await navigateWithinApp(page, '/book/2');
        await expect(page).toHaveURL(/\/book\/2$/);
        await expect(page.getByText(books[1].title).first()).toBeVisible();
        await expect(page.getByTestId('metadata-reading-option-reading')).toHaveAttribute('aria-pressed', 'false');
        await expect(page.getByTestId('metadata-shelf-action')).toHaveCount(0);
    });
});
