import { expect, test } from '@playwright/test';

test('studio draft, immutable mixes, chapter regeneration and publication rollback', async ({ page, request }) => {
    const server = 'http://127.0.0.1:8091/api';
    const project = server + '/book/1/audio-studio';
    const state = async () => (await request.get(project)).json();
    await request.post('http://127.0.0.1:8091/_test/offline', { data: { hold: false } });
    // Warm Nuxt's dev client before entering the wizard, as in the legacy workflow suite.
    await page.goto('/');
    try {
        await expect(page.locator('.v-main')).toBeVisible({ timeout: 10000 });
    } catch {
        await page.reload();
        await expect(page.locator('.v-main')).toBeVisible({ timeout: 45000 });
    }
    await page.goto('/audios/create?studio=1&book=1');
    await page.getByRole('button', { name: '高级模式', exact: true }).click();
    await page.getByRole('combobox', { name: '语音引擎' }).focus();
    await page.keyboard.press('ArrowDown');
    await page.getByRole('option', { name: 'Qwen3 TTS', exact: true }).click();
    await page.getByTestId('submit-create-wizard').click();
    await expect(page).toHaveURL(/\/audio-studio\/1/);
    const markdown = page.getByRole('button', { name: 'Markdown', exact: true });
    await expect(markdown).toBeVisible({ timeout: 45000 });
    const initial = await state();
    await markdown.click();
    const field = page.getByRole('textbox', { name: 'Markdown', exact: true });
    const original = await field.inputValue();
    await field.fill(original + '\n[#空白 1.5s]\n[旁白] 工作室混音验收。');
    await page.getByRole('button', { name: '可视化剧本' }).click();
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await expect(page.getByRole('status').filter({ hasText: '草稿已保存' })).toBeVisible();
    const saved = await state();
    expect(saved.draft.chapters[0].lines.at(-1).gap).toBe(1.5);
    const conflict = await request.patch(project, { data: { revision: initial.revision, draft: initial.draft } });
    expect((await conflict.json()).err).toBe('revision.conflict');

    const auditionLine = page.locator('.utterance textarea').last();
    await auditionLine.focus();
    await auditionLine.evaluate((element: HTMLTextAreaElement) => element.setSelectionRange(0, 3));
    await page.getByRole('button', { name: '段落试听与历史' }).click();
    await page.getByRole('button', { name: '生成选区试听' }).click();
    await expect(page.getByRole('dialog').locator('audio')).toHaveAttribute('src', /asset\/.*wav/, {
        timeout: 45000,
    });
    page.once('dialog', (dialog) => dialog.accept());
    await page.getByRole('button', { name: '使用这次录音' }).click();

    await expect(auditionLine).toHaveValue('工作室混音验收。');

    // A valid local mono PCM file is decoded by Chromium and uploaded through the private studio endpoint.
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
    await page.locator('input[type=file]').setInputFiles({ name: 'bell.wav', mimeType: 'audio/wav', buffer: wav });
    await expect(page.getByText('音效 · bell.wav')).toBeVisible();
    await page.getByRole('button', { name: '生成版本', exact: true }).click();
    await expect.poll(async () => (await state()).jobs[0].status, { timeout: 60000 }).toBe('completed');
    const first = (await state()).versions[0];
    expect(first.status).toBe('ready');
    expect(
        (await request.get(server.replace('/api', '') + '/media/audio/' + first.id + '/chapter/1.mp3')).status(),
    ).toBe(404);
    await page.getByRole('button', { name: '发布管理' }).click();
    await page.getByRole('button', { name: '试听版本' }).first().click();
    await expect(page.locator('audio')).toHaveAttribute('src', /media\/audio-studio/);
    const mediaPath = await page.locator('audio').getAttribute('src');
    const firstAudio = await (await request.get('http://127.0.0.1:8091' + mediaPath)).body();
    expect(firstAudio.length).toBeGreaterThan(100);
    const archive = await request.get('http://127.0.0.1:8091/media/audio-studio/' + first.id + '/book.zip');
    expect((await archive.body()).subarray(0, 2).toString()).toBe('PK');
    await page.getByRole('button', { name: '设为已发布' }).first().click();
    await expect.poll(async () => (await state()).versions[0].status).toBe('published');
    // A cancelled newer edition must leave the last complete chapter baseline selectable.
    const control = 'http://127.0.0.1:8091/_test/offline';
    await request.post(control, { data: { hold: true } });
    try {
        const generation = await (
            await request.post(project + '/versions', { data: { revision: (await state()).revision } })
        ).json();
        expect(generation.err).toBe('ok');
        await expect.poll(async () => (await state()).jobs[0].status, { timeout: 45000 }).toBe('generating');
        await request.patch(server + '/audio-job/' + generation.job.id, { data: { action: 'cancel' } });
        await expect.poll(async () => (await state()).jobs[0].status, { timeout: 45000 }).toBe('cancelled');
    } finally {
        await request.post(control, { data: { hold: false } });
    }
    await page.reload();
    const visibleLines = page.locator('.utterance textarea');
    await visibleLines.last().fill('  这是新版本的台词。　');
    await page.getByRole('button', { name: '重新生成当前章' }).click();
    await expect.poll(async () => (await state()).versions.length, { timeout: 15000 }).toBe(3);
    await expect.poll(async () => (await state()).jobs[0].status, { timeout: 60000 }).toBe('completed');
    const second = (await state()).versions[0];
    expect(second.chapter_count).toBe(first.chapter_count);
    expect(second.revision_of_edition_id).toBe(first.id);
    const prior = await (await request.get(server + '/audio/' + first.id + '/studio-version')).json();
    expect(prior.snapshot.chapters[0].lines.at(-1).text).toBe('工作室混音验收。');
    await page.getByRole('button', { name: '发布管理' }).click();
    await page.getByRole('button', { name: '设为已发布' }).first().click();
    await expect.poll(async () => (await state()).versions[0].status).toBe('published');
    await page.getByRole('button', { name: '设为已发布' }).last().click();
    await expect
        .poll(async () => (await state()).versions.find((v: any) => v.id === first.id).status)
        .toBe('published');
    expect((await state()).draft.chapters[0].lines.at(-1).text).toBe('这是新版本的台词。');
    const publicMix = await request.get('http://127.0.0.1:8091/media/audio/' + first.id + '/chapter/1.mp3');
    expect(await publicMix.body()).toEqual(firstAudio);
    await page.goto('/audio-studio');
    await page.getByRole('link', { name: new RegExp(saved.draft.title) }).click();
    await expect(page.locator('.utterance textarea').last()).toHaveValue('这是新版本的台词。');
    await page.setViewportSize({ width: 1440, height: 900 });
    const devtools = await page.context().newCDPSession(page);
    const layout = await devtools.send('Page.getLayoutMetrics');
    expect(layout.cssLayoutViewport.clientWidth).toBe(1440);
    await devtools.detach();
    await page.screenshot({ path: test.info().outputPath('desktop.png') });
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(page.getByRole('button', { name: '生成版本', exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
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
