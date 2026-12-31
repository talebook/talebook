
import { test, expect } from '@playwright/test';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const mockDir = path.join(__dirname, 'mocks');
const books = JSON.parse(fs.readFileSync(path.join(mockDir, 'books.json'), 'utf-8'));
const bookId = books[0].id;
const apiBook = JSON.parse(fs.readFileSync(path.join(mockDir, `api_book_${bookId}.json`), 'utf-8'));
const apiRecent = JSON.parse(fs.readFileSync(path.join(mockDir, 'api_recent.json'), 'utf-8'));
const mockApiUrl = process.env.MOCK_API_URL || 'http://127.0.0.1:8080';

test.describe('Book Detail Page', () => {
    test.beforeEach(async ({ page, request }) => {
        await request.post(`${mockApiUrl}/_test/reset`, {
            data: { installed: true },
        });
        await page.context().clearCookies();
        await page.addInitScript(() => {
            window.localStorage.removeItem('talebook.activeTheme');
        });
    });

    for (const format of ['djvu', 'uvz']) {
        test(`downloads ${format} with online reading disabled`, async ({ page }) => {
            test.setTimeout(90_000);
            await page.goto('/');
            await expect(page.locator(`a[href="/book/${bookId}"]`).first()).toBeVisible({ timeout: 45_000 });
            await page.route(`**/api/book/${bookId}`, async route => {
                await route.fulfill({ json: {
                    ...apiBook,
                    book: {
                        ...apiBook.book,
                        media_type: 'unknown',
                        online_readable: false,
                        files: [{ format, size: 1024, href: `/api/book/${bookId}.${format}`, online_readable: false }],
                    },
                } });
            });
            // Navigate in the browser so Playwright can intercept the book-detail request.
            await page.locator(`a[href="/book/${bookId}"]`).first().click();
            await expect(page.getByTestId('online-reading-unsupported')).toBeDisabled({ timeout: 15_000 });
            await expect(page.getByTestId('open-online-reader')).toHaveCount(0);
            await page.getByTestId('book-action-download').click();
            await expect(page.getByTestId('book-download-dialog').locator(`a[href="/api/book/${bookId}.${format}"]`)).toContainText(format);
            await page.getByTestId('book-download-dialog').getByRole('button', { name: '关闭' }).click();
            await expect(page.getByTestId('book-download-dialog')).toBeHidden();
            await page.getByTestId('book-action-section').screenshot({ path: `test-results/scanned-${format}-desktop.png`, animations: 'disabled' });
            await page.setViewportSize({ width: 375, height: 812 });
            await expect(page.getByTestId('book-action-download')).toBeVisible();
            await expect(page.getByTestId('online-reading-unsupported')).toBeDisabled();
            await page.getByTestId('book-action-section').screenshot({ path: `test-results/scanned-${format}-mobile.png`, animations: 'disabled' });
        });
    }

    test('offers WebP alongside the existing cover formats in the edit page', async ({ page }) => {
        await page.goto(`/book/${bookId}/edit`);
        const picker = page.locator('input[type="file"]');
        await expect(picker).toHaveAttribute('accept', /image\/jpeg, image\/png, image\/gif, image\/webp/);
        await expect(page.getByText('支持 JPG、PNG、GIF、WebP 格式，大小不超过 5 MB')).toBeVisible({ timeout: 15_000 });
    });

    test('manages and opens linked editions', async ({ page }, testInfo) => {
        const second = books.find(book => book.id !== bookId);
        const candidate = {
            id: second.id, title: second.title, authors: second.authors || [], publisher: second.publisher || '',
        };
        let linked = false;
        await page.route(`**/api/book/${bookId}/versions/candidates?*`, route => route.fulfill({
            json: { err: 'ok', books: [candidate] },
        }));
        await page.route(`**/api/book/${bookId}/versions`, async (route) => {
            if (route.request().method() === 'POST') {
                expect(route.request().postDataJSON()).toEqual({
                    book_id: candidate.id, source_type: 'original', version_type: 'translation',
                });
                linked = true;
                await route.fulfill({ json: { err: 'ok' } });
                return;
            }
            await route.fulfill({ json: {
                err: 'ok', can_edit: true, version_type: linked ? 'original' : null,
                versions: linked ? [{ ...candidate, can_edit: true, version_type: 'translation' }] : [],
            } });
        });
        await page.route(`**/api/book/${bookId}/versions/${candidate.id}`, async (route) => {
            expect(route.request().method()).toBe('DELETE');
            linked = false;
            await route.fulfill({ json: { err: 'ok' } });
        });
        await page.route(`**/api/book/${candidate.id}/versions`, route => route.fulfill({
            json: { err: 'ok', can_edit: false, version_type: 'translation', versions: [] },
        }));

        await page.goto(`/book/${bookId}`);
        const editions = page.getByTestId('book-versions');
        const manageButton = editions.getByRole('button', { name: '管理版本' });
        await manageButton.press('Enter');
        const manager = page.getByRole('dialog', { name: '管理版本' });
        await manager.getByLabel('搜索书名或作者').fill(candidate.title);
        await manager.getByRole('button', { name: '搜索书库' }).click();
        await manager.getByRole('radio', { name: new RegExp(candidate.title.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) }).check();
        await manager.getByRole('combobox', { name: '当前书籍的版本类型' }).press('Enter');
        await page.getByRole('listbox', { name: '当前书籍的版本类型' }).getByRole('option', { name: '原版', exact: true }).click();
        await manager.getByRole('combobox', { name: '所选书籍的版本类型' }).press('Enter');
        await page.getByRole('listbox', { name: '所选书籍的版本类型' }).getByRole('option', { name: '译本', exact: true }).click();
        await manager.getByRole('button', { name: '关联书籍' }).click();
        await expect(manager.getByRole('button', { name: `解除${candidate.title}的关联` })).toBeVisible();
        await manager.screenshot({ path: testInfo.outputPath('editions-manager.png'), animations: 'disabled' });
        await manager.getByRole('button', { name: '关闭', exact: true }).click();
        await expect(manageButton).toBeFocused();
        const version = editions.locator(`a[href="/book/${candidate.id}"]`);
        await expect(version).toContainText('译本');
        await page.setViewportSize({ width: 375, height: 812 });
        await editions.screenshot({ path: testInfo.outputPath('editions-mobile.png'), animations: 'disabled' });
        await version.click();
        await expect(page).toHaveURL(new RegExp(`/book/${candidate.id}$`));
        await expect(page.getByRole('heading', { level: 1, name: candidate.title })).toBeVisible();
        await page.goBack();
        await page.setViewportSize({ width: 320, height: 740 });
        await manageButton.click();
        await expect(manager).toBeVisible();
        expect(await manager.locator('.v-card').evaluate(card => card.scrollWidth - card.clientWidth)).toBeLessThanOrEqual(1);
        await manager.getByRole('button', { name: `解除${candidate.title}的关联` }).click();
        await manager.getByRole('button', { name: '解除关联', exact: true }).click();
        await manager.getByRole('button', { name: '关闭', exact: true }).click();
        await expect(version).toHaveCount(0);
    });

    test('displays book details', async ({ page }) => {
        await page.goto(`/book/${bookId}`);

        // Check title
        await expect(page.getByText(apiBook.book.title).first()).toBeVisible({ timeout: 15_000 });

        // Check author
        if (apiBook.book.authors && apiBook.book.authors.length > 0) {
        // Author might be in a chip or text
            await expect(page.getByText(apiBook.book.authors[0]).first()).toBeVisible();
        }

        // Check publisher
        if (apiBook.book.publisher) {
            await expect(page.getByText(apiBook.book.publisher).first()).toBeVisible();
        }

        // Check title aliases stay in the structured metadata area after merging upstream changes.
        if (apiBook.book.aliases && apiBook.book.aliases.length > 0) {
            const aliasesRow = page.getByTestId('book-aliases-row');
            await expect(aliasesRow).toContainText('又名');
            await expect(aliasesRow.getByRole('link', { name: apiBook.book.aliases[0] })).toHaveAttribute(
                'href',
                `/search?name=${encodeURIComponent(apiBook.book.aliases[0])}`,
            );
        }
    
        // Check reading button（“阅读”按钮，exact 避免匹配“在线阅读”菜单项）
        await expect(page.getByText('阅读', { exact: true })).toBeVisible();
    
        // Check download button (dialog trigger)
        await expect(page.getByText('下载').first()).toBeVisible();
    });

    test('opens the existing download dialog from a format value chip', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

        const formatChip = page.getByTestId('book-format-epub');
        await expect(formatChip).toHaveAttribute('role', 'button');
        await expect(formatChip).toHaveAccessibleName('下载 epub');
        await formatChip.click();
        const dialog = page.getByTestId('book-download-dialog');
        await expect(dialog).toBeVisible();
        for (const file of apiBook.book.files) {
            await expect(dialog.locator(`a[href="${file.href}"]`)).toContainText(file.format);
        }
        await dialog.getByRole('button', { name: '关闭' }).click();
        await expect(dialog).toBeHidden();

        await formatChip.focus();
        await page.keyboard.press('Enter');
        await expect(dialog).toBeVisible();
    });

    test('returns guests to the book page when downloading requires login', async ({ page, request }) => {
        await request.post(`${mockApiUrl}/_test/reset`, { data: { installed: true, loggedIn: false } });
        await page.route('**/api/user/info', async route => {
            const response = await route.fetch();
            const data = await response.json();
            data.sys.allow.download = false;
            await route.fulfill({ response, json: data });
        });
        const source = `/book/${bookId}?from=search#formats`;
        await page.goto(source);
        await page.getByTestId('book-format-epub').click();
        await page.getByTestId('book-download-dialog').getByRole('link', { name: /^epub/i }).click();

        await expect(page).toHaveURL(url =>
            url.pathname === '/login' && url.searchParams.get('redirect') === source,
        );
        await expect(page.locator('.login-container')).toBeVisible();
    });

    test('uses the requested four-zone order with one canonical action per task', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

        const sectionOrder = await page.locator([
            '[data-testid="book-title-section"]',
            '[data-testid="book-metadata-section"]',
            '[data-testid="book-action-section"]',
            '[data-testid="book-content-section"]',
        ].join(', ')).evaluateAll(elements => elements.map(element => element.getAttribute('data-testid')));
        expect(sectionOrder).toEqual([
            'book-title-section',
            'book-metadata-section',
            'book-action-section',
            'book-content-section',
        ]);

        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toHaveCount(1);
        await expect(page.getByRole('heading', { level: 2, name: '书籍操作' })).toHaveCount(1);
        await expect(page.getByRole('heading', { level: 2, name: '内容简介' })).toHaveCount(1);
        await expect(page.getByTestId('open-online-reader')).toHaveCount(1);
        await expect(page.getByTestId('book-action-download')).toHaveCount(1);
        await expect(page.getByTestId('book-action-send')).toHaveCount(1);
        await expect(page.getByTestId('metadata-reading-options')).toHaveCount(1);
        await expect(page.getByTestId('metadata-shelf-action')).toHaveCount(0);
        await expect(page.getByTestId('book-action-shelf')).toHaveCount(0);
        await expect(page.getByTestId('book-action-reading-state')).toHaveCount(0);
        await expect(page.getByTestId('book-action-process')).toHaveCount(1);
        await expect(page.getByTestId('book-action-manage')).toHaveCount(1);
        await expect(page.getByTestId('book-provenance-row')).toHaveText(
            `上传者${apiBook.book.collector} @ ${apiBook.book.timestamp}`,
        );
        await expect(page.getByTestId('private-scope-chip')).toHaveCount(0);

        const metadataLabels = await page.locator('.book-facts__row > dt').allTextContents();
        expect(metadataLabels).toEqual([
            '作者',
            '系列',
            '评分',
            '出版社',
            '出版日期',
            '格式',
            '上传者',
            '阅读状态',
            '标签',
        ]);
        await expect(page.getByTestId('book-content-section')).toContainText(apiBook.book.comments.slice(0, 20));
    });

    test('shows the scope chip first for private books and omits it for public books', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });
        await expect(page.getByTestId('private-scope-chip')).toHaveCount(0);

        await page.route(`**/api/book/${bookId}`, async (route) => {
            const response = await route.fetch();
            const body = await response.json();
            body.book.scope = 'private';
            await route.fulfill({ response, json: body });
        });
        await page.goto('/');
        await page.locator(`a[href="/book/${bookId}"]`).first().click();
        await expect(page).toHaveURL(`/book/${bookId}`);

        const privateScope = page.getByTestId('private-scope-chip');
        await expect(privateScope).toBeVisible();
        await expect(privateScope).toHaveText('私有书籍');
        expect(await page.locator('.tag-chips > *').first().getAttribute('data-testid')).toBe('private-scope-chip');
    });

    test('selects a reading state, adds the book to the shelf, and keeps removal secondary', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

        const wanted = page.getByTestId('metadata-reading-option-wanted');
        const reading = page.getByTestId('metadata-reading-option-reading');
        const finished = page.getByTestId('metadata-reading-option-finished');
        const options = [wanted, reading, finished];

        await expect(wanted).toHaveText('想读');
        await expect(reading).toHaveText('在读');
        await expect(finished).toHaveText('已读');
        for (const option of options) {
            await expect(option).toHaveAttribute('aria-pressed', 'false');
            await expect(option.locator('.v-icon')).toHaveCount(0);
        }
        await expect(page.getByTestId('metadata-shelf-action')).toHaveCount(0);

        const shelfResponse = page.waitForResponse(response => (
            response.url().includes(`/api/book/${bookId}/shelf`)
            && response.request().method() === 'POST'
        ));
        await wanted.click();
        await shelfResponse;
        await expect(wanted).toHaveAttribute('aria-pressed', 'true');
        await expect(wanted.locator('.v-icon')).toHaveCount(1);

        const remove = page.getByTestId('metadata-shelf-action');
        await expect(remove).toHaveText('移出书架');
        const stateControlOrder = await page.locator('.book-state-control').evaluate(control => (
            Array.from(control.children).map(child => child.className)
        ));
        expect(stateControlOrder[0]).toContain('book-reading-state-options');
        expect(stateControlOrder[1]).toContain('book-shelf-remove-divider');
        expect(stateControlOrder[2]).toContain('book-shelf-remove-action');

        const readingResponse = page.waitForResponse(response => (
            response.url().includes(`/api/book/${bookId}/readstate`)
            && response.request().method() === 'POST'
        ));
        await reading.click();
        await readingResponse;
        await expect(reading).toHaveAttribute('aria-pressed', 'true');
        await expect(wanted).toHaveAttribute('aria-pressed', 'false');

        const finishedResponse = page.waitForResponse(response => (
            response.url().includes(`/api/book/${bookId}/readstate`)
            && response.request().method() === 'POST'
        ));
        await finished.click();
        await finishedResponse;
        await expect(finished).toHaveAttribute('aria-pressed', 'true');

        const removeResponse = page.waitForResponse(response => (
            response.url().includes(`/api/book/${bookId}/shelf`)
            && response.request().method() === 'POST'
        ));
        await remove.click();
        await removeResponse;
        await expect(page.getByTestId('metadata-shelf-action')).toHaveCount(0);
        for (const option of options) {
            await expect(option).toHaveAttribute('aria-pressed', 'false');
        }
    });

    test('explains every reading-state choice with a tooltip', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

        for (const [testId, label] of [
            ['metadata-reading-option-wanted', '想读'],
            ['metadata-reading-option-reading', '在读'],
            ['metadata-reading-option-finished', '已读'],
        ]) {
            await page.getByTestId(testId).hover();
            await expect(page.getByText(`将该书加入书架并设置为${label}状态`, { exact: true }).last()).toBeVisible();
        }
    });

    test('takes guests to sign in from a reading choice', async ({ page, request }) => {
        await request.post(`${mockApiUrl}/_test/reset`, {
            data: { installed: true, loggedIn: false },
        });

        const stateWrites: string[] = [];
        page.on('request', (requestEvent) => {
            if (requestEvent.method() === 'POST' && /\/api\/book\/\d+\/(shelf|readstate)/.test(requestEvent.url())) {
                stateWrites.push(requestEvent.url());
            }
        });

        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });
        await expect(page.getByTestId('metadata-reading-row')).toBeVisible();

        for (const testId of [
            'metadata-reading-option-wanted',
            'metadata-reading-option-reading',
            'metadata-reading-option-finished',
        ]) {
            const option = page.getByTestId(testId);
            await expect(option).toBeVisible();
            await expect(option).toHaveAttribute('aria-pressed', 'false');
        }
        await expect(page.getByTestId('metadata-shelf-action')).toHaveCount(0);

        await page.getByTestId('metadata-reading-option-finished').click();
        await expect(page).toHaveURL(url =>
            url.pathname === '/login' && url.searchParams.get('redirect') === `/book/${bookId}`,
        );
        await expect(page.locator('.login-container')).toBeVisible();
        expect(stateWrites).toEqual([]);
    });

    test('keeps compact reading controls inside desktop and mobile viewports', async ({ page, request }) => {
        for (const viewport of [
            { width: 1280, height: 900 },
            { width: 390, height: 844 },
            { width: 320, height: 800 },
        ]) {
            await request.post(`${mockApiUrl}/_test/reset`, { data: { installed: true } });
            await page.setViewportSize(viewport);
            await page.goto(`/book/${bookId}`);
            await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });
            await page.getByTestId('metadata-reading-row').scrollIntoViewIfNeeded();
            await page.getByTestId('metadata-reading-option-wanted').click();

            for (const testId of [
                'metadata-reading-option-wanted',
                'metadata-reading-option-reading',
                'metadata-reading-option-finished',
                'metadata-shelf-action',
            ]) {
                const control = page.getByTestId(testId);
                await expect(control).toBeVisible();
                const bounds = await control.boundingBox();
                expect(bounds).not.toBeNull();
                expect(bounds!.x).toBeGreaterThanOrEqual(0);
                expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(viewport.width);
                expect(bounds!.height).toBeLessThan(44);
                expect(await control.evaluate(element => (
                    Number.parseFloat(getComputedStyle(element, '::before').height)
                ))).toBe(36);
            }
            expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        }
    });

    test('keeps metadata labels beside their values on mobile viewports', async ({ page }) => {
        for (const viewport of [
            { width: 390, height: 844 },
            { width: 320, height: 800 },
        ]) {
            await page.setViewportSize(viewport);
            await page.goto(`/book/${bookId}`);
            await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

            const rowPositions = await page.locator('.book-facts__row').evaluateAll(rows => rows.map((row) => {
                const label = row.querySelector(':scope > dt');
                const value = row.querySelector(':scope > dd');
                if (!label || !value) return null;
                const labelBounds = label.getBoundingClientRect();
                const valueBounds = value.getBoundingClientRect();
                return {
                    label: label.textContent?.trim(),
                    labelRight: labelBounds.right,
                    valueLeft: valueBounds.left,
                };
            }));

            expect(rowPositions.length).toBeGreaterThan(0);
            for (const position of rowPositions) {
                expect(position, `missing metadata cells at ${viewport.width}px`).not.toBeNull();
                expect(
                    position!.valueLeft,
                    `${position!.label} value should remain beside its label at ${viewport.width}px`,
                ).toBeGreaterThan(position!.labelRight);
            }
            expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        }
    });

    test('aligns the title with the cover and lets the introduction use the full width', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

        const measureLayout = () => page.evaluate(() => {
            const titleSection = document.querySelector('[data-testid="book-title-section"]');
            const title = titleSection?.querySelector('h1');
            const overview = document.querySelector('[data-testid="book-metadata-section"]');
            const metadata = overview?.querySelector('.book-metadata');
            const firstMetadataRow = metadata?.querySelector('.book-facts__row');
            const content = document.querySelector('[data-testid="book-content-section"]');
            const introduction = content?.querySelector('.book-comments');
            if (!titleSection || !title || !overview || !metadata || !firstMetadataRow || !content || !introduction) return null;
            const titleSectionRect = titleSection.getBoundingClientRect();
            const titleRect = title.getBoundingClientRect();
            const overviewRect = overview.getBoundingClientRect();
            const metadataRect = metadata.getBoundingClientRect();
            const firstMetadataRowRect = firstMetadataRow.getBoundingClientRect();
            const contentRect = content.getBoundingClientRect();
            const introductionRect = introduction.getBoundingClientRect();
            const titleStyle = getComputedStyle(title);
            return {
                titleTopInset: titleRect.top - titleSectionRect.top,
                titleToOverviewGap: overviewRect.top - titleSectionRect.bottom,
                titleFontSize: Number.parseFloat(titleStyle.fontSize),
                titleInlineIndent: Number.parseFloat(titleStyle.paddingInlineStart),
                metadataTopInset: firstMetadataRowRect.top - metadataRect.top,
                introductionLeftGap: introductionRect.left - contentRect.left,
                introductionRightGap: contentRect.right - introductionRect.right,
                introductionMaxWidth: getComputedStyle(introduction).maxWidth,
            };
        });

        for (const viewport of [
            { width: 1280, height: 900 },
            { width: 390, height: 844 },
        ]) {
            await page.setViewportSize(viewport);
            await page.waitForTimeout(100);
            const layout = await measureLayout();
            expect(layout).not.toBeNull();
            expect(layout!.titleTopInset).toBeGreaterThanOrEqual(16);
            expect(layout!.titleToOverviewGap).toBeLessThanOrEqual(26);
            expect(layout!.titleFontSize).toBeLessThanOrEqual(28);
            expect(Math.abs(layout!.titleInlineIndent - layout!.titleFontSize)).toBeLessThanOrEqual(1);
            expect(layout!.metadataTopInset).toBeLessThanOrEqual(18);
            expect(Math.abs(layout!.introductionLeftGap)).toBeLessThanOrEqual(1);
            expect(Math.abs(layout!.introductionRightGap)).toBeLessThanOrEqual(1);
            expect(layout!.introductionMaxWidth).toBe('none');
        }
    });

    test('uses whitespace instead of outlined cards or container surfaces', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

        for (const testId of [
            'book-title-section',
            'book-metadata-section',
            'book-action-section',
            'book-content-section',
        ]) {
            const styles = await page.getByTestId(testId).evaluate((element) => {
                const computed = getComputedStyle(element);
                return {
                    borderTopWidth: computed.borderTopWidth,
                    borderRightWidth: computed.borderRightWidth,
                    borderBottomWidth: computed.borderBottomWidth,
                    borderLeftWidth: computed.borderLeftWidth,
                    boxShadow: computed.boxShadow,
                };
            });
            expect(styles).toEqual({
                borderTopWidth: '0px',
                borderRightWidth: '0px',
                borderBottomWidth: '0px',
                borderLeftWidth: '0px',
                boxShadow: 'none',
            });
        }

        await expect(page.locator('.book-annotations')).toHaveCount(1);
        for (const selector of [
            '[data-testid="book-action-section"]',
            '.book-annotations',
        ]) {
            const styles = await page.locator(selector).evaluate((element) => {
                const computed = getComputedStyle(element);
                return {
                    backgroundColor: computed.backgroundColor,
                    backgroundImage: computed.backgroundImage,
                    borderRadius: computed.borderRadius,
                };
            });
            expect(styles).toEqual({
                backgroundColor: 'rgba(0, 0, 0, 0)',
                backgroundImage: 'none',
                borderRadius: '0px',
            });
        }
    });

    test('keeps every reader and owner action reachable on a narrow mobile viewport', async ({ page }) => {
        await page.setViewportSize({ width: 390, height: 844 });
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });
        await page.getByTestId('metadata-reading-option-wanted').click();
        await expect(page.getByTestId('metadata-shelf-action')).toBeVisible();

        const actionTestIds = [
            'open-online-reader',
            'book-action-download',
            'book-action-send',
            'metadata-shelf-action',
            'metadata-reading-option-wanted',
            'metadata-reading-option-reading',
            'metadata-reading-option-finished',
            'open-audiobook',
            'book-action-process',
            'book-action-manage',
        ];
        const compactMetadataActions = new Set([
            'metadata-shelf-action',
            'metadata-reading-option-wanted',
            'metadata-reading-option-reading',
            'metadata-reading-option-finished',
        ]);
        for (const testId of actionTestIds) {
            const action = page.getByTestId(testId);
            await action.scrollIntoViewIfNeeded();
            await expect(action).toBeVisible();
            const bounds = await action.boundingBox();
            expect(bounds).not.toBeNull();
            expect(bounds!.x).toBeGreaterThanOrEqual(0);
            expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(390);
            if (compactMetadataActions.has(testId)) {
                expect(bounds!.height).toBeLessThan(44);
                expect(await action.evaluate(element => Number.parseFloat(getComputedStyle(element, '::before').height))).toBe(36);
            }
            else {
                expect(bounds!.height).toBeGreaterThanOrEqual(44);
            }
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

        await page.getByTestId('book-action-process').click();
        await expect(page.getByText('转换格式', { exact: true })).toBeVisible();
        await page.keyboard.press('Escape');
        await page.getByTestId('book-action-manage').click();
        const editInfoAction = page.getByText('编辑书籍信息', { exact: true });
        await expect(editInfoAction).toBeVisible();
        await page.keyboard.press('Escape');
        await expect(editInfoAction).toBeHidden();

        await page.setViewportSize({ width: 320, height: 800 });
        await page.waitForTimeout(200);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
        for (const testId of actionTestIds) {
            const bounds = await page.getByTestId(testId).boundingBox();
            expect(bounds).not.toBeNull();
            expect(bounds!.x).toBeGreaterThanOrEqual(0);
            expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(320);
            if (compactMetadataActions.has(testId)) {
                expect(bounds!.height).toBeLessThan(44);
                expect(await page.getByTestId(testId).evaluate(element => Number.parseFloat(getComputedStyle(element, '::before').height))).toBe(36);
            }
            else {
                expect(bounds!.height).toBeGreaterThanOrEqual(44);
            }
        }
    });

    test('opens both owner menus above their trigger buttons', async ({ page }) => {
        await page.setViewportSize({ width: 1280, height: 900 });
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { level: 1, name: apiBook.book.title })).toBeVisible({ timeout: 15_000 });

        for (const testId of ['book-action-process', 'book-action-manage']) {
            const trigger = page.getByTestId(testId);
            await trigger.evaluate((element) => {
                window.scrollTo({ top: element.getBoundingClientRect().top + window.scrollY - 120 });
            });
            await trigger.click();

            const menu = page.locator('.v-overlay--active .v-overlay__content').last();
            await expect(menu).toBeVisible();
            const placement = await page.evaluate((currentTestId) => {
                const button = document.querySelector(`[data-testid="${currentTestId}"]`);
                const content = Array.from(document.querySelectorAll('.v-overlay--active .v-overlay__content')).at(-1);
                if (!button || !content) return null;
                return {
                    buttonTop: button.getBoundingClientRect().top,
                    menuBottom: content.getBoundingClientRect().bottom,
                };
            }, testId);
            expect(placement).not.toBeNull();
            expect(placement!.menuBottom).toBeLessThanOrEqual(placement!.buttonTop + 1);

            await page.keyboard.press('Escape');
            await expect(menu).toBeHidden();
        }
    });

    test('does not request an undefined book when navigating to Recent', async ({ page }) => {
        const undefinedBookRequests: string[] = [];
        const asyncDataWarnings: string[] = [];
        page.on('request', (request) => {
            if (new URL(request.url()).pathname === '/api/book/undefined') {
                undefinedBookRequests.push(request.url());
            }
        });
        page.on('console', (message) => {
            if (message.text().includes('must return a value')) asyncDataWarnings.push(message.text());
        });

        await page.goto(`/book/${bookId}`);
        await expect(page.getByText(apiBook.book.title).first()).toBeVisible({ timeout: 15_000 });

        await page.locator('nav').getByRole('link', { name: '最近' }).click();

        await expect(page).toHaveURL('/recent');
        await expect(page.getByRole('heading', { name: apiRecent.title })).toBeVisible();
        expect(undefinedBookRequests).toEqual([]);
        expect(asyncDataWarnings).toEqual([]);
    });

    test('keeps successful metadata results when another source fails', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await page.getByRole('button', { name: '管理', exact: true }).click();
        await page.getByText('从互联网更新信息').click();

        await expect(page.getByText('Mock Metadata Result')).toBeVisible();
        await expect(page.getByText(/Online Source B/)).toBeVisible();
        await expect(page.getByText('书源进度 1/2')).toBeVisible();
        await expect(page.getByText('未完成：Online Source B')).toBeVisible();
        const failures = page.locator('.refer-progress__failures');
        expect(await failures.evaluate(element => getComputedStyle(element).whiteSpace)).toBe('normal');
        expect(await failures.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
        await expect(page.locator('.refer-dialog .v-alert')).toHaveCount(0);
        await expect(page.locator('.refer-progress .v-progress-linear')).toHaveAttribute('role', 'progressbar');
        expect(await page.locator('.refer-dialog .v-overlay__content').evaluate(element => getComputedStyle(element).scrollbarWidth)).toBe('none');
    });

    test('opens the unified conversion dialog for a TXT book', async ({ page }) => {
        await page.goto('/book/2');
        await page.getByText('文件处理').click();
        await page.getByText('转换格式').click();

        await expect(page.getByText('当前文件格式')).toBeVisible();
        await expect(page.getByText('TXT').first()).toBeVisible();
        await expect(page.getByText('EPUB').first()).toBeVisible();
        await expect(page.getByText('可转换')).toBeVisible();
        await expect(page.getByRole('button', { name: '开始转换' })).toBeEnabled();
    });

    test('opens an enabled book tool with the current book preselected', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await page.getByText('文件处理').click();

        const toolAction = page.getByRole('link', { name: 'TXT 编码修复' });
        await expect(toolAction).toBeVisible();
        const detail = page.waitForResponse(response => new URL(response.url()).pathname === `/api/book/${bookId}`);
        await toolAction.click();

        await expect(page).toHaveURL(`/plugins/txt-fixer?book_id=${bookId}`);
        expect((await (await detail).json()).book.id).toBe(bookId);
        await expect(page.getByText(`${apiBook.book.title} — ${apiBook.book.authors.join(', ')} [EPUB/TXT]`, { exact: true })).toBeVisible();
    });

    test('shows EPUB conversion routes without unavailable routes', async ({ page }) => {
        await page.goto('/book/1');
        await page.getByText('文件处理').click();
        await expect(page.getByTestId('set-media-type-comic')).toHaveCount(0);
        await expect(page.getByTestId('set-media-type-ebook')).toHaveCount(0);
        await page.getByText('转换格式').click();

        await expect(page.locator('.conversion-option')).toHaveCount(2);
        await expect(page.getByText('AZW3')).toBeVisible();
        await expect(page.getByText('PDF')).toBeVisible();
    });

    for (const outcome of ['queued', 'rejected'] as const) {
        test(`shows feedback for a ${outcome} comic conversion request`, async ({ page }) => {
            await page.goto('/');
            const detailLink = page.locator(`a[href="/book/${bookId}"]`).first();
            await expect(detailLink).toBeVisible();
            await page.route(`**/api/book/${bookId}`, route => route.fulfill({ json: {
                ...apiBook,
                book: { ...apiBook.book, media_type: 'comic' },
                conversion_options: [{
                    source_format: 'epub',
                    target_format: 'cbz',
                    converter: 'epub-to-cbz',
                    available: true,
                    reason: null,
                }],
            } }));
            await page.route(`**/api/book/${bookId}/convert`, route => outcome === 'queued'
                ? route.fulfill({ json: { err: 'ok', status: 'running', task_id: 1, progress: 0 } })
                : route.abort());
            await detailLink.click();
            await page.getByText('文件处理').click();
            await page.getByText('转换格式').click();
            await expect(page.getByRole('radio', { name: /EPUB.*CBZ/ })).toBeChecked();

            const submitted = page.waitForRequest(request => request.method() === 'POST'
                && new URL(request.url()).pathname === `/api/book/${bookId}/convert`);
            const confirm = page.getByTestId('conversion-confirm');
            await confirm.click();
            expect(new URLSearchParams((await submitted).postData() || '').get('target_format')).toBe('cbz');

            if (outcome === 'queued') {
                await expect(page.getByText('已提交 EPUB 转 CBZ，请在站内通知查看结果')).toBeVisible();
                await expect(confirm).toBeHidden();
            } else {
                await expect(page.getByText('提交转换失败，请稍后重试')).toBeVisible();
                await expect(confirm).toBeEnabled();
            }
        });
    }

    test('shows the empty state when every target format already exists', async ({ page }) => {
        await page.goto('/book/3');
        await page.getByText('文件处理').click();
        await page.getByText('转换格式').click();

        await expect(page.locator('.conversion-option')).toHaveCount(0);
        await expect(page.locator('.v-alert')).toBeVisible();
    });

    test('uses one unified reader entry when EPUB and TXT both exist', async ({ page }) => {
        await page.goto(`/book/${bookId}`);

        const readLinks = page.locator(`a[href="/read/${bookId}"]`);
        await expect(readLinks).toHaveCount(1);
        await expect(readLinks).toContainText('阅读');
    });

    test('routes comic containers to read-comic and keeps download available', async ({ page, context }) => {
        await page.goto('/book/14');

        await expect(page.getByText('图片漫画样例').first()).toBeVisible({ timeout: 15_000 });
        await expect(page.getByTestId('media-type-chip')).toContainText('漫画');
        await expect(page.getByTestId('online-reading-unsupported')).toHaveCount(0);
        await expect(page.getByTestId('comic-reader-notice')).toHaveCount(0);
        await expect(page.getByTestId('open-online-reader')).toHaveAttribute('href', '/read-comic/14');
        await expect(page.getByTestId('open-audiobook')).toHaveCount(0);
        await expect(page.locator('a[href="/read/14"]')).toHaveCount(0);

        const apiReaderRequests: string[] = [];
        context.on('request', (request) => {
            if (new URL(request.url()).pathname === '/api/read-comic/14') apiReaderRequests.push(request.url());
        });
        const [readerPage] = await Promise.all([
            context.waitForEvent('page'),
            page.getByTestId('open-online-reader').click(),
        ]);
        await readerPage.waitForLoadState('domcontentloaded');
        await expect(readerPage.locator('#comic-reader-host')).toHaveAttribute('data-book-id', '14');
        expect(new URL(readerPage.url()).pathname).toBe('/read-comic/14');
        expect(apiReaderRequests).toEqual([]);
        await readerPage.close();

        await page.getByText('下载', { exact: true }).last().click();
        await expect(page.locator('a[href="/api/book/14.CBZ"]')).toBeVisible();
    });

    test('lets owners correct mixed ebook and comic media classification', async ({ page }) => {
        await page.goto('/book/14');
        await expect(page.getByText('图片漫画样例').first()).toBeVisible({ timeout: 15_000 });

        await page.getByText('文件处理').click();
        await expect(page.getByTestId('set-media-type-comic')).toBeVisible();
        await expect(page.getByTestId('set-media-type-ebook')).toBeVisible();
        await page.getByTestId('set-media-type-ebook').click();

        await expect(page.getByTestId('media-type-chip')).toContainText('电子书');
        await expect(page.getByTestId('open-online-reader')).toHaveAttribute('href', '/read/14');
        await expect(page.getByTestId('open-audiobook')).toBeVisible();

        await page.getByText('文件处理').click();
        await page.getByTestId('set-media-type-comic').click();

        await expect(page.getByTestId('media-type-chip')).toContainText('漫画');
        await expect(page.getByTestId('open-online-reader')).toHaveAttribute('href', '/read-comic/14');
        await expect(page.getByTestId('open-audiobook')).toHaveCount(0);
    });

    test('redirects a legacy TXT reader URL when EPUB exists', async ({ page }) => {
        await page.goto(`/book/${bookId}/readtxt`);
        await page.waitForURL(`**/read/${bookId}`);

        expect(new URL(page.url()).pathname).toBe(`/read/${bookId}`);
    });

    test('keeps metadata chips readable and linked in the default light theme', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByText(apiBook.book.title).first()).toBeVisible({ timeout: 15_000 });

        const metadata = page.locator('.book-metadata');
        const author = apiBook.book.authors[0];
        const tag = apiBook.book.tags[0];
        const authorChip = metadata.locator(`a[href="/author/${encodeURIComponent(author)}"]`);
        const tagChip = metadata.locator(`a[href="/tag/${encodeURIComponent(tag)}"]`);
        const publisherChip = metadata.locator('a', { hasText: apiBook.book.publisher });

        await expect(authorChip).toBeVisible();
        await expect(authorChip).toContainText(author);
        await expect(tagChip).toBeVisible();
        await expect(tagChip).toContainText(tag);

        const authorTextColor = await authorChip.evaluate(element => getComputedStyle(element).color);
        expect(authorTextColor).not.toBe('rgb(255, 255, 255)');

        await expect(publisherChip).toBeVisible();
        await expect(publisherChip).toHaveAttribute('href', `/publisher/${encodeURIComponent(apiBook.book.publisher)}`);

        if (apiBook.book.series) {
            const seriesChip = metadata.locator(`a[href="/series/${encodeURIComponent(apiBook.book.series)}"]`);
            await expect(seriesChip).toBeVisible();
            await expect(seriesChip).toContainText(apiBook.book.series);
        }
    });

    test('shows imported annotations with their real source and chapter-only fallback', async ({ page }) => {
        await page.goto(`/book/${bookId}`);

        await expect(page.getByRole('heading', { name: /笔记与高亮/ })).toBeVisible({ timeout: 15_000 });
        await expect(page.getByText('另一位读者留下的公开章评。')).toBeVisible();
        await expect(page.getByText('这是从微信读书导入的章节级笔记。')).not.toBeVisible();

        await page.getByRole('tab', { name: /我的笔记/ }).click();
        await expect(page.getByText('微信读书', { exact: true })).toBeVisible();
        await expect(page.getByText('这是从微信读书导入的章节级笔记。')).toBeVisible();
        await expect(page.getByText('仅章节定位').first()).toBeVisible();
        await expect(page.getByText('Talebook 原生', { exact: true })).toBeVisible();
    });

    test('filters annotations by source and deletes an owned note', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { name: /笔记与高亮/ })).toBeVisible({ timeout: 15_000 });
        await page.getByRole('tab', { name: /我的笔记/ }).click();

        await page.locator('.annotation-panel__filter .v-field__input').click();
        await page.getByRole('option', { name: 'Talebook 原生' }).click();
        await expect(page.getByText('Talebook 原生笔记，拥有精确定位。')).toBeVisible();
        await expect(page.getByText('这是从微信读书导入的章节级笔记。')).not.toBeVisible();

        await page.getByRole('button', { name: '管理“第二章 灯塔来信”中的笔记' }).click();
        await page.getByText('删除这条笔记').click();
        await page.getByRole('button', { name: '删除', exact: true }).click();
        await expect(page.getByText('笔记已删除。')).toBeVisible();
        await expect(page.getByText('Talebook 原生笔记，拥有精确定位。')).not.toBeVisible();
    });

    test('undoes one imported run while keeping the note content', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await expect(page.getByRole('heading', { name: /笔记与高亮/ })).toBeVisible({ timeout: 15_000 });
        await page.getByRole('tab', { name: /我的笔记/ }).click();

        await page.getByRole('button', { name: '撤销导入' }).first().click();
        await expect(page.getByText('撤销这批导入？')).toBeVisible();
        await page.getByRole('button', { name: '撤销导入' }).last().click();
        await expect(page.getByText(/已撤销 1 条来源关联/)).toBeVisible();
        await expect(page.getByText('这是从微信读书导入的章节级笔记。')).toBeVisible();
        await expect(page.getByText('Talebook 原生').first()).toBeVisible();
    });

    test('hides the annotation section when the book has no visible notes', async ({ page, request }) => {
        await request.post(`${mockApiUrl}/_test/reset`, {
            data: { installed: true, annotationsEmpty: true },
        });
        await page.goto(`/book/${bookId}`);
        await expect(page.getByText(apiBook.book.title).first()).toBeVisible({ timeout: 15_000 });
        await expect(page.getByRole('heading', { name: /笔记与高亮/ })).toHaveCount(0);
    });

    test('asks for the device type before revealing its target fields', async ({ page }) => {
        await page.goto(`/book/${bookId}`);
        await page.getByText('发送到设备', { exact: true }).first().click();

        await expect(page.getByTestId('send-device-type')).toBeVisible();
        await expect(page.getByTestId('send-device-mailbox')).toHaveCount(0);
        await expect(page.getByTestId('send-device-ip')).toHaveCount(0);

        await page.getByTestId('send-device-type').click();
        await page.getByRole('option', { name: /Kindle 邮箱推送/ }).click();
        await expect(page.getByTestId('send-device-mailbox')).toBeVisible();
        await expect(page.getByTestId('send-device-ip')).toHaveCount(0);

        await page.getByTestId('send-device-type').click();
        await page.getByRole('option', { name: 'BOOX' }).click();
        await expect(page.getByTestId('send-device-mailbox')).toHaveCount(0);
        await expect(page.getByTestId('send-device-ip')).toBeVisible();
        await expect(page.getByTestId('send-device-port')).toBeVisible();
    });
});
