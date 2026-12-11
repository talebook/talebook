import { readFileSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';

async function expectDemoLayout(page: Page) {
    const design = readFileSync(
        new URL('../../../design/app/20261211-audiobook-studio-demo.active.html', import.meta.url),
        'utf8',
    );
    const reference = await page.context().newPage();
    const viewport = { width: 1440, height: 900 };
    try {
        await page.setViewportSize(viewport);
        await reference.setViewportSize(viewport);
        await reference.route('**/studio-design-reference', (route) =>
            route.fulfill({ contentType: 'text/html', body: design }),
        );
        await reference.goto(new URL('/studio-design-reference#studio', page.url()).href);
        await expect(reference.getByRole('heading', { name: /灯塔来信/ })).toBeVisible();
        // A newly inspected chapter and the first demo chapter both have only the voice track.
        await reference.getByRole('button', { name: '雾起', exact: true }).click();
        await expect(reference.locator('.audio-region.sfx, .audio-region.music')).toHaveCount(0);
        const geometry = async (shell: HTMLElement) => {
            await shell.ownerDocument.fonts.ready;
            return ['header', '.rail', '#sidebar', '.editbar', '#main', '#chapterNav', '.timeline'].map((selector) => {
                const node = shell.querySelector(selector)!;
                const { x, y, width, height } = node.getBoundingClientRect();
                const style = getComputedStyle(node);
                return {
                    selector,
                    x,
                    y,
                    width,
                    height,
                    font: style.fontFamily,
                    size: style.fontSize,
                    color: style.color,
                    background: style.backgroundColor,
                };
            });
        };
        const expected = await reference.locator('.shell').evaluate(geometry);
        const actual = page.frameLocator('iframe.studio-document').locator('.shell');
        await expect(actual).toBeVisible();
        expect(await actual.evaluate(geometry)).toEqual(expected);
    } finally {
        await reference.close();
    }
}

test('design workflow persists a mix, auditions a selection, reuses an immutable chapter and rolls back publication', async ({
    page,
    request,
}) => {
    const base = 'http://127.0.0.1:8091';
    const root = base + '/api/book/1/audio-studio';
    const state = async () => (await request.get(root)).json();
    const f = page.frameLocator('iframe.studio-document');
    await request.post(base + '/_test/offline', { data: { hold: false } });
    await page.goto('/audios/create?studio=1&book=1');
    await f.getByRole('radio', { name: /高级制作/ }).check();
    await f.getByRole('button', { name: '开始识别角色' }).click();
    await f.getByRole('button', { name: '继续校对剧本' }).click({ timeout: 45000 });
    await test.step('compare the live editor shell against the original design', () => expectDemoLayout(page));
    await f.locator('[data-panel="project"]').click();
    await f.getByLabel('项目语音模型').selectOption({ label: 'Qwen3 TTS' });
    await f.locator('#modeMarkdown').click();
    const source = f.locator('#sourceText');
    await source.fill((await source.inputValue()) + '\n[#空白 0.5s]\n[旁白] 工作室混音验收。');
    await f.locator('#applySource').click();
    await f.locator('#modeVisual').click();
    const row = f.locator('#script textarea').last();
    await expect(row).toHaveValue('工作室混音验收。');
    await f.locator('#saveDraft').click();
    await expect.poll(async () => (await state()).draft.chapters[0].lines.at(-1)?.text).toBe('工作室混音验收。');
    await row.click();
    await row.evaluate((e: HTMLTextAreaElement) => {
        e.setSelectionRange(0, 3);
        e.dispatchEvent(new Event('select', { bubbles: true }));
        e.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
    });
    await f.locator('#generateLine').click();
    await expect
        .poll(async () => (await state()).draft.editor?.history?.[0]?.[1]?.length ?? 0, { timeout: 60000 })
        .toBeGreaterThan(0);
    await f.locator('#paragraphSettings').click();
    await f.getByRole('button', { name: /查看 .* 次生成/ }).click();
    await f.getByRole('button', { name: '恢复此版' }).click();
    await expect(row).toHaveValue('工作室混音验收。');
    const wav = Buffer.alloc(44 + 16000);
    wav.write('RIFF');
    wav.writeUInt32LE(wav.length - 8, 4);
    wav.write('WAVEfmt ', 8);
    wav.writeUInt32LE(16, 16);
    wav.writeUInt16LE(1, 20);
    wav.writeUInt16LE(1, 22);
    wav.writeUInt32LE(8000, 24);
    wav.writeUInt32LE(16000, 28);
    wav.writeUInt16LE(2, 32);
    wav.writeUInt16LE(16, 34);
    wav.write('data', 36);
    wav.writeUInt32LE(16000, 40);
    for (let i = 0; i < 8000; i++) wav.writeInt16LE(Math.round(1000 * Math.sin(i / 6)), 44 + i * 2);
    await f.locator('#addTrack').click();
    await f.locator('#modal input[type=file]').setInputFiles({ name: 'bell.wav', mimeType: 'audio/wav', buffer: wav });
    await expect(f.locator('.audio-region.sfx')).toContainText('bell.wav');
    await f.locator('#generate').click();
    await f.getByRole('button', { name: '生成项目', exact: true }).click();
    await expect.poll(async () => (await state()).jobs[0].status, { timeout: 60000 }).toBe('completed');
    const first = (await state()).versions[0];
    expect(first.status).toBe('ready');
    const publicPath = base + '/media/audio/' + first.id + '/chapter/1.mp3';
    expect((await request.get(publicPath)).status()).toBe(404);
    await f.locator('#tab-releases').click();
    await f.getByRole('button', { name: '设为已发布' }).click();
    await f.getByRole('button', { name: '确认发布' }).click();
    await expect.poll(async () => (await state()).versions[0].status).toBe('published');
    const detail = async (id: number) => (await request.get(base + '/api/audio/' + id + '/studio-version')).json();
    const old = await detail(first.id);
    await f.locator('#tab-editor').click();
    await row.fill('生成后继续编辑本段。');
    await f.locator('#saveDraft').click();
    await expect.poll(async () => (await state()).draft.chapters[0].lines.at(-1).text).toBe('生成后继续编辑本段。');
    const oldAudio = await (await request.get(base + old.chapters[0].url)).body();
    const oldOther = await (await request.get(base + old.chapters[1].url)).body();
    expect(await (await request.get(publicPath)).body()).toEqual(oldAudio);
    expect((await (await request.get(base + old.download_url)).body()).subarray(0, 2).toString()).toBe('PK');
    await request.post(base + '/_test/offline', { data: { hold: true } });
    try {
        const g = await (
            await request.post(root + '/versions', { data: { revision: (await state()).revision } })
        ).json();
        expect(g.err).toBe('ok');
        await expect.poll(async () => (await state()).jobs[0].status, { timeout: 45000 }).toBe('generating');
        expect(
            (await (await request.patch(base + '/api/audio-job/' + g.job.id, { data: { action: 'cancel' } })).json())
                .err,
        ).toBe('ok');
        await expect.poll(async () => (await state()).jobs[0].status, { timeout: 45000 }).toBe('cancelled');
    } finally {
        await request.post(base + '/_test/offline', { data: { hold: false } });
    }
    await page.reload();
    await row.fill('  这是新版本的台词。　');
    await f.locator('#generate').click();
    await f.locator('#batchScope').selectOption('1');
    await f.getByRole('button', { name: '生成当前章节', exact: true }).click();
    await expect.poll(async () => (await state()).versions.length, { timeout: 20000 }).toBe(3);
    await expect.poll(async () => (await state()).jobs[0].status, { timeout: 60000 }).toBe('completed');
    const latest = (await state()).versions[0];
    expect(latest.revision_of_edition_id).toBe(first.id);
    const second = await detail(latest.id);
    expect(second.snapshot.chapters[0].lines.at(-1).text).toBe('这是新版本的台词。');
    expect((await detail(first.id)).snapshot.chapters[0].lines.at(-1).text).toBe('工作室混音验收。');
    expect(await (await request.get(base + second.chapters[1].url)).body()).toEqual(oldOther);
    await f.locator('#tab-releases').click();
    await f.getByRole('button', { name: '设为已发布' }).click();
    await f.getByRole('button', { name: '确认发布' }).click();
    await expect.poll(async () => (await state()).versions[0].status).toBe('published');
    await f.locator('#release-' + first.revision_number).click();
    await f.getByRole('button', { name: '设为已发布' }).click();
    await f.getByRole('button', { name: '确认发布' }).click();
    await expect
        .poll(async () => (await state()).versions.find((v: { id: number }) => v.id === first.id).status)
        .toBe('published');
    expect(await (await request.get(publicPath)).body()).toEqual(oldAudio);
    await page.goto('/audio-studio');
    await f.getByRole('button', { name: new RegExp(second.snapshot.title) }).click();
    await expect(row).toHaveValue('这是新版本的台词。');
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(f.locator('#generate')).toBeVisible();
    expect(await page.locator('html').evaluate((e) => e.scrollWidth <= e.clientWidth)).toBe(true);
    await f.locator('#generate').click();
    await expect(f.locator('#batchScope')).toBeVisible();
});

test('quick studio cancellation retains the draft and retries into an unpublished edition', async ({
    request,
    page,
}) => {
    const base = 'http://127.0.0.1:8091';
    const book = `${base}/api/book/2`;
    const control = (hold: boolean) => request.post(`${base}/_test/offline`, { data: { hold } });
    const state = async () => (await request.get(`${book}/audio-studio`)).json();
    await control(true);
    try {
        const created = await (
            await request.post(`${book}/audio-jobs`, { data: { mode: 'quick', studio: true, engine: 'qwen3tts' } })
        ).json();
        expect(created.err).toBe('ok');
        await expect.poll(async () => (await state()).jobs[0].status, { timeout: 45000 }).toBe('generating');
        const original = (await state()).draft;
        const action = async (name: string) =>
            (await request.patch(`${base}/api/audio-job/${created.job.id}`, { data: { action: name } })).json();
        expect((await action('cancel')).err).toBe('ok');
        await expect.poll(async () => (await state()).jobs[0].status, { timeout: 45000 }).toBe('cancelled');
        expect((await state()).draft).toEqual(original);
        await control(false);
        expect((await action('retry')).err).toBe('ok');
        await expect.poll(async () => (await state()).jobs[0].status, { timeout: 60000 }).toBe('completed');
        expect((await state()).versions.map((v: { status: string }) => v.status)).toEqual(['ready']);
        await page.goto('/audios/create?studio=1&book=2');
        await expect(page).toHaveURL(/\/audio-studio\/2/);
    } finally {
        await control(false);
    }
});

test('a named project can generate just the second chapter without changing the primary draft or its releases', async ({
    request,
}) => {
    const book = 'http://127.0.0.1:8091/api/book/1';
    const key = '405ec10aa7734b62b42471211e690024';
    const url = book + '/audio-studio';
    const query = '?project=' + key;
    const state = async (suffix = '') => (await request.get(url + suffix)).json();
    const primary = await state();
    const created = await (
        await request.post(book + '/audio-jobs', {
            data: {
                studio: true,
                studio_project: key,
                studio_title: '第二种读法',
                mode: 'advanced',
                engine: 'qwen3tts',
            },
        })
    ).json();
    expect(created.err).toBe('ok');
    await expect.poll(async () => (await state(query)).jobs[0]?.status, { timeout: 45000 }).toBe('awaiting_review');
    const named = await state(query);
    expect(named.title).toBe('第二种读法');
    expect(named.jobs[0].id).not.toBe(primary.jobs[0].id);
    const result = await (
        await request.post(url + '/versions' + query, { data: { revision: named.revision, chapter_number: 2 } })
    ).json();
    expect(result.err).toBe('ok');
    await expect.poll(async () => (await state(query)).jobs[0]?.status, { timeout: 60000 }).toBe('completed');
    const candidate = (await state(query)).versions[0];
    expect(candidate.status).toBe('partial');
    const detail = await (
        await request.get('http://127.0.0.1:8091/api/audio/' + candidate.id + '/studio-version')
    ).json();
    expect(detail.chapters).toHaveLength(1);
    expect(detail.snapshot.chapters[0].title).toBe(named.draft.chapters[1].title);
    expect(detail.snapshot.include_opening).toBe(false);
    const after = await state();
    expect(after.draft).toEqual(primary.draft);
    expect(after.versions).toEqual(primary.versions);
});
