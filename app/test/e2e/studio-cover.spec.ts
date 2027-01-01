import { expect, test } from '@playwright/test';

for (const mode of ['grid', 'list', 'reduced', 'unsupported']) {
    test(`studio project opens from its cover (${mode})`, async ({ page }) => {
        const project = { book_id: 1, title: '雨夜', book_title: '雨夜', author: '小林', versions: 0 };
        await page.route('**/api/audio-studios?**', route => route.fulfill({ json: { err: 'ok', projects: [project] } }));
        const line = (id: string, text: string) => ({ id, text, tag: '旁白', gap: 0 });
        const draft = {
            ...project, opening: line('a', '雨夜'), characters: [{ name: '旁白' }], assets: {}, editor: { phase: 'script' },
            chapters: [{ id: 1, title: '序', heading: line('b', '序'), tracks: [], lines: [line('c', '雨停了。')] }],
        };
        await page.route('**/api/book/1/audio-studio**', route => route.fulfill({
            json: { err: 'ok', revision: 1, jobs: [], versions: [], draft },
        }));
        if (mode === 'reduced') await page.emulateMedia({ reducedMotion: 'reduce' });
        await page.goto('/');
        await page.locator('a[href="/audio-studio"]').first().click();
        if (mode === 'list') await page.setViewportSize({ width: 390, height: 844 });
        if (mode === 'list') await page.locator('.view-button').last().click();
        const card = page.locator('a.project');
        const origin = await card.locator('.art').evaluate((art, unsupported) => {
            if (unsupported) Object.defineProperty(document, 'startViewTransition', { value: undefined });
            const animate = Element.prototype.animate;
            Element.prototype.animate = function (frames, options) {
                const animation = animate.call(this, frames, options);
                if (typeof options === 'object' && options.pseudoElement === '::view-transition-new(root)') {
                    document.documentElement.dataset.origin = (frames as { clipPath: string[] }).clipPath[0];
                }
                return animation;
            };
            const rect = art.getBoundingClientRect();
            return `inset(${rect.top}px ${innerWidth - rect.right}px ${innerHeight - rect.bottom}px ${rect.left}px round ${getComputedStyle(art).borderRadius})`;
        }, mode === 'unsupported');
        if (mode === 'list') await card.press('Enter');
        else await card.locator('strong').click();
        await expect(page.locator('.studio-document--editor')).toBeVisible();
        if (mode === 'grid' || mode === 'list') await expect(page.locator('html')).toHaveAttribute('data-origin', origin);
        else await expect(page.locator('html')).not.toHaveAttribute('data-origin');
        const frame = page.frameLocator('iframe.studio-document');
        const close = frame.locator('#export + #closeStudio');
        await expect(close).toHaveAccessibleName('关闭');
        await expect(close).toBeInViewport({ ratio: 1 });
        await close.click();
        await expect(page).toHaveURL('/audio-studio');
    });
}

test('the default project returns to the studio list from the top left of casting', async ({ page }) => {
    await page.route('**/api/audio-studios?**', route => route.fulfill({
        json: { err: 'ok', projects: [{ book_id: 1, title: '雨夜', project_key: null, versions: 0 }] },
    }));
    await page.route('**/api/book/1/audio-studio**', route => route.fulfill({
        json: {
            err: 'ok', revision: 1, versions: [], jobs: [{ id: 123, mode: 'advanced', status: 'awaiting_review', config: {} }],
            casting: { chapter_count: 1, characters: [{ name: '旁白' }], samples: {} },
        },
    }));
    await page.goto('/');
    await page.locator('a[href="/audio-studio"]').first().click();
    await page.locator('a.project').click();
    const frame = page.frameLocator('iframe.studio-document');
    const panel = frame.locator('.casting');
    await expect(panel).toBeVisible();
    const next = frame.getByRole('button', { name: '继续校对剧本' });
    for (const height of [600, 810, 1080]) {
        await page.setViewportSize({ width: 1123, height });
        await expect.poll(() => next.evaluate(button =>
            button.ownerDocument.documentElement.clientHeight - button.getBoundingClientRect().bottom,
        )).toBeCloseTo(height === 600 ? 6 : 12, 0);
    }
    expect((await panel.boundingBox())!.height).toBeGreaterThan(520);
    await page.reload();
    const back = frame.locator('.wizard-nav > .back:first-child');
    await expect(back).toHaveText('有声书工作室');
    await back.click();
    await expect(page).toHaveURL('/audio-studio');
    await expect(page.locator('a.project')).toContainText('雨夜');
});
