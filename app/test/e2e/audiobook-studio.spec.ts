import { readFileSync } from 'node:fs';
import { expect, test, type Page, type Route } from '@playwright/test';

function tone(seconds = 1) {
    const wav = Buffer.alloc(44 + seconds * 16000);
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
    wav.writeUInt32LE(seconds * 16000, 40);
    for (let i = 0; i < seconds * 8000; i++) wav.writeInt16LE(Math.round(1000 * Math.sin(i / 6)), 44 + i * 2);
    return wav;
}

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
    const progress = f.getByRole('progressbar', { name: '识别角色中' });
    await expect(progress).toHaveClass(/v-progress-linear--active/);
    await expect(f.locator('.wizard-nav > .back:first-child')).toHaveText('书籍详情');
    await expect(progress).toHaveCSS('height', '4px');
    await expect(f.locator('progress')).toHaveCount(0);
    await expect(f.locator('.cast-list .item').first()).toContainText('旁白', { timeout: 45000 });
    await expect(progress).toHaveCount(0);
    await expect(f.locator('.cast-list')).toHaveCSS('overflow-y', 'auto');
    await expect(f.getByRole('button', { name: '继续校对剧本' })).toBeEnabled({ timeout: 45000 });
    await f.locator('.cast-list .item').first().click();
    await f.getByRole('button', { name: '更换角色头像' }).click();
    await f.getByRole('button', { name: '古风仙侠' }).click();
    await f.getByRole('button', { name: '书生', exact: true }).click();
    await f.getByRole('button', { name: '确定', exact: true }).click();
    await f.locator('.cast-delivery [name=speed]').selectOption('x1.1');
    await f.locator('.cast-attributes summary').click();
    await f.locator('.cast-attributes [name=region]').selectOption('北京');
    await f.getByRole('button', { name: '继续校对剧本' }).click({ timeout: 45000 });
    await test.step('compare the live editor shell against the original design', () => expectDemoLayout(page));
    const narrator = f.locator('.cast-row').first();
    await expect(narrator.locator('.role-avatar.illustrated')).toHaveCount(1);
    const meter = await narrator.locator('.share-meter').boundingBox();
    const title = await narrator.locator('.cast-name strong').boundingBox();
    expect(meter?.x).toBeCloseTo(title!.x, 0);
    await narrator.hover();
    await narrator.getByRole('button', { name: '旁白的角色设置' }).click();
    await expect(f.locator('.role-form [name=speed]')).toHaveValue('x1.1');
    await expect(f.locator('.role-form [name=region]')).toHaveValue('北京');
    await f.locator('.role-form [name=age_group]').selectOption('老年');
    await expect.poll(async () => (await state()).draft.characters[0].age_group).toBe('老年');
    const saved = (await state()).draft;
    expect(saved.characters[0]).toMatchObject({ speed: 'x1.1', region: '北京' });
    expect(saved.editor.profiles[0].avatar).toBe('historical-0');
    await f.locator('[data-panel="project"]').click();
    await f.getByLabel('项目语音模型').selectOption({ label: 'Qwen3 TTS' });
    await f.locator('#modeMarkdown').click();
    const source = f.locator('#sourceText');
    await source.fill((await source.inputValue()) + '\n[#空白 0.5s]\n[@旁白] 工作室混音验收。');
    await f.locator('#applySource').click();
    await f.locator('#modeVisual').click();
    const row = f.locator('#script .line-copy').last();
    await expect(row).toHaveText('工作室混音验收。');
    await f.locator('#saveDraft').click();
    await expect.poll(async () => (await state()).draft.chapters[0].lines.at(-1)?.text).toBe('工作室混音验收。');
    await row.click();
    await row.evaluate((e) => e.ownerDocument.getSelection()!.setBaseAndExtent(e.firstChild!, 0, e.firstChild!, 3));
    await expect(f.locator('#generateLine')).toContainText('生成选区');
    await f.locator('#generateLine').click();
    await expect
        .poll(async () => (await state()).draft.editor?.history?.[0]?.[1]?.length ?? 0, { timeout: 60000 })
        .toBeGreaterThan(0);
    await f.locator('#paragraphSettings').click();
    await f.getByRole('button', { name: /查看 .* 次生成/ }).click();
    await f.getByRole('button', { name: '恢复此版' }).click();
    await expect(row).toHaveText('工作室混音验收。');
    const wav = tone();
    await f.locator('#addTrack').click();
    await f.locator('#modal input[type=file]').setInputFiles({ name: 'bell.wav', mimeType: 'audio/wav', buffer: wav });
    await expect(f.locator('.audio-region.sfx')).toContainText('bell.wav');
    await f.locator('#generate').click();
    const confirmation = f.locator('#modal');
    await expect(confirmation.locator('#batchScope')).toHaveValue('0');
    await expect(confirmation).not.toContainText('待生成');
    await expect(confirmation.locator('.edition-box')).toHaveCount(0);
    await confirmation.locator('#batchScope').selectOption('1');
    await expect(confirmation).toContainText('首个版本将只包含当前章节。');
    await expect(confirmation.locator('.edition-box')).toHaveCount(0);
    await expect(confirmation.getByRole('button', { name: '生成当前章节', exact: true })).toBeVisible();
    await confirmation.locator('#batchScope').selectOption('0');
    await expect(confirmation).not.toContainText('待生成');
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
    const replaceLine = async (text: string) => {
        await row.click();
        await row.evaluate((el) => {
            const node = el.firstChild!;
            el.ownerDocument.getSelection()!.setBaseAndExtent(node, 0, node, node.textContent!.length);
        });
        await page.keyboard.insertText(text);
        await expect(row).toHaveText(text.trim());
    };
    await replaceLine('生成后继续编辑本段。');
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
    await replaceLine('  这是新版本的台词。　');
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
    await page.locator('a.project[href="/audio-studio/1?from=studio"]').click();
    await expect(row).toHaveText('这是新版本的台词。');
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

test('keeps Talebook navigation through setup and restores it when leaving the full-screen editor', async ({ page }) => {
    const frame = page.frameLocator('iframe.studio-document');
    const appbar = page.getByRole('banner').filter({ has: page.getByRole('combobox') });
    const home = page.getByRole('navigation').getByRole('link', { name: '首页', exact: true });
    await page.goto('/audio-jobs');
    await expect(page).toHaveURL('/audio-studio');
    await expect(page.getByText('执行记录')).toHaveCount(0);
    await expect(page.locator('.upload-btn')).toHaveCount(0);
    await page.getByRole('button', { name: '创建新项目' }).click();
    await page.getByTestId('select-audiobook-book-1').click();
    await page.getByRole('textbox', { name: '项目名称' }).fill('全新演绎');
    await page.getByRole('button', { name: '创建项目', exact: true }).click();
    await expect(page).toHaveURL(/audio-studio\/1\?create=1&project=[a-f0-9]{32}$/);
    await expect(frame.getByRole('heading', { name: '创建有声书' })).toBeVisible();
    await expect(page.locator('.upload-btn')).toHaveCount(0);
    const back = frame.locator('.wizard-nav > .back:first-child');
    await expect(back).toHaveText('有声书工作室');
    await expect(frame.locator('.wizard-foot > .back')).toHaveCount(0);
    const backBox = (await back.boundingBox())!;
    const start = (await frame.locator('#createJob').boundingBox())!;
    expect(backBox.x).toBeLessThan(start.x);
    expect(backBox.y + backBox.height).toBeLessThan(start.y);
    await expect(appbar).toBeVisible();
    const navigation = page.locator('.v-navigation-drawer');
    const menu = page.getByRole('button', { name: '切换侧边导航' });
    await expect(navigation).toHaveCSS('width', '56px');
    await expect(menu).toHaveAttribute('aria-expanded', 'false');
    await home.click({ trial: true });
    await menu.click();
    await expect(navigation).toHaveCSS('width', '240px');
    await menu.click();
    await expect(navigation).toHaveCSS('width', '56px');
    await frame.getByRole('button', { name: '开始识别角色' }).click();
    await expect(frame.locator('.wizard:has(.casting) .wizard-nav > .back:first-child')).toHaveText('有声书工作室', { timeout: 45000 });
    await frame.getByRole('button', { name: '继续校对剧本' }).click({ timeout: 45000 });
    await expect(frame.getByRole('tab', { name: '剧本编辑' })).toBeVisible();
    await expect(appbar).toHaveCount(0);
    await expect(home).toHaveCount(0);
    const viewport = page.viewportSize()!;
    await expect.poll(() => page.locator('iframe.studio-document').boundingBox()).toEqual({ x: 0, y: 0, ...viewport });
    await frame.getByRole('button', { name: '工作室菜单' }).click();
    await frame.getByRole('menuitem', { name: '返回有声书工作室' }).click();
    await expect(page).toHaveURL('/audio-studio');
    await expect(appbar).toBeVisible();
    await expect(navigation).toHaveCSS('width', '240px');
    const card = page.getByRole('link', { name: /全新演绎/ });
    await expect(card).toBeVisible();
    await expect(page.locator('a.project').first()).toContainText('全新演绎');
    await page.getByRole('button', { name: '列表视图' }).click();
    await expect(page.locator('.projects.rows')).toBeVisible();
    await page.locator('.shelf-filters select').selectOption('published');
    await expect(card).toHaveCount(0);
    await page.locator('.shelf-filters select').selectOption('all');
    await page.locator('.studio-search input').fill('全新演绎');
    await expect(page.locator('a.project')).toHaveCount(1);
    await expect(card).toBeVisible();
    await home.click();
    await expect(page).toHaveURL('/');
    await expect(page.locator('.upload-btn')).toBeVisible();
});


test('filters the initial cast without losing a selected voice', async ({ page }) => {
    await page.route('**/api/book/1/audio-studio?**', (route) => route.fulfill({
        json: {
            err: 'ok',
            revision: 1,
            versions: [],
            jobs: [{ id: 123, mode: 'advanced', status: 'awaiting_review', config: {} }],
            casting: {
                chapter_count: 12,
                samples: { 小林: [['第一章', '要走了吗？']] },
                characters: [
                    { name: '旁白' },
                    { name: '小林' },
                    { name: '小张', voice_description: '共用音色 · 中年男子' },
                    ...Array.from({ length: 90 }, (_, i) => ({ name: '声音' + i })),
                ],
            },
        },
    }));
    await page.goto('/audio-studio/1?create=1');
    const frame = page.frameLocator('iframe.studio-document');
    const search = frame.getByRole('searchbox', { name: '搜索角色' });
    await search.fill('小林');
    await expect(frame.locator('.cast-detail .quote')).toContainText('要走了吗？');
    await frame.locator('#firstVoice').selectOption('1');
    await search.fill('未知');
    await expect(frame.getByText('没有匹配的角色')).toBeVisible();
    await search.clear();
    const shared = frame.getByRole('button', { name: '共用音色 · 1' });
    await shared.click();
    await expect(frame.locator('.cast-list .item:visible')).toHaveCount(1);
    await expect(frame.locator('.cast-detail h2')).toHaveText('小张');
    await expect(frame.getByRole('button', { name: '试听音色样例' })).toBeVisible();
    await shared.click();
    await search.fill('小林');
    await expect(frame.locator('#firstVoice')).toHaveValue('1');
    await expect(frame.locator('#castContinue')).toBeEnabled();
});

test('cast preview reads both displayed lines in the selected voice and pauses in place', async ({ page }) => {
    const voice = 'zh-CN-YunxiaNeural';
    const requests: unknown[] = [];
    await page.route('**/api/audio-voices?all_languages=1', route => route.fulfill({ json: {
        err: 'ok', catalog: { voices: [{ engine: 'edgetts', voice_id: voice, gender: '男', preview_url: '/sample.mp3' }] },
    } }));
    await page.route('**/api/book/1/audio-studio**', route => {
        const request = route.request();
        if (request.url().endsWith('/takes')) {
            requests.push(request.postDataJSON().preview);
            return route.fulfill({ json: { err: 'ok', take: { asset: 'a'.repeat(64) } } });
        }
        const state = { err: 'ok', revision: 1, versions: [], jobs: [{ id: 123, mode: 'advanced', status: 'awaiting_review', config: {} }] };
        return route.fulfill({ json: request.url().includes('?') ? { ...state, casting: {
            chapter_count: 2, characters: [{ name: '旁白' }, { name: '小林' }],
            samples: { 小林: [['第一章', '要走了吗？'], ['第二章', '等等我！']] },
        } } : { ...state, draft: { opening: { id: 'a'.repeat(32) } } } });
    });
    await page.route('**/media/audio-studio/1/asset/**', route => route.fulfill({ contentType: 'audio/wav', body: tone() }));
    await page.goto('/audio-studio/1?create=1');
    const f = page.frameLocator('iframe.studio-document');
    await f.locator('#firstVoice').selectOption({ label: '普通话 · 云夏 · 少年男声' });
    const play = f.getByRole('button', { name: '试听书中对白' });
    await play.click();
    await f.getByRole('button', { name: '暂停试听' }).click();
    expect(requests).toEqual(['要走了吗？', '等等我！'].map(text => ({ text, voice, engine: 'edgetts', stream: true })));
    await f.getByRole('button', { name: '继续试听' }).click();
    await expect(play).toBeVisible();
    expect(requests).toHaveLength(2);
});

test('keeps original chapter numbers in casting, Markdown and narration after moving or renaming', async ({ page }) => {
    const line = (id: string, text: string) => ({ id, text, tag: '旁白', gap: 0 });
    const draft = {
        title: '选角', author: '', description: '', cover: '', opening: line('a', '选角'),
        characters: [{ name: '旁白' }], assets: {}, editor: { phase: 'cast' },
        chapters: [
            { id: 1, title: '序言', heading: line('b', '朗读开场'), tracks: [], lines: [line('c', '开场白。')] },
            { id: 2, title: '第一章 启程', heading: line('d', '第一章 启程'), tracks: [], lines: [line('e', '启程了。')] },
        ],
    };
    await page.route('**/api/book/1/audio-studio**', route => route.fulfill({
        json: { err: 'ok', revision: 2, jobs: [{ id: 123, mode: 'advanced', status: 'awaiting_review', config: {} }],
            versions: [], draft },
    }));
    await page.goto('/audio-studio/1?create=1');
    const f = page.frameLocator('iframe.studio-document');
    await expect(f.locator('.cast-detail .quote small')).toHaveText(['序言', '第一章 启程']);
    await f.getByRole('button', { name: '继续校对剧本' }).click();
    const rows = f.locator('#script .line-copy');
    const chapter = f.locator('.chapter-row').filter({ hasText: '第一章 启程' });
    await chapter.locator('.chapter-name').click();
    await chapter.locator('.chapter-grip').press('ArrowUp');
    await expect(rows).toHaveText(['选角', '第一章 启程', '启程了。']);
    await f.locator('#modeMarkdown').click();
    await expect(f.locator('#rawChapterTitle')).toHaveText('第一章 启程');
    await f.locator('#modeVisual').click();
    const rename = async (name: string, newName: string) => {
        const row = f.locator('.chapter-row').filter({ hasText: name });
        await row.hover();
        await row.locator('.chapter-more').click();
        await f.getByRole('menuitem', { name: '重命名' }).click();
        await f.locator('#modal input').fill(newName);
        await f.locator('#modal').getByRole('button', { name: '保存' }).click();
    };
    await rename('第一章 启程', '第一章 远行');
    await expect(rows.nth(1)).toHaveText('第一章 远行');
    await rename('序言', '前言');
    await f.locator('.chapter-name').filter({ hasText: '前言' }).click();
    await expect(rows.first()).toHaveText('朗读开场');
});

test('native selection spans paragraphs in both directions and keeps controls out of copied text', async ({ page }) => {
    const line = (id: string, text: string, locked = false) => ({ id, text, tag: '旁白', gap: 0, locked });
    const draft = {
        title: '跨段编辑', author: '', description: '', cover: '', opening: line('a', '跨段编辑'),
        characters: [{ name: '旁白' }, { name: '小林' }], assets: {}, editor: { phase: 'script' },
        chapters: [{
            id: 1, title: '第一章', heading: line('b', '第一章'), tracks: [],
            lines: [line('c', '窗外的雨停了。'), { ...line('d', '片刻之后。'), gap: 1.5 }, line('e', '门再一次打开。'), line('f', '锁定的段落。', true)],
        }],
    };
    await page.route('**/api/book/1/audio-studio**', (route) => route.fulfill({
        json: { err: 'ok', revision: 2, jobs: [{ id: 123, mode: 'advanced', status: 'awaiting_review', config: {} }],
            versions: [], draft },
    }));
    await page.goto('/audio-studio/1?create=1');
    const f = page.frameLocator('iframe.studio-document');
    const box = f.locator('#script');
    const rows = box.locator('.line-copy');
    await expect(rows).toHaveCount(6);
    await page.keyboard.press('Tab');
    await box.focus();
    await expect(f.locator('#main')).toHaveCSS('outline-width', '2px');
    const point = async (i: number, offset: number) => {
        const rect = (await rows.nth(i).boundingBox())!;
        return [rect.x + offset * 16 + 1, rect.y + rect.height / 2] as const;
    };
    const drag = async (start: readonly [number, number], end: readonly [number, number]) => {
        await page.mouse.move(...start);
        await page.mouse.down();
        await page.mouse.move(...end, { steps: 10 });
        await page.mouse.up();
    };
    const copy = () => box.evaluate((el) => {
        const w = el.ownerDocument.defaultView!;
        const dt = new w.DataTransfer();
        el.dispatchEvent(new w.ClipboardEvent('copy', { clipboardData: dt, cancelable: true, bubbles: true }));
        return dt.getData('text/plain');
    });
    const from = await point(2, 2);
    const to = await point(4, 3);
    await drag(from, to);
    await expect.poll(copy).toBe('的雨停了。\n片刻之后。\n门再一');
    await expect(f.locator('#generateLine')).toContainText('生成 3 个片段');
    await drag(to, from);
    await expect.poll(copy).toBe('的雨停了。\n片刻之后。\n门再一');
    await page.keyboard.press('Shift+ArrowLeft');
    await expect.poll(copy).toBe('外的雨停了。\n片刻之后。\n门再一');
    await page.keyboard.press('Shift+ArrowRight');
    await page.keyboard.insertText('此时');
    await expect(rows.nth(2)).toHaveText('窗外此时次打开。');
    await f.locator('#undo').click();
    await expect(rows).toHaveCount(6);
    await drag(await point(4, 2), await point(5, 2));
    await page.keyboard.press('Backspace');
    await expect(rows.nth(5)).toHaveText('锁定的段落。');
    await rows.nth(3).click();
    await page.keyboard.press('End');
    await page.keyboard.press('Enter');
    await page.keyboard.insertText('新段落');
    await expect(rows.nth(4)).toHaveText('新段落');
    for (let i = 0; i < 3; i++) await page.keyboard.press('Shift+ArrowLeft');
    await expect.poll(copy).toBe('新段落');
    await page.keyboard.insertText('替换整段');
    await expect(rows.nth(4)).toHaveText('替换整段');
    await page.keyboard.press('ControlOrMeta+a');
    await expect.poll(copy).toBe('跨段编辑\n第一章\n窗外的雨停了。\n片刻之后。\n替换整段\n门再一次打开。\n锁定的段落。');
});

async function auditionProject(page: Page, language = 'zh-CN', phase = 'script', cloud = false, emotion = false) {
    const line = (id: string, text: string) => ({ id, text, tag: '旁白', gap: 0 });
    const catalog = JSON.parse(readFileSync(new URL('../../../voicebook/src/book2audio/edge_voices.json', import.meta.url), 'utf8'));
    const voices: Record<string, string>[] = Object.keys(catalog).flatMap(locale => Object.keys(catalog[locale]).flatMap(gender =>
        catalog[locale][gender].map((id: string) => ({ engine: 'edgetts', locale, voice_id: id, gender: gender === 'Male' ? '男' : '女' }))));
    if (cloud) voices.push(
        { engine: 'openai', voice_id: 'cedar', label: 'Cedar', gender: '男' },
        { engine: 'openai', voice_id: 'marin', label: 'Marin', gender: '女' },
        { engine: 'doubao3', voice_id: 'multi_female_tuanzi_v3_uranus_bigtts', label: '团子', gender: '女' },
        { engine: 'doubao', voice_id: 'zh_male_m191_uranus_bigtts', label: '云舟', gender: '男' },
    );
    await page.route('**/api/audio-voices?all_languages=1', route => route.fulfill({ json: { err: 'ok', catalog: { voices } } }));
    const state = {
        err: 'ok', revision: 2, jobs: [{ id: 123, mode: 'advanced', status: 'awaiting_review', config: {} }],
        versions: [], draft: {
            title: '夜雨', language, author: '', description: '', cover: '', opening: line('a', '夜雨'),
            characters: [{ name: '旁白', voice_overrides: { edgetts: 'zh-CN-YunxiNeural' } }],
            assets: {}, editor: { phase, voices: [0], voiceOptions: [{ name: '旧音色', edgetts: 'zh-CN-YunxiNeural' }] },
            chapters: [{ id: 1, title: '第一章', heading: line('b', '第一章'), tracks: [], lines: [line('c', '雨停了。')] }],
        },
    };
    if (emotion) {
        state.draft.characters.push({ name: '杨间', voice_overrides: { edgetts: 'zh-CN-YunxiNeural' } });
        state.draft.chapters[0].lines = [
            line('c', '杨间惊讶地说：'),
            { ...line('d', '他要走么？'), tag: '杨间@惊讶' },
            { ...line('e', '我不知道。'), tag: '杨间' },
        ];
    }
    const requests: {voice: string; text: string; prompt?: string}[] = [];
    const replies: ((success?: boolean) => void)[] = [];
    await page.route('**/api/book/1/audio-studio**', async route => {
        const req = route.request();
        if (req.url().endsWith('/tone-review')) return route.fallback();
        if (req.url().endsWith('/takes')) {
            requests.push(req.postDataJSON().preview);
            const ok = await new Promise<boolean>(resolve => replies.push((value = true) => resolve(value)));
            return route.fulfill({ json: ok ? { err: 'ok', take: { asset: 'a'.repeat(64) } } : { err: 'voicebook.unavailable', msg: '试听暂不可用' } });
        }
        if (req.url().endsWith('/assets')) return route.fulfill({ json: { err: 'ok', asset: 'b'.repeat(64) } });
        if (req.method() === 'PATCH') {
            state.draft = req.postDataJSON().draft;
            state.revision++;
        }
        return route.fulfill({ json: state });
    });
    await page.route('**/media/audio-studio/1/asset/**', route => route.fulfill({ contentType: 'audio/wav', body: tone(3) }));
    await page.goto('/audio-studio/1?create=1');
    const f = page.frameLocator('iframe.studio-document');
    return { f, state, requests, replies };
}

test('shows the completed tone review once and only updates matching dialogue on explicit approval', async ({ page }) => {
    let polls = 0;
    await page.route('**/api/book/1/audio-studio/tone-review', route => route.fulfill({ json: {
        err: 'ok', run: 'sample', status: ++polls === 1 ? 'running' : 'ready',
        suggestions: [
            { id: 'd', tag: '杨间', text: '他要走么？', tags: ['[大喊]'] },
            { id: 'e', tag: '杨间', text: '我不知道。', tags: ['[紧张]'] },
            { id: 'c', tag: '旁白', text: '旧文本', tags: ['[开心]'] },
        ],
    } }));
    const { f, state } = await auditionProject(page, 'zh-CN', 'script', false, true);
    const tools = f.locator('[data-panel="tools"]');
    await expect(tools.locator('.tone-count')).toHaveText('1', { timeout: 15000 });
    await expect(tools.locator('.tone-count')).toBeVisible();
    await tools.click();
    await expect(tools.locator('.tone-count')).toBeHidden();
    await f.getByRole('button', { name: /AI 语气优化/ }).click();
    await expect(f.locator('#toolPage')).toBeVisible();
    for (const selector of ['.shell header', '#sidebar', '.rail', '.timeline']) await expect(f.locator(selector)).toBeVisible();
    await expect(f.locator('#chapterNav')).toBeHidden();
    await expect(f.locator('#main')).toBeHidden();
    await expect(f.locator('dialog[open]')).toHaveCount(0);
    const choice = f.locator('.tone-choice input');
    await expect(choice).toHaveCount(1);
    await f.getByRole('button', { name: '取消全选' }).click();
    await expect(f.getByRole('button', { name: '应用到 0 段' })).toBeDisabled();
    await f.getByRole('button', { name: '全选', exact: true }).click();
    await choice.uncheck();
    await choice.check();
    const last = () => state.draft.chapters[0].lines[2].text;
    expect(last()).toBe('我不知道。');
    await f.getByRole('button', { name: '应用到 1 段' }).click();
    await expect.poll(last).toBe('[紧张]我不知道。');
    await f.locator('#undo').click();
    await expect.poll(last).toBe('我不知道。');
    await page.reload();
    await expect(f.locator('#script')).toBeVisible();
    await expect(tools.locator('.tone-count')).toBeHidden();
});

test('opens each paragraph tool in its own page and returns to the selected line', async ({ page }) => {
    const { f, state } = await auditionProject(page);
    await f.locator('#script .line-copy').filter({ hasText: '雨停了。' }).click();
    await f.locator('[data-panel="tools"]').click();
    await f.locator('.tool-row').nth(2).click();
    await expect(f.locator('#toolPage')).toHaveAttribute('data-tool', 'voice');
    for (const [i, name] of ['text', 'denoise', 'voice', 'record'].entries()) {
        const entry = f.locator('.tool-row').nth(i);
        await entry.click();
        await expect(f.locator('#toolPage')).toHaveAttribute('data-tool', name);
        await expect(f.locator('#toolPage')).toBeVisible();
        await expect(f.locator('.tool-original')).toHaveText('雨停了。');
        await expect(f.locator('dialog[open]')).toHaveCount(0);
        if (i === 0) {
            await f.locator('.tool-text').fill('雨停了！');
            await f.getByRole('button', { name: '应用到段落' }).click();
            await expect.poll(() => state.draft.chapters[0].lines[0].text).toBe('雨停了！');
            await f.locator('#undo').click();
        } else if (i === 1) await page.evaluate(() => history.back());
        else await f.locator('#toolBack').click();
        await expect(f.locator('#toolPage')).toBeHidden();
        await expect(f.locator('#main')).toBeVisible();
        await expect(entry).toBeVisible();
    }
});

async function holdPreviewAfterFirstPacket(page: Page) {
    await page.addInitScript(() => {
        const original = window.fetch;
        window.fetch = async (url, options) => {
            if (!String(url).endsWith('/takes')) return original(url, options);
            const stream = new ReadableStream({
                start(controller) {
                    const pcm = btoa('\x10\x00'.repeat(6000));
                    controller.enqueue(new TextEncoder().encode(JSON.stringify({ pcm }) + '\n'));
                    options?.signal?.addEventListener('abort', () => {
                        document.body.dataset.cancelled = 'yes';
                        controller.close();
                    });
                },
            });
            return new Response(stream, { headers: { 'Content-Type': 'application/x-ndjson' } });
        };
        const start = AudioBufferSourceNode.prototype.start;
        AudioBufferSourceNode.prototype.start = function (...args) {
            if (this.context instanceof AudioContext) document.body.dataset.played = String(this.buffer?.length);
            return start.apply(this, args);
        };
    });
}

test('streams the draft before the first response ends and discards incomplete takes', async ({ page }) => {
    await holdPreviewAfterFirstPacket(page);
    const { f, state } = await auditionProject(page);
    await f.locator('#play').click();
    await expect(f.locator('body')).toHaveAttribute('data-played', /[1-9]/);
    await expect(f.locator('#playStatus')).toBeEmpty();
    await f.locator('#play').click();
    await expect(page.locator('body')).toHaveAttribute('data-cancelled', 'yes');
    expect(state.revision).toBe(2);
});

test('starts cast audio before the first response ends and stops all scheduled packets on voice change', async ({ page }) => {
    await holdPreviewAfterFirstPacket(page);
    const { f } = await auditionProject(page, 'zh-CN', 'cast');
    const play = f.getByRole('button', { name: '试听书中对白' });
    await play.click();
    await expect(f.locator('body')).toHaveAttribute('data-played', '6000');
    await f.getByRole('button', { name: '暂停试听' }).click();
    await expect(f.getByRole('button', { name: '继续试听' })).toBeVisible();
    await f.locator('#firstVoice').selectOption({ label: '普通话 · 云夏 · 少年男声' });
    await expect(page.locator('body')).toHaveAttribute('data-cancelled', 'yes');
    await expect(play).toBeVisible();
});

test('plays immediately after one paragraph, prefetches only one and reuses saved audio on reload', async ({ page }) => {
    const { f, state, requests, replies } = await auditionProject(page);
    const play = f.locator('#play');
    await play.click();
    await expect(f.locator('#playStatus')).toHaveText('正在生成试听…');
    await expect.poll(() => requests.length).toBe(1);
    expect(requests[0]).toMatchObject({ text: '夜雨', voice: 'zh-CN-YunxiNeural' });
    replies[0]();
    await expect.poll(() => requests.length).toBe(2);
    expect(requests[1].text).toBe('第一章');
    await expect(f.locator('#clock')).toContainText('0:01');
    expect(requests).toHaveLength(2);
    await play.click();
    replies[1]();
    await expect(play).toHaveAccessibleName('从播放头试听多轨混音');
    await expect.poll(() => state.revision).toBeGreaterThan(2);
    await page.reload();
    await f.locator('#playOptions').click();
    await f.getByLabel('段落后暂停').check();
    await f.getByRole('button', { name: '完成', exact: true }).click();
    await play.click();
    await expect(f.locator('#clock')).toContainText('0:01');
    await expect(play).toHaveAccessibleName('从播放头试听多轨混音');
    expect(requests).toHaveLength(2);
    expect(state.versions).toHaveLength(0);
});

test('stopping a pending preview never starts playback and failed requests can be retried', async ({ page }) => {
    const { f, requests, replies } = await auditionProject(page);
    const play = f.locator('#play');
    await play.click();
    await expect.poll(() => requests.length).toBe(1);
    await play.click();
    await expect(f.locator('#playStatus')).toBeEmpty();
    replies[0]();
    await f.locator('#next').click();
    await play.click();
    await expect.poll(() => requests.length).toBe(2);
    expect(requests[1].text).toBe('第一章');
    replies[1](false);
    await expect(f.locator('#toast')).toHaveText('试听暂不可用');
    await expect(play).toHaveAccessibleName('从播放头试听多轨混音');
    await f.locator('#playOptions').click();
    await f.getByLabel('提前生成').uncheck();
    await f.getByRole('button', { name: '完成', exact: true }).click();
    await play.click();
    await expect.poll(() => requests.length).toBe(3);
    replies[2]();
    await expect(f.locator('#clock')).not.toBeEmpty();
    await play.click();
    expect(requests.map(r => r.text)).toEqual(['夜雨', '第一章', '第一章']);
});

test('old Chinese projects get all Chinese voices, keep stable assignments and can audition a new voice', async ({ page }) => {
    const { f, state, requests, replies } = await auditionProject(page, 'zho');
    const narrator = f.locator('.cast-row').first();
    await narrator.hover();
    await narrator.getByRole('button', { name: '旁白的角色设置' }).click();
    const picker = f.getByRole('button', { name: '选择角色音色' });
    await expect(picker).toContainText('云希');
    await picker.click();
    await expect(f.locator('.picker-row')).toHaveCount(14);
    await expect(f.locator('.voice-locale')).toHaveText(['普通话', '东北话', '陕西话', '粤语（香港）', '普通话（台湾）']);
    await f.getByRole('button', { name: '试听云龙 · 男声' }).click();
    await expect.poll(() => requests[0]?.voice).toBe('zh-HK-WanLungNeural');
    replies[0]();
    await f.getByRole('button', { name: '云龙 · 男声', exact: true }).click();
    await expect.poll(() => state.draft.characters[0].voice_overrides.edgetts).toBe('zh-HK-WanLungNeural');
    await page.reload();
    await expect(picker).toContainText('云龙');
});

test('casting filters by manuscript language independently of UI language', async ({ page }) => {
    const { f } = await auditionProject(page, 'en-US', 'cast');
    await expect(f.locator('#firstVoice option').first()).toBeAttached();
    const options = await f.locator('#firstVoice option').allTextContents();
    expect(options.some(label => label.includes('Aria'))).toBeTruthy();
    expect(options.some(label => label.includes('晓晓') || label.includes('Vivian') || label.includes('云希'))).toBeFalsy();
});

for (const ui of [
    { locale: 'en-US', cast: 'Confirm characters and voices', next: 'Review script', narrator: 'Narrator',
        script: 'Script', activity: 'Activity', publishing: 'Publishing', generate: 'Generate project', age: 'Older adult' },
    { locale: 'ru-RU', cast: 'Проверьте персонажей и голоса', next: 'Перейти к сценарию', narrator: 'Рассказчик',
        script: 'Сценарий', activity: 'Журнал', publishing: 'Публикации', generate: 'Озвучить проект', age: 'Пожилой' },
]) {
    test(`localizes the studio in ${ui.locale} without translating manuscript data`, async ({ page, context, baseURL }) => {
        await context.addCookies([{ name: 'i18n_redirected', value: ui.locale, url: baseURL! }]);
        await page.setViewportSize({ width: 1236, height: 780 });
        const { f, state } = await auditionProject(page, 'zh-CN', 'cast');
        await expect(f.locator('html')).toHaveAttribute('lang', ui.locale);
        await expect(f.locator('h1:visible')).toHaveText(ui.cast);
        await expect(f.locator('.cast-list')).toContainText(ui.narrator);
        await expect(f.locator('#firstVoice')).toContainText('Yunxi');
        await f.getByRole('button', { name: ui.next }).click();
        await expect(f.getByRole('tab')).toHaveText([ui.script, ui.activity, ui.publishing]);
        await expect(f.locator('#bookCrumb')).toHaveText('夜雨');
        const clipped = await f.locator('.rail button, .header-actions button, .studio-tabs button, .editbar').evaluateAll(
            nodes => nodes.filter(n => n.scrollWidth > n.clientWidth + 1 || n.scrollHeight > n.clientHeight + 1)
                .map(n => n.textContent),
        );
        expect(clipped).toEqual([]);
        await f.locator('#insertTag').click();
        const tags = f.locator('#voiceTagMenu');
        const cue = ui.locale === 'en-US' ? 'Sobs' : 'Всхлип';
        await tags.getByRole('searchbox').fill(cue);
        await expect(tags.getByRole('button', { name: cue })).toHaveAttribute('title', '[sobs]');
        await page.keyboard.press('Escape');
        await expect(tags).toBeHidden();
        const narrator = f.locator('.cast-row').first();
        await narrator.hover();
        await narrator.locator('.cast-actions button').first().click();
        const age = f.locator('.role-form [name=age_group]');
        await age.selectOption({ label: ui.age });
        await expect.poll(() => state.draft.characters[0]).toMatchObject({
            name: '旁白', age_group: '老年', voice_overrides: { edgetts: 'zh-CN-YunxiNeural' },
        });
        await f.locator('#modeMarkdown').click();
        await expect(f.locator('#sourceText')).toHaveValue(/\[@旁白\] 雨停了。/);
        await f.locator('#generate').click();
        await expect(f.getByRole('button', { name: ui.generate, exact: true })).toBeVisible();
        await f.locator('#closeDialog').click();
        for (const [id, title] of [['jobs', ui.activity], ['releases', ui.publishing]]) {
            await f.locator('#tab-' + id).click();
            await expect(f.locator('#' + id + 'Desk h1')).toHaveText(title);
        }
    });
}

test('switches GPT and Doubao without leaking a key or reusing an Edge sample', async ({ page }) => {
    const { f, requests, replies, state } = await auditionProject(page, 'zh-CN', 'script', true);
    for (const [index, engine, voice] of [['2', 'openai', 'marin'], ['3', 'doubao', 'zh_male_m191_uranus_bigtts'], ['4', 'doubao3', 'multi_female_tuanzi_v3_uranus_bigtts']]) {
        await f.locator('[data-panel="project"]').click();
        await f.getByLabel('项目语音模型').selectOption(index);
        await expect(f.getByText(/费用由站点承担/)).toBeVisible();
        await f.locator('[data-panel="roles"]').click();
        const narrator = f.locator('.cast-row').first();
        await narrator.hover();
        await narrator.getByRole('button', { name: '旁白的角色设置' }).click();
        await f.getByLabel('描述', { exact: true }).fill('这是选角备注');
        await f.locator('textarea[data-prompt-scope="role"]').fill('低声朗读');
        await f.getByRole('button', { name: '选择角色音色' }).click();
        await expect(f.locator('.picker-row')).toHaveCount(index === '2' ? 2 : 1);
        const chosen = f.locator(`.picker-row[title="${voice}"]`);
        const i = requests.length;
        await chosen.getByRole('button', { name: /^试听/ }).click();
        await expect.poll(() => requests[i]).toMatchObject({ voice, engine, stream: true, prompt: '低声朗读' });
        expect(JSON.stringify(requests[i])).not.toContain('选角备注');
        replies[i]();
        await chosen.locator('.choose-voice').click();
        await expect.poll(() => state.draft.characters[0].voice_overrides).toMatchObject({ [engine]: voice });
    }
    await page.reload();
    await f.locator('[data-panel="project"]').click();
    await expect(f.getByLabel('项目语音模型')).toHaveValue('4');
    expect(state.draft.characters[0]).toMatchObject({ voice_description: '这是选角备注', prompt: '低声朗读' });
    expect(state.draft.characters[0].voice_overrides).toMatchObject({ openai: 'marin', doubao: 'zh_male_m191_uranus_bigtts', doubao3: 'multi_female_tuanzi_v3_uranus_bigtts' });
    await f.getByLabel('项目语音模型').selectOption('2');
    await f.locator('[data-panel="roles"]').click();
    await expect(f.locator('.cast-row').first()).toContainText('Marin');
});

test('discloses a paid paragraph override in the generation scope', async ({ page }) => {
    const { f } = await auditionProject(page, 'zh-CN', 'script', true);
    await f.locator('#paragraphSettings').click();
    await f.getByText('为此段落覆盖模型', { exact: true }).click();
    await f.getByLabel('段落语音模型').selectOption('2');
    await expect(f.getByText(/费用由站点承担/)).toBeVisible();
    await f.locator('#generate').click();
    await expect(f.locator('#modal')).toContainText(/GPT.*费用由站点承担/);
});

test('delivers the detected tone as a prompt for just one line and lets the editor override it', async ({ page }) => {
    const { f, requests, replies, state } = await auditionProject(page, 'zh-CN', 'script', true, true);
    await f.locator('[data-panel="project"]').click();
    const project = f.locator('textarea[data-prompt-scope="project"]');
    await expect(project).toHaveCount(0);
    await f.getByLabel('项目语音模型').selectOption('2');
    await project.fill('平静讲述');
    const paragraph = f.locator('textarea[data-prompt-scope="paragraph"]');
    const select = async (text: string) => {
        await f.locator('#script .line-copy').filter({ hasText: text }).click();
        await f.locator('#paragraphSettings').click();
    };
    const preview = async (text: string, prompt: string) => {
        const i = requests.length;
        await f.locator('#generateLine').click();
        await expect.poll(() => requests[i]).toMatchObject({ engine: 'openai', text, prompt });
        replies[i]();
        await expect(f.locator('#generateLine')).toContainText('重新生成');
    };
    await select('他要走么？');
    await expect(f.locator('.prompt-emotion')).toContainText('惊讶');
    await expect(paragraph).toHaveAttribute('placeholder', '请用惊讶的语气朗读。');
    await preview('他要走么？', '请用惊讶的语气朗读。');
    await select('我不知道。');
    await expect(f.locator('.prompt-emotion')).toHaveCount(0);
    await preview('我不知道。', '平静讲述');
    await select('他要走么？');
    await paragraph.fill('先迟疑，\n然后提高音调。');
    await preview('他要走么？', '先迟疑，\n然后提高音调。');
    await expect.poll(() => state.draft.chapters[0].lines[1]).toMatchObject({
        text: '他要走么？', tag: '杨间@惊讶', prompt: '先迟疑，\n然后提高音调。',
    });
    await page.reload();
    await select('他要走么？');
    await expect(paragraph).toHaveValue('先迟疑，\n然后提高音调。');
    await paragraph.fill('');
    await expect(f.locator('.prompt-footer')).toContainText('使用识别语气');
    await f.getByRole('button', { name: '移除语气' }).click();
    await expect(paragraph).toHaveAttribute('placeholder', '平静讲述');
    await expect.poll(() => state.draft.chapters[0].lines[1].tag).toBe('杨间');
    await preview('他要走么？', '平静讲述');
});

test('Doubao 3.0 previews the detected cue inline and keeps explicit prompts separate', async ({ page }) => {
    const { f, requests, replies } = await auditionProject(page, 'zh-CN', 'script', true, true);
    await f.locator('[data-panel="project"]').click();
    await f.getByLabel('项目语音模型').selectOption('4');
    await f.locator('textarea[data-prompt-scope="project"]').fill('平静讲述');
    await f.locator('#script .line-copy').filter({ hasText: '他要走么？' }).click();
    await f.locator('#paragraphSettings').click();
    const preview = async (text: string, prompt: string) => {
        const i = requests.length;
        await f.locator('#generateLine').click();
        await expect.poll(() => requests[i]).toMatchObject({ engine: 'doubao3', text, prompt });
        replies[i]();
        await expect(f.locator('#generateLine')).toContainText('重新生成');
    };
    await preview('[惊讶]他要走么？', '平静讲述');
    await f.locator('textarea[data-prompt-scope="paragraph"]').fill('小声追问');
    await preview('他要走么？', '小声追问');
});

test('keeps the script header, cast and inline voice tags separate through edits and reloads', async ({ page }) => {
    const { f, state } = await auditionProject(page, 'zh-CN', 'script', true, true);
    const source = f.locator('#sourceText');
    const visual = f.locator('#modeVisual');
    const raw = f.locator('#modeMarkdown');
    const tags = f.locator('#script .voice-tag');
    await expect(tags).toHaveText(['[惊讶]']);
    await raw.click();
    const original = await source.inputValue();
    expect(original).toMatch(/^---\nschema: voicebook-script\nversion: 2\n---\n\n/);
    expect(original).toContain('[@杨间][惊讶] 他要走么？');
    for (const invalid of [
        original.replace('version: 2', 'version: 7'),
        original.replace('[@杨间][惊讶]', '[抽泣]'),
    ]) {
        await source.fill(invalid);
        await visual.click();
        await expect(f.locator('#sourceError')).not.toBeEmpty();
        await expect(source).toHaveAttribute('aria-invalid', 'true');
        await expect(f.locator('#addSourceRoles')).toBeHidden();
        await expect(source).toHaveValue(invalid);
        await f.locator('#resetSource').click();
        await f.getByRole('button', { name: '取消', exact: true }).click();
        await expect(source).toHaveValue(invalid);
        await f.locator('#resetSource').click();
        await f.getByRole('button', { name: '放弃修改', exact: true }).click();
        await expect(source).toHaveValue(original);
        await expect(source).toHaveAttribute('aria-invalid', 'false');
        expect(state.draft.chapters[0].lines[1].tag).toBe('杨间@惊讶');
    }
    await source.fill(original.replace('[@杨间] 我不知道。', '[@杨间@老年][抽泣]我[吸气]不知道。\\[惊讶\\]'));
    await visual.click();
    await expect(tags).toHaveText(['[惊讶]', '[抽泣]', '[吸气]']);
    const selector = f.locator('#voiceTagMenu');
    await tags.nth(1).click();
    await selector.getByRole('searchbox').fill('sob');
    await expect(selector.getByRole('searchbox')).toHaveCSS('outline-width', '2px');
    await expect(selector.getByRole('button', { name: '抽泣' })).toHaveAttribute('aria-pressed', 'true');
    await selector.getByRole('searchbox').fill('叹气');
    await page.keyboard.press('Enter');
    await expect(tags.nth(1)).toHaveText('[叹气]');
    await tags.last().click();
    await selector.getByRole('button', { name: '移除标签' }).click();
    await expect(tags).toHaveText(['[惊讶]', '[叹气]']);
    const finalLine = f.locator('#script .line-copy').last();
    await finalLine.click();
    await finalLine.evaluate((node) => node.ownerDocument.getSelection()!.collapse(node, node.childNodes.length));
    await f.locator('#insertTag').click();
    await selector.getByRole('button', { name: '抽泣', exact: true }).click();
    const text = '[叹气]我不知道。\\[惊讶\\][抽泣]';
    await expect(finalLine).toHaveText(text);
    await page.keyboard.press('Backspace');
    await expect(tags).toHaveText(['[惊讶]', '[叹气]']);
    await page.keyboard.press('[');
    await selector.getByRole('searchbox').fill('sobs');
    await page.keyboard.press('Enter');
    await expect(tags.last()).toHaveText('[抽泣]');
    await expect.poll(() => state.draft.chapters[0].lines[2]).toMatchObject({ tag: '杨间@老年', text });
    const to = await finalLine.evaluate((node) => {
        const range = node.ownerDocument.createRange();
        range.setStart(node.childNodes[1], 1);
        range.collapse(true);
        const box = node.getBoundingClientRect(), rect = range.getBoundingClientRect();
        return { x: rect.left - box.left, y: 0.5 * box.height };
    });
    await tags.last().dragTo(finalLine, { targetPosition: to });
    await expect(finalLine).toHaveText('[叹气]我[抽泣]不知道。\\[惊讶\\]');
    await f.locator('#undo').click();
    await expect(finalLine).toHaveText(text);
    await expect.poll(() => state.draft.chapters[0].lines[2].text).toBe(text);
    await page.reload();
    await raw.click();
    await expect(source).toHaveValue(/^---\nschema: voicebook-script/);
    expect(await source.inputValue()).toContain('[@杨间@老年]' + text);
    await source.fill(original.split('---\n\n')[1].replace('[@杨间][惊讶]', '[杨间@惊讶]'));
    await visual.click();
    await expect(tags).toHaveText(['[惊讶]']);
});

const aiCall = {
    id: 58, engine: 'doubao3', model: 'doubao-seed-tts-3.0', voice: 'multi_female_tuanzi_v3_uranus_bigtts',
    role: '杨间', timestamp: '2026-12-14T05:00:00Z', chapter: 7, segment: 2, chunk: 1, attempt: 2,
    text: '[惊讶]他要走么？', instructions: '小声追问 <b>请勿渲染</b>', inline: true,
    status: 'succeeded', duration_ms: 287, audio_bytes: 3000,
};

test('AI call details keep preview roles separate from sent text, show failures and never persist', async ({ page }) => {
    const { f, state } = await auditionProject(page, 'zh-CN', 'script', true, true);
    await page.route('**/api/book/1/audio-studio/line/*/takes', route => route.fulfill({ json: {
        err: 'voicebook.unavailable', msg: '试听暂不可用', calls: [
            { ...aiCall, role: '旁白', status: 'failed', http_status: 429, error_code: 'rate_limited' },
            { ...aiCall, id: 57, role: '旁白', segment: 0, text: '试听', attempt: 1, instructions: '' },
        ],
    } }));
    await f.locator('[data-panel="project"]').click();
    await f.getByLabel('项目语音模型').selectOption('4');
    await f.locator('#script .line-copy').filter({ hasText: '他要走么？' }).click();
    await f.locator('#generateLine').click();
    await expect(f.locator('#toast')).toHaveText('试听暂不可用');
    await f.locator('#previewCalls').click();
    const dialog = f.locator('#callLog');
    await expect(dialog.locator('summary').last()).toContainText('试听章名 · 旁白');
    await expect(dialog.locator('summary').first()).toContainText('杨间');
    await dialog.locator('summary').first().click();
    await expect(dialog.locator('dl').first()).toContainText('HTTP 429 · rate_limited');
    await expect(dialog.locator('dd').filter({ hasText: aiCall.text })).toHaveText(aiCall.text);
    await expect(dialog.locator('dl').first()).toContainText(aiCall.instructions);
    await expect(dialog.locator('dl b')).toHaveCount(0);
    await page.keyboard.press('Escape');
    await expect(f.locator('#previewCalls')).toBeFocused();
    await f.locator('#saveDraft').click();
    await expect.poll(() => state.revision).toBeGreaterThan(2);
    expect(JSON.stringify(state.draft)).not.toContain('rate_limited');
    await page.reload();
    await f.locator('#tab-jobs').click();
    await f.locator('#deskPreviewCalls').click();
    await expect(dialog).toContainText('暂无调用记录');
});

test('AI call details distinguish a stopped request from a live one', async ({ page }) => {
    const { f, state } = await auditionProject(page);
    await page.route('**/api/book/1/audio-studio/job/123/calls**', route => route.fulfill({ json: {
        err: 'ok', calls: [{ ...aiCall, status: 'started', duration_ms: null, audio_bytes: null }], next_before: null,
    } }));
    state.jobs[0].status = 'cancelled';
    await page.reload();
    await f.locator('#tab-jobs').click();
    await f.locator('#jobCalls-123').click();
    await expect(f.locator('#callLog .call-result')).toHaveText('无结果');
});

test('AI call details poll only while open, keep expanded rows and paginate by chapter', async ({ page }) => {
    const { f, state } = await auditionProject(page);
    const seen: URLSearchParams[] = [];
    await page.route('**/api/book/1/audio-studio/job/123/calls**', route => {
        const params = new URL(route.request().url()).searchParams;
        seen.push(params);
        const next = params.get('before') === '58';
        const calls = next ? [{ ...aiCall, id: 57, status: 'cached' }] :
            seen.length === 1 ? [{ ...aiCall, status: 'started', duration_ms: null }, { ...aiCall, id: 57 }] :
                [aiCall, { ...aiCall, id: 57 }];
        return route.fulfill({ json: { err: 'ok', calls, next_before: next ? null : 58 } });
    });
    Object.assign(state.jobs[0], {
        status: 'generating', chapter_selection: '7', plan: { chapters: [{ number: 1, title: '第七章' }] },
    });
    await page.reload();
    await f.locator('#jobCalls-123').click();
    const dialog = f.locator('#callLog');
    const row = dialog.locator('.call-row').first();
    await expect(row).toContainText('第 7 章');
    await row.locator('summary').click();
    await expect(row.locator('dl')).toBeVisible();
    await expect(row).toContainText('287 ms');
    await expect(row.locator('dl')).toBeVisible();
    await expect(row).toContainText(aiCall.voice);
    await expect(row).toContainText(aiCall.model);
    await dialog.getByRole('combobox').selectOption('7');
    await expect.poll(() => seen.at(-1)?.get('chapter')).toBe('7');
    await dialog.getByRole('button', { name: '下一页' }).click();
    await expect(row).toContainText('本次未请求语音服务');
    await expect(row.locator('dd').filter({ hasText: aiCall.text })).toHaveText(aiCall.text);
    expect(seen.at(-1)?.get('chapter')).toBe('7');
    expect(seen.at(-1)?.get('before')).toBe('58');
    await dialog.getByRole('button', { name: '上一页' }).click();
    await expect(row).toContainText('287 ms');
    expect(seen.at(-1)?.has('before')).toBe(false);
    await dialog.getByRole('button', { name: '关闭' }).click();
    await expect(dialog).toBeHidden();
    const count = seen.length;
    await page.waitForTimeout(1700);
    expect(seen).toHaveLength(count);
});

test('sound library previews without edits and inserts a reusable clip at the playhead', async ({ page }) => {
    let uploads = 0;
    page.on('request', req => { if (req.url().endsWith('/assets')) uploads++; });
    const { f, state } = await auditionProject(page);
    await f.locator('[data-panel="sfx"]').click();
    const search = f.getByRole('searchbox', { name: '搜索音效' });
    await search.fill('敲门');
    await f.locator('#effectCategory').selectOption({ label: '自然环境' });
    await expect(f.getByText('没有匹配的音效')).toBeVisible();
    await f.locator('#effectCategory').selectOption({ label: '门窗家具' });
    await f.getByRole('button', { name: '试听敲门' }).click();
    await f.getByRole('button', { name: '停止 敲门' }).click();
    expect(uploads).toBe(0);
    await expect(f.locator('.track-row')).toHaveCount(1);
    await f.locator('.ruler-scale').click({ position: { x: 40, y: 5 } });
    const add = f.locator('#effect-knock');
    await add.click();
    await expect(f.locator('.track-row')).toHaveCount(2);
    await expect(search).toHaveValue('敲门');
    await f.locator('#saveDraft').click();
    const tracks = () => state.draft.chapters[0].tracks;
    await expect.poll(tracks).toMatchObject([{ label: '敲门', kind: '音效', file: 'knock.wav', start: expect.any(Number) }]);
    expect(tracks()[0]).not.toMatchObject({ start: 0 });
    await add.click();
    await expect.poll(tracks).toHaveLength(2);
    expect(uploads).toBe(1);
    await f.locator('#undo').click();
    await expect.poll(tracks).toHaveLength(1);
});

test('sound library retries a failed load and cancels insertion when the panel changes', async ({ page }) => {
    const { f } = await auditionProject(page);
    await f.locator('[data-panel="sfx"]').click();
    const add = f.locator('#effect-knock');
    await page.route('**/effects/knock.wav', route => route.abort(), { times: 1 });
    await add.click();
    await expect(f.locator('#toast')).toHaveText('音频无法读取');
    let resume!: () => void;
    const pending = new Promise<void>(resolve => { resume = resolve; });
    await page.route('**/effects/knock.wav', async route => {
        await pending;
        await route.continue();
    }, { times: 1 });
    await add.click();
    await expect(add).toBeDisabled();
    await f.locator('[data-panel="tools"]').click();
    const loaded = page.waitForResponse('**/effects/knock.wav');
    resume();
    await loaded;
    await f.locator('[data-panel="sfx"]').click();
    await add.click();
    await expect(f.locator('.track-row')).toHaveCount(2);
});

test('editor close keeps unsaved changes on failure and returns to the project list after retry', async ({ page }) => {
    const { f, state } = await auditionProject(page);
    await f.locator('#modeMarkdown').click();
    const source = f.locator('#sourceText');
    await source.fill((await source.inputValue()) + '\n[@旁白] 离开前保存。');
    const fail = async (route: Route) => route.fulfill({
        json: { err: 'save.failed', msg: '暂时无法保存' },
    });
    await page.route('**/api/book/1/audio-studio', fail);
    const close = f.locator('#closeStudio');
    await close.click();
    await expect(f.locator('#saveStatus')).toHaveText('未保存');
    await expect(source).toHaveValue(/离开前保存/);
    await page.unroute('**/api/book/1/audio-studio', fail);
    await close.press('Enter');
    await expect(page).toHaveURL('/audio-studio');
    expect(state.draft.chapters[0].lines.at(-1)?.text).toBe('离开前保存。');
});
