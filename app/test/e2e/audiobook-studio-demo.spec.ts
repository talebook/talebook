import { readdirSync } from 'node:fs';
import { expect, test, type Page } from '@playwright/test';

const directory = new URL('../../../design/app/', import.meta.url);
const browserDirectory = process.env.STUDIO_DEMO_BASE_URL || directory;
const file = readdirSync(directory).find(name => /^20261211-audiobook-studio-demo\.(wip|active)\.html$/.test(name));
if (!file) throw new Error('Missing audiobook studio demo');

test.beforeEach(async ({ page }) => {
    await page.goto(new URL(file + '#studio', browserDirectory).href);
    await expect(page.getByRole('heading', { name: /第二章.*灯塔来信/ })).toBeVisible();
});

async function dragSecondGap(page: Page, dy: number) {
    const gap = page.getByRole('separator', { name: '第2段前的间隔' });
    await gap.scrollIntoViewIfNeeded();
    const box = (await gap.boundingBox())!;
    const x = box.x + box.width / 2, y = box.y + box.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x, y + dy, { steps: 5 });
    await page.mouse.up();
}

const passage = [
    '[杨间] 他要走么？',
    '[旁白] 杨间浑身冒出冷汗，心中无比期待着这个老人能够离开这里，不要走进来。',
    '[旁白] 若是那个论坛里的故事是真的，那么这个老人一旦走进来的话......后果不敢想象。',
    '[旁白] 可是事与愿违，那个老人没有走，他只是走了几步最后站在了教室门前停了下来。',
].join('\n');

test('Markdown keeps tagged paragraphs above editable audio fences', async ({ page }) => {
    const sourceTab = page.getByRole('button', { name: '原始 Markdown' });
    const source = page.getByRole('textbox', { name: '本章原始 Markdown' });
    await sourceTab.click();
    const original = await source.inputValue();
    const [body, effects, music] = original.split('\n\n');
    expect(body.split('\n')).toHaveLength(6);
    expect(body.split('\n').every(line => /^\[[^\]]+\] .+/.test(line))).toBe(true);
    expect(effects).toBe('```音效\n[00:03] (港口钟声)[harbor-bell.wav]\n```');
    expect(music).toContain('```音乐');
    const edited = [passage, effects.replace('[00:03] (港口钟声)[harbor-bell.wav]', '[00:11] (爆炸音)[boom.mp3]'), music].join('\n\n');
    await source.fill(edited);
    await page.getByRole('button', { name: '应用修改' }).click();
    await expect(page.getByRole('status').filter({ hasText: '杨间' })).toBeVisible();
    await page.getByRole('button', { name: '加入角色表并应用' }).click();
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await expect(page.locator('#script textarea')).toHaveCount(4);
    await expect(page.getByRole('button', { name: '第1段说话人 杨间' })).toBeVisible();
    for (const n of [2, 3, 4]) {
        await expect(page.getByRole('button', { name: '第'+n+'段说话人 旁白' })).toBeVisible();
    }
    await sourceTab.click();
    await expect(source).toHaveValue(edited);
    const effect = page.getByRole('button', { name: '爆炸音', exact: true });
    await effect.click();
    await page.getByRole('spinbutton', { name: '时间轴起点（秒）' }).fill('4.5');
    await page.getByRole('button', { name: '应用', exact: true }).click();
    const moved = edited.replace('[00:11]', '[00:04.5]');
    await expect(source).toHaveValue(moved);
    await source.fill(moved.replace('boom.mp3', 'missing.mp3'));
    await page.getByRole('button', { name: '应用修改' }).click();
    await expect(page.locator('#sourceError')).toContainText('找不到音频文件「missing.mp3」');
    await expect(page.getByRole('button', { name: '导入引用的音频' })).toBeVisible();
    await page.getByRole('button', { name: '还原修改' }).click();
    await expect(source).toHaveValue(moved);
    const invalid = passage.replace('[旁白] 杨间', '杨间');
    await source.fill(invalid);
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await expect(page.getByText('第 2 行需要写成', { exact: false })).toBeVisible();
    await page.reload();
    await expect(source).toHaveValue(invalid);
    await page.getByRole('button', { name: '还原修改' }).click();
    await expect(source).toHaveValue(moved);
    await source.fill(passage);
    await page.getByRole('button', { name: '应用修改' }).click();
    await expect(effect).toHaveCount(0);
    await page.getByRole('button', { name: '撤销' }).click();
    await expect(source).toHaveValue(moved);
});

test('source edits retain paragraph identity, locked text, pauses and special script tags', async ({ page }) => {
    await dragSecondGap(page, 24);
    await page.getByRole('textbox', { name: '第2段对白' }).focus();
    await page.getByRole('button', { name: '锁定段落' }).click();
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    const source = page.getByRole('textbox', { name: '本章原始 Markdown' });
    const before = await source.inputValue();
    const extra = '[?] 谁在等船？\n[音] 咚。\n[林夏@低语] 灯亮了。\n';
    await source.fill(extra+before);
    await page.getByRole('button', { name: '应用修改' }).click();
    await expect(source).toHaveValue(extra+before);
    await source.fill(extra+before.replace('今晚的灯比往常更亮', '灯亮了'));
    await page.getByRole('button', { name: '应用修改' }).click();
    await expect(page.getByText(/第 7 行已锁定/)).toBeVisible();
    await page.getByRole('button', { name: '还原修改' }).click();
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await expect(page.getByRole('textbox', { name: '第5段对白' })).toHaveJSProperty('readOnly', true);
    await expect(page.getByRole('separator', { name: '第5段前的间隔' })).toHaveText('间隔 3秒');
    await expect(page.getByRole('button', { name: '第3段说话人 林夏@低语' })).toBeVisible();
});

test('chapter order is independent of its audio and pause spacing matches the timeline', async ({ page }) => {
    const field = page.getByRole('textbox', { name: '第2段对白' });
    const firstTop = (await field.boundingBox())!.y;
    const clips = page.locator('.main-lane .audio-region');
    const firstStart = await clips.nth(2).evaluate(b => parseFloat((b as HTMLElement).style.left));
    await dragSecondGap(page, 24);
    expect((await field.boundingBox())!.y - firstTop).toBeCloseTo(48, 0);
    expect(await clips.nth(2).evaluate(b => parseFloat((b as HTMLElement).style.left)) - firstStart).toBeCloseTo(180, 0);
    const handle = page.getByRole('button', { name: '移动章节 灯塔来信' });
    await handle.focus();
    await handle.press('ArrowUp');
    await expect(page.locator('.chapter-name').first()).toHaveText('灯塔来信');
    await expect(page.getByRole('heading', { name: /第一章.*灯塔来信/ })).toBeVisible();
    await expect(page.getByRole('button', { name: '港口钟声', exact: true })).toBeVisible();
    await page.getByRole('button', { name: '撤销' }).click();
    await expect(page.locator('.chapter-name').nth(1)).toHaveText('灯塔来信');
});

test('chapter navigation returns its width to the script and retains the current chapter', async ({ page }) => {
    const navigation = page.getByRole('complementary', { name: '章节导航' });
    const paper = page.locator('#main');
    const width = (await paper.boundingBox())!.width;
    const sidebar = (await navigation.boundingBox())!.width;
    await page.getByRole('button', { name: '收起章节列表' }).click();
    await expect(navigation).toBeHidden();
    expect((await paper.boundingBox())!.width - width).toBeCloseTo(sidebar, 0);
    await page.reload();
    await expect(navigation).toBeHidden();
    await page.getByRole('button', { name: '展开章节列表' }).click();
    await expect(navigation).toBeVisible();
    await expect(page.getByRole('button', { name: '灯塔来信', exact: true })).toBeFocused();
    await expect(page.getByRole('heading', { name: /第二章.*灯塔来信/ })).toBeVisible();
});

test('the timeline ends at its last track and shrinks after tracks are removed', async ({ page }) => {
    const drawer = page.locator('#trackDrawer');
    const unused = () => drawer.evaluate(e => e.clientHeight - e.querySelector('#lanes')!.getBoundingClientRect().bottom + e.getBoundingClientRect().top);
    expect(await unused()).toBeLessThanOrEqual(1);
    const original = (await drawer.boundingBox())!.height;
    await page.getByRole('button', { name: '归港', exact: true }).click();
    await expect(page.locator('#lanes .track-row')).toHaveCount(1);
    expect((await drawer.boundingBox())!.height).toBeLessThan(original - 40);
    expect(Math.abs(await unused())).toBeLessThanOrEqual(1);
    await page.getByRole('button', { name: '添加音轨', exact: true }).click();
    await page.getByRole('button', { name: /使用示例 · 港口钟声/ }).click();
    await expect(page.locator('#lanes .track-row')).toHaveCount(2);
    expect(Math.abs(await unused())).toBeLessThanOrEqual(1);
});

test('multiple cues keep their edits and an unknown audio file can be attached from Markdown', async ({ page }) => {
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    const source = page.getByRole('textbox', { name: '本章原始 Markdown' });
    const original = await source.inputValue();
    const added = original.replace('harbor-bell.wav]', 'harbor-bell.wav]\n[01:02.125] (两声\\)钟)[harbor-bell.wav]\n[00:11] (试音)[clip.wav]');
    await source.fill(added);
    await page.getByRole('button', { name: '应用修改' }).click();
    await expect(page.getByRole('button', { name: '导入引用的音频' })).toBeVisible();
    const wav = Buffer.alloc(44 + 1600);
    wav.write('RIFF'); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8);
    wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
    wav.writeUInt32LE(8000, 24); wav.writeUInt32LE(16000, 28); wav.writeUInt16LE(2, 32);
    wav.writeUInt16LE(16, 34); wav.write('data', 36); wav.writeUInt32LE(1600, 40);
    await page.locator('#referenceFile').setInputFiles({ name: 'clip.wav', mimeType: 'audio/wav', buffer: wav });
    await expect(page.getByRole('button', { name: '两声)钟', exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: '试音', exact: true })).toBeVisible();
    await expect(source).toHaveValue(added);
    await page.reload();
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    await expect(source).toHaveValue(added);
});

test('clicking a separator preserves the caret and duration without opening a dialog', async ({ page }) => {
    const field = page.getByLabel('第1段对白');
    const gap = page.getByRole('separator', { name: '第2段前的间隔' });
    await field.focus();
    await field.evaluate((area: HTMLTextAreaElement) => area.setSelectionRange(1, 3));
    await gap.click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(gap).toHaveAttribute('aria-valuenow', '0');
    await expect(field).toBeFocused();
    expect(await field.evaluate((area: HTMLTextAreaElement) => [area.selectionStart, area.selectionEnd])).toEqual([1, 3]);
    await expect(page.getByRole('button', { name: '撤销' })).toBeDisabled();

    await dragSecondGap(page, 20);
    await gap.locator('.gap-label').click();
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(gap).toHaveAttribute('aria-valuenow', '2.5');
    await page.getByRole('button', { name: '撤销' }).click();
    await expect(gap).toHaveAttribute('aria-valuenow', '0');
    await gap.press('ArrowDown');
    await expect(gap).toHaveAttribute('aria-valuenow', '0.1');
    await gap.press('ArrowUp');
    await expect(gap).toHaveAttribute('aria-valuenow', '0');
});

test('dragging the gap keeps its time label centered and the narration in sync', async ({ page }) => {
    const gap = page.getByRole('separator', { name: '第2段前的间隔' });
    const label = gap.locator('.gap-label');
    const next = page.getByRole('textbox', { name: '第2段对白' });
    const previous = page.getByRole('textbox', { name: '第1段对白' });
    const clip = page.locator('.main-lane .audio-region').nth(2);
    const start = () => clip.evaluate(node => parseFloat((node as HTMLElement).style.left));
    const initialStart = await start();
    const initialTop = (await next.boundingBox())!.y;
    const box = (await gap.boundingBox())!;
    const x = box.x + box.width / 2;
    const y = box.y + box.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await page.mouse.move(x, y + 20, { steps: 5 });
    await expect(label).toHaveText('间隔 2.5秒');
    const badge = (await label.boundingBox())!;
    const above = (await previous.boundingBox())!;
    const below = (await next.boundingBox())!;
    expect(badge.x).toBeCloseTo(below.x, 0);
    expect(below.y - initialTop).toBeCloseTo(40, 0);
    expect(badge.y + badge.height / 2).toBeCloseTo((above.y + above.height + below.y) / 2, 0);
    expect(await start() - initialStart).toBeCloseTo(150, 0);
    await page.mouse.up();
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    const source = page.getByRole('textbox', { name: '本章原始 Markdown' });
    const text = await source.inputValue();
    expect(text).toContain('\n[#空白 2.5s]\n[林夏] ');
    await source.fill(text.replace('[#空白 2.5s]', '[#空白 1.5s]'));
    await page.getByRole('button', { name: '应用修改' }).click();
    expect(await start() - initialStart).toBeCloseTo(90, 0);
    const region = (await clip.boundingBox())!;
    const clipX = region.x + 10, clipY = region.y + region.height / 2;
    await page.mouse.move(clipX, clipY);
    await page.mouse.down();
    await page.mouse.move(clipX + 30, clipY, { steps: 4 });
    await page.mouse.up();
    await expect(source).toHaveValue(text.replace('[#空白 2.5s]', '[#空白 2s]'));
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await expect(label).toHaveText('间隔 2秒');
    await dragSecondGap(page, -18);
    await expect(gap).toHaveText('拖动添加间隔');
    expect((await next.boundingBox())!.y).toBeCloseTo(initialTop, 0);
    expect(await start()).toBeCloseTo(initialStart, 0);
});

test('silence markers move or clear gaps without adding speech, and invalid markers keep the draft intact', async ({ page }) => {
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    const source = page.getByRole('textbox', { name: '本章原始 Markdown' });
    const apply = page.getByRole('button', { name: '应用修改' });
    const original = await source.inputValue();
    const withGap = '[#空白 1.5s]\n' + original;
    await source.fill(withGap);
    await apply.click();
    const clips = page.locator('.main-lane .audio-region');
    await expect(clips).toHaveCount(6);
    await expect(clips.first()).toHaveCSS('left', '90px');
    const [, secondLine] = original.split('\n');
    const moved = original.replace(secondLine, '[#空白 1.5s]\n' + secondLine);
    await source.fill(moved);
    await apply.click();
    await expect(clips.first()).toHaveCSS('left', '0px');
    for (const bad of ['[#空白 -1s]', '[#空白 1s] 不是台词']) {
        await source.fill(moved.replace('[#空白 1.5s]', bad));
        await apply.click();
        await expect(page.locator('#sourceError')).toContainText('第 2 行的间隔');
    }
    await source.fill(original.replace('\n\n', '\n[#空白 1.5s]\n\n'));
    await apply.click();
    await expect(page.locator('#sourceError')).toContainText('间隔后需要一段正文');
    await page.getByRole('button', { name: '还原修改' }).click();
    await expect(source).toHaveValue(moved);
    await source.fill(original);
    await apply.click();
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await expect(page.locator('.gap-handle.has-gap')).toHaveCount(0);
});

test('old pending Markdown retains the original paragraph gap and unsaved edits', async ({ page }) => {
    await dragSecondGap(page, 24);
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    const source = page.getByRole('textbox', { name: '本章原始 Markdown' });
    const edited = (await source.inputValue()).replace('今晚的灯比往常更亮', '今晚的灯变亮了');
    await page.evaluate(oldText => {
        sessionStorage.setItem('talebook-studio-markdown-preview', JSON.stringify({ chapter: 1, format: 2, text: oldText }));
    }, edited.replace('[#空白 3s]\n', ''));
    await page.reload();
    await expect(source).toHaveValue(edited);
    await page.getByRole('button', { name: '应用修改' }).click();
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await expect(page.getByRole('separator', { name: '第2段前的间隔' })).toHaveText('间隔 3秒');
});

test('chapter and book cast have separate shares and the narrator stays fixed', async ({ page }) => {
    await page.getByRole('button', { name: '归港', exact: true }).click();
    const rows = page.locator('.cast-row');
    await expect(rows).toHaveCount(2);
    await expect(page.getByRole('heading', { name: '编辑语音', exact: true })).toHaveCount(0);
    await expect(page.getByRole('button', { name: '选择角色音色' })).toHaveCount(0);
    await expect(page.getByLabel('说话人', { exact: true })).toHaveCount(0);
    await expect(rows.first().getByRole('button', { name: '分配角色 旁白' })).toBeVisible();
    await expect(rows.first().locator('.role-avatar')).toHaveText('旁白');
    await expect(rows.first().locator('.cast-tone')).toHaveText('由 沉静 · 男声 配音');
    const shares = await page.locator('.share-value').allTextContents();
    const bar = rows.first().getByRole('meter');
    const fill = await bar.locator('i').boundingBox();
    const bounds = await bar.boundingBox();
    expect(bounds!.height).toBeGreaterThan(30);
    expect(100 * fill!.width / bounds!.width).toBeCloseTo(parseFloat(shares[0]), 0);
    expect(shares.reduce((sum, value) => sum + parseFloat(value), 0)).toBeCloseTo(100, 0);
    await page.getByRole('button', { name: '全部角色' }).click();
    await expect(rows).toHaveCount(3);
    await page.getByRole('searchbox', { name: '搜索角色' }).fill('老周');
    await expect(rows.first().locator('.role-avatar')).toHaveText('老周');
    const initialInk = await rows.first().locator('.role-avatar').evaluate(face => getComputedStyle(face).color);
    const roleTint = await rows.first().evaluate(row => getComputedStyle(row).getPropertyValue('--role-color'));
    await rows.first().hover();
    await page.getByRole('button', { name: '老周的角色设置' }).click();
    await expect(page.getByRole('heading', { name: '编辑语音', exact: true })).toBeVisible();
    await page.getByLabel('名称', { exact: true }).fill('周叔');
    await page.getByLabel('描述', { exact: true }).fill('守灯塔的老人');
    await expect(page).toHaveURL(/#studio\/roles\/2$/);
    await page.getByRole('button', { name: '选择角色音色' }).click();
    await page.getByRole('button', { name: '清亮 · 女声', exact: true }).click();
    await expect(page.locator('.voice-choice .voice-face')).toHaveAttribute('data-voice', '1');
    await page.reload();
    await expect(page.getByLabel('名称', { exact: true })).toHaveValue('周叔');
    await expect(page.getByRole('button', { name: '选择角色音色' })).toContainText('清亮 · 女声');
    await page.goBack();
    await expect(page.getByRole('button', { name: '全部角色' })).toHaveAttribute('aria-pressed','true');
    await expect(page.getByRole('searchbox', { name: '搜索角色' })).toHaveValue('老周');
    await page.getByRole('searchbox', { name: '搜索角色' }).fill('周叔');
    await expect(rows).toHaveCount(1);
    await expect(rows.first().locator('.cast-tone')).toHaveText('由 清亮 · 女声 配音');
    await expect(rows.first().locator('.role-avatar')).toHaveText('周叔');
    await expect(rows.first().locator('.role-avatar')).toHaveCSS('color', initialInk);
    expect(await rows.first().evaluate(row => getComputedStyle(row).getPropertyValue('--role-color'))).toBe(roleTint);
    await page.getByRole('button', { name: '当前章节', exact: true }).click();
    await rows.first().hover();
    await page.getByRole('button', { name: '旁白的角色设置' }).click();
    await expect(page.getByLabel('名称', { exact: true })).toHaveJSProperty('readOnly', true);
});

test('project defaults and paragraph overrides apply at their own scope', async ({ page }) => {
    await page.getByRole('button', { name: '项目设置', exact: true }).click();
    await page.getByLabel('项目语音模型').selectOption({ label: 'Qwen3 TTS' });
    await page.getByLabel('音量数值').fill('80');
    await page.getByLabel('音量数值').press('Enter');
    await page.getByLabel('默认段落类型').selectOption({ label: '标题 1' });
    await page.getByLabel('新段落默认角色').selectOption({ label: '老周' });
    await expect(page.getByLabel('第1段对白')).toHaveCSS('font-size', '24px');
    await page.getByRole('textbox', { name: '第2段对白' }).focus();
    await expect(page.getByLabel('音量数值')).toHaveValue('80');
    await expect(page.getByText('项目默认 · Qwen3 TTS')).toBeVisible();
    await page.getByLabel('为此段落覆盖模型').check();
    await page.getByLabel('段落语音模型').selectOption({ label: 'Edge TTS' });
    await page.getByLabel('段落类型', { exact: true }).selectOption({ label: '正文' });
    await page.getByRole('button', { name: '项目设置', exact: true }).click();
    await page.getByLabel('默认段落类型').selectOption({ label: '标题 2' });
    await expect(page.getByLabel('第1段对白')).toHaveCSS('font-size', '20px');
    await expect(page.getByLabel('第2段对白')).toHaveCSS('font-size', '16px');
    await page.getByRole('textbox', { name: '第2段对白' }).focus();
    await expect(page.getByLabel('段落语音模型')).toHaveValue('0');
    await page.getByLabel('为此段落覆盖模型').uncheck();
    await expect(page.getByLabel('段落语音模型')).toHaveCount(0);
    const last = page.locator('#script textarea').last();
    await last.focus();
    await last.press('End');
    await last.press('Enter');
    await expect(page.getByRole('button', { name: '第6段说话人 老周' })).toBeVisible();
});

test('a role row assigns the caret paragraph, keeps the caret, and the settings button only auditions', async ({ page }) => {
    const field = page.getByRole('textbox', { name: '第2段对白' });
    await field.focus();
    await field.evaluate(e => (e as HTMLTextAreaElement).setSelectionRange(2, 4));
    const line = await field.inputValue();
    await page.getByRole('button', { name: '分配角色 老周' }).click();
    await expect(field).toBeFocused();
    expect(await field.evaluate(e => [(e as HTMLTextAreaElement).selectionStart, (e as HTMLTextAreaElement).selectionEnd])).toEqual([2, 4]);
    await expect(field).toHaveValue(line);
    await expect(page.getByRole('button', { name: '第2段说话人 老周' })).toBeVisible();
    await expect(page.locator('.role-form')).toHaveCount(0);
    await page.getByRole('button', { name: '撤销' }).click();
    await expect(page.getByRole('button', { name: '第2段说话人 林夏' })).toBeVisible();
    await page.getByRole('button', { name: '分配角色 老周' }).hover();
    await page.getByRole('button', { name: '老周的角色设置' }).click();
    await expect(page).toHaveURL(/#studio\/roles\/2$/);
    await expect(page.getByRole('button', { name: '第2段说话人 林夏' })).toBeVisible();
    await page.getByRole('button', { name: '试听当前角色' }).click();
    await expect(page.getByRole('button', { name: '停止角色试听' })).toHaveAttribute('aria-pressed', 'true');
    await page.getByRole('button', { name: '停止角色试听' }).click();
    await expect(page.getByRole('button', { name: '试听当前角色' })).toHaveAttribute('aria-pressed', 'false');
});

test('the role menu selects clips, sets the new-paragraph default, and removes roles with undo', async ({ page }) => {
    const openMenu = async (name: string) => {
        await page.getByRole('button', { name: '分配角色 '+name }).hover();
        await page.getByRole('button', { name: name+'的更多操作' }).click();
    };
    await openMenu('林夏');
    await page.getByRole('menuitem', { name: '选择所有片段' }).click();
    await expect(page.locator('#script .line.selected')).toHaveCount(2);
    await expect(page.locator('.main-lane .audio-region.active')).toHaveCount(2);
    await page.getByRole('button', { name: '分配角色 老周' }).click();
    await expect(page.getByRole('button', { name: '第5段说话人 老周' })).toBeVisible();
    await page.getByRole('button', { name: '撤销' }).click();
    await openMenu('老周');
    await page.getByRole('menuitem', { name: '设为默认' }).click();
    await openMenu('老周');
    await expect(page.getByRole('menuitem', { name: '设为默认' })).toBeDisabled();
    await page.getByRole('menuitem', { name: '移除角色' }).click();
    await page.getByRole('dialog').getByRole('button', { name: '移除角色' }).click();
    await page.getByRole('button', { name: '全部角色' }).click();
    await expect(page.getByRole('button', { name: '分配角色 老周' })).toHaveCount(0);
    await expect(page.getByRole('button', { name: '第3段说话人 旁白' })).toBeVisible();
    await openMenu('旁白');
    await expect(page.getByRole('menuitem', { name: '移除角色' })).toBeDisabled();
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: '撤销' }).click();
    await expect(page.getByRole('button', { name: '分配角色 老周' })).toBeVisible();
    await expect(page.getByRole('button', { name: '第3段说话人 老周' })).toBeVisible();
});

test('assignment respects a Markdown caret, preserves audio cues and protects locked paragraphs', async ({ page }) => {
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    const source = page.getByRole('textbox', { name: '本章原始 Markdown' });
    const original = await source.inputValue();
    const index = original.indexOf('[林夏] ') + '[林夏] '.length + 2;
    await source.evaluate((el, at) => (el as HTMLTextAreaElement).setSelectionRange(at, at), index);
    await page.getByRole('button', { name: '分配角色 老周' }).click();
    await expect(source).toHaveValue(original.replace('[林夏] ', '[老周] '));
    await expect(source).toBeFocused();
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await page.getByRole('textbox', { name: '第2段对白' }).focus();
    await page.getByRole('button', { name: '锁定段落' }).click();
    await page.getByRole('button', { name: '分配角色 林夏' }).click();
    await expect(page.getByRole('button', { name: '第2段说话人 老周' })).toBeVisible();
    await page.getByRole('button', { name: '分配角色 老周' }).hover();
    await page.getByRole('button', { name: '老周的更多操作' }).click();
    await page.getByRole('menuitem', { name: '移除角色' }).click();
    await expect(page.getByRole('dialog')).toContainText('请先解锁再移除');
});

test('tools use the selected paragraph and keep the role list free of editors', async ({ page }) => {
    await page.getByRole('button', { name: '工具', exact: true }).click();
    await expect(page.locator('.tool-row')).toHaveCount(4);
    await page.getByRole('button', { name: /优化文本/ }).click();
    await page.getByRole('textbox', { name: '优化后的文本' }).fill('灯亮了。');
    await page.getByRole('button', { name: '应用到段落' }).click();
    await expect(page.getByRole('textbox', { name: '第2段对白' })).toHaveValue('灯亮了。');
    await page.getByRole('button', { name: /使用变声器/ }).click();
    await page.getByLabel('目标音色').selectOption({ label: '低沉 · 男声' });
    await page.getByRole('button', { name: '应用音色' }).click();
    await page.getByRole('button', { name: '编辑当前段落' }).click();
    await expect(page.getByLabel('覆盖音色设置')).toBeChecked();
    await expect(page.getByLabel('段落音色')).toHaveValue('2');
    await page.getByRole('button', { name: '角色', exact: true }).click();
    await expect(page.locator('.cast-row')).toHaveCount(3);
    await expect(page.locator('.tool-row,.paragraph-fields,.role-form')).toHaveCount(0);
});

test('casting, the role list and the manuscript use two-character avatars in matching colors', async ({ page }) => {
    const cast = page.locator('.cast-row .role-avatar');
    await expect(cast).toHaveText(['旁白', '林夏', '老周']);
    const inks = await cast.evaluateAll(faces => faces.map(face => getComputedStyle(face).color));
    expect(new Set(inks).size).toBe(3);
    await expect(page.locator('#openingMarker .role-avatar, .line[data-heading] .marker .role-avatar')).toHaveText(['旁白', '旁白']);
    const marker = page.getByRole('button', { name: '第2段说话人 林夏' }).locator('.role-avatar');
    await expect(marker).toHaveText('林夏');
    await expect(marker).toHaveCSS('color', inks[1]);
    await expect(marker).toHaveCSS('white-space', 'nowrap');
    await expect(marker).toHaveCSS('height', '23px');
    await marker.click();
    await expect(page).toHaveURL(/#studio\/roles\/1$/);
    await expect(page.getByRole('form', { name: '角色配置' })).toBeVisible();
    await page.goto(new URL(file!, browserDirectory).href);
    await page.getByRole('button', { name: '创建有声书', exact: true }).click();
    await page.getByRole('radio', { name: /高级制作/ }).check();
    await page.getByRole('button', { name: '开始识别角色' }).click();
    const candidates = page.locator('.cast-list .role-avatar');
    await expect(candidates).toHaveText(['旁白', '林夏', '老周']);
    expect(await candidates.evaluateAll(faces => faces.map(face => getComputedStyle(face).color))).toEqual(inks);
});

test('active speaker, wrapped text highlight and Markdown caret stay in sync', async ({ page }) => {
    const selected = page.locator('.cast-assign[aria-pressed=true]');
    await expect(selected).toHaveAccessibleName('分配角色 林夏');
    const first = page.getByLabel('第1段对白');
    await first.fill('雾已经升起来了，'.repeat(14) + '他在哪里？');
    await expect(selected).toHaveAccessibleName('分配角色 旁白');
    await page.getByRole('button', { name: '分配角色 老周' }).click();
    await expect(selected).toHaveAccessibleName('分配角色 老周');
    const active = page.locator('#script .selected');
    await expect(active.locator('.marker')).toHaveText('老周');
    await expect(active.locator('.line-ink span')).toHaveText(await first.inputValue());
    const rects = await active.locator('.line-ink span').evaluate(span => Array.from(span.getClientRects(), r => r.width));
    expect(rects.length).toBeGreaterThan(1);
    expect(rects.at(-1)).toBeLessThan(rects[0]);
    const face = active.locator('.role-avatar');
    expect(await face.evaluate(node => {
        const range = document.createRange();
        range.selectNodeContents(node);
        return range.getClientRects().length;
    })).toBe(1);
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    const source = page.getByLabel('本章原始 Markdown');
    await source.evaluate((area: HTMLTextAreaElement) => {
        const p = area.value.indexOf('[林夏]') + 4;
        area.setSelectionRange(p, p);
    });
    await expect(selected).toHaveAccessibleName('分配角色 林夏');
});

test('generation creates stable versions and publishing switches the reader without editing the draft', async ({ page }) => {
    const tab = (name: string) => page.getByRole('tab', { name, exact: true });
    const jobs = page.getByRole('tabpanel', { name: '执行记录' });
    const releases = page.getByRole('tabpanel', { name: '发布管理' });
    await tab('执行记录').click();
    await jobs.getByRole('button', { name: '选择生成范围' }).click();
    await page.getByRole('button', { name: '生成项目', exact: true }).click();
    await tab('发布管理').click();
    await expect(releases.getByRole('button', { name: /v1 · 未发布/ })).toBeVisible();
    await releases.getByRole('button', { name: '设为已发布' }).click();
    await page.getByRole('button', { name: '确认发布' }).click();
    await tab('执行记录').click();
    await expect(jobs).toContainText('章节 4 / 4');
    await tab('剧本编辑').click();
    const first = page.getByLabel('第1段对白');
    const original = await first.inputValue();
    await first.fill('这是新版本的灯塔来信。');
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await page.getByRole('button', { name: '生成版本', exact: true }).click();
    await page.getByRole('button', { name: '生成当前章节' }).click();
    await jobs.getByRole('button', { name: '查看版本 v2' }).click();
    await expect(releases.getByRole('button', { name: /v1 · 已发布/ })).toBeVisible();
    await expect(releases.getByRole('button', { name: /v2 · 未发布/ })).toBeVisible();
    await releases.getByRole('button', { name: '对比已发布版本' }).click();
    await expect(page.getByRole('button', { name: '试听 v1' })).toBeVisible();
    await page.locator('#closeDialog').click();
    await releases.getByRole('button', { name: '设为已发布' }).click();
    await page.getByRole('button', { name: '确认发布' }).click();
    await releases.getByRole('button', { name: /v1 · 未发布/ }).click();
    await releases.getByText(/2\s+灯塔来信/).click();
    await expect(releases.getByText('[旁白] '+original, { exact: true })).toBeVisible();
    await releases.getByRole('button', { name: '设为已发布' }).click();
    await page.getByRole('button', { name: '确认发布' }).click();
    await page.reload();
    await tab('发布管理').click();
    await expect(releases.locator('.edition-item')).toHaveCount(2);
    await expect(releases.getByRole('button', { name: /v1 · 已发布/ })).toBeVisible();
    await tab('剧本编辑').click();
    await expect(first).toHaveValue('这是新版本的灯塔来信。');
});

test('quick creation from the book details opens its chapter job and published audiobook', async ({ page }) => {
    await page.goto(new URL(file!, browserDirectory).href);
    await page.getByRole('button', { name: '创建有声书', exact: true }).click();
    await page.getByRole('radio', { name: /快速制作/ }).check();
    await page.getByRole('button', { name: '开始生成整本' }).click();
    const jobs = page.getByRole('tabpanel', { name: '执行记录' });
    await expect(jobs).toContainText('快速制作');
    await jobs.getByRole('button', { name: '查看版本 v1' }).click();
    await expect(page.getByRole('tabpanel', { name: '发布管理' })).toContainText('v1 · 版本详情');
    await page.getByRole('button', { name: '设为已发布' }).click();
    await page.getByRole('button', { name: '确认发布' }).click();
    await page.getByRole('button', { name: '工作室菜单' }).click();
    await page.getByRole('menuitem', { name: '返回书籍详情' }).click();
    await page.getByRole('button', { name: '收听有声书' }).click();
    await expect(page.locator('.listen-rows .item')).toHaveCount(4);
});

test('chapter and opening titles use the assigned speaker in source, generation and published audio', async ({ page }) => {
    await page.getByLabel('章名朗读文本').click();
    await page.getByRole('button', { name: '分配角色 林夏' }).click();
    await expect(page.getByRole('button', { name: '章名说话人 林夏' })).toBeVisible();
    await page.locator('#generateLine').click();
    await expect(page.locator('.line[data-heading=chapter]')).toHaveClass(/generated/);
    await expect(page.locator('.main-lane .audio-region').first()).toContainText('灯塔来信');
    await page.getByRole('button', { name: '原始 Markdown' }).click();
    await expect(page.getByLabel('本章原始 Markdown')).toHaveValue(/^\[林夏\] 第二章\s+灯塔来信\n/);
    await page.getByRole('button', { name: '可视化', exact: true }).click();
    await page.getByRole('button', { name: '选择开篇书名的配音角色' }).click();
    await expect(page.getByLabel('书名朗读文本')).toBeFocused();
    await page.getByRole('button', { name: '分配角色 老周' }).click();
    await page.getByRole('button', { name: '撤销', exact: true }).click();
    await expect(page.getByRole('button', { name: '书名说话人 旁白' })).toBeVisible();
    await page.getByRole('button', { name: '重做', exact: true }).click();
    await page.reload();
    await expect(page.getByRole('button', { name: '书名说话人 老周' })).toBeVisible();
    await page.getByRole('button', { name: '生成版本', exact: true }).click();
    await page.getByRole('button', { name: '生成项目', exact: true }).click();
    await page.getByRole('button', { name: '查看版本 v1' }).click();
    const release = page.locator('#releasesDesk');
    await release.locator('details summary').first().click();
    await expect(release.getByText('[老周] 雾港来信', { exact: true })).toBeVisible();
    await release.locator('details summary').nth(1).click();
    await expect(release.getByText(/\[林夏\] 第二章\s+灯塔来信/)).toBeVisible();
    await expect(release.getByText('[老周] 雾港来信', { exact: true })).toHaveCount(1);
});

test('reordering chapters moves the voiced book title once and keeps the chapter speaker', async ({ page }) => {
    await page.getByRole('button', { name: '章名说话人 旁白' }).click();
    await page.getByRole('button', { name: '分配角色 林夏' }).click();
    const move = page.getByRole('button', { name: '移动章节 灯塔来信' });
    await move.focus();
    await move.press('ArrowUp');
    await expect(page.getByLabel('书名朗读文本')).toBeVisible();
    await expect(page.getByLabel('章名朗读文本')).toHaveValue(/第一章\s+灯塔来信/);
    await expect(page.getByRole('button', { name: '章名说话人 林夏' })).toBeVisible();
    await page.getByRole('button', { name: '雾起', exact: true }).click();
    await expect(page.getByLabel('书名朗读文本')).toHaveCount(0);
    await expect(page.getByLabel('章名朗读文本')).toHaveValue(/第二章\s+雾起/);
    await page.getByRole('button', { name: '选择开篇书名的配音角色' }).click();
    await expect(page.getByLabel('书名朗读文本')).toBeFocused();
});

test('cover metadata, explicit draft saves and publication filters are scoped to each workshop project', async ({ page }) => {
    const openHome = async () => {
        await page.getByRole('button', { name: '工作室菜单' }).click();
        await page.getByRole('menuitem', { name: '返回有声书工作室' }).click();
        await expect(page.getByRole('heading', { name: '有声书工作室' })).toBeVisible();
    };
    await page.getByRole('button', { name: '封面', exact: true }).click();
    await page.getByLabel('有声书名称').fill('雾港来信 · 广播版');
    await page.getByLabel('简介', { exact: true }).fill('海雾里的第一封信。');
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await expect(page.locator('#saveStatus')).toHaveText('草稿已保存');
    await openHome();
    await expect(page.locator('#entryBody').getByText('项目', { exact: true })).toHaveCount(0);
    await expect(page.getByLabel('发布状态')).toHaveValue('all');
    await expect(page.locator('.shelf-item')).toContainText('雾港来信 · 广播版');
    await page.getByRole('button', { name: '创建新项目' }).click();
    await page.getByLabel('项目名称').fill('雾港来信 · 试读');
    await page.getByRole('button', { name: '创建项目', exact: true }).click();
    await expect(page.locator('#chapterJump strong')).toHaveText('雾港来信 · 试读');
    await page.getByRole('button', { name: '生成版本', exact: true }).click();
    await page.getByRole('button', { name: '生成项目', exact: true }).click();
    await page.getByRole('button', { name: '查看版本 v1' }).click();
    await page.getByRole('button', { name: '设为已发布' }).click();
    await page.getByRole('button', { name: '确认发布' }).click();
    await openHome();
    await expect(page.locator('.shelf-item')).toHaveCount(2);
    await page.getByLabel('发布状态').selectOption('published');
    await expect(page.locator('.shelf-item')).toHaveCount(1);
    await expect(page.locator('.shelf-item')).toContainText('雾港来信 · 试读');
    await page.getByLabel('发布状态').selectOption('draft');
    await page.getByRole('button', { name: '列表视图' }).click();
    await page.getByLabel('搜索项目').fill('无匹配');
    await expect(page.locator('.shelf-item')).toHaveCount(0);
    await page.getByLabel('搜索项目').fill('广播版');
    await page.locator('.shelf-item').click();
    await page.getByRole('button', { name: '封面', exact: true }).click();
    await expect(page.getByLabel('简介', { exact: true })).toHaveValue('海雾里的第一封信。');
    await page.getByRole('tab', { name: '发布管理' }).click();
    await expect(page.locator('.edition-item')).toHaveCount(0);
});

test('a saved cover and description are frozen with the generated version', async ({ page }) => {
    await page.getByRole('button', { name: '封面', exact: true }).click();
    const cover = await page.evaluate(() => {
        const canvas = document.createElement('canvas');
        canvas.width = 4;
        canvas.height = 6;
        const context = canvas.getContext('2d')!;
        context.fillStyle = '#152f3d';
        context.fillRect(0, 0, 4, 6);
        return canvas.toDataURL('image/png').split(',')[1];
    });
    await page.getByLabel('选择封面文件').setInputFiles({ name: '雾港封面.png', mimeType: 'image/png', buffer: Buffer.from(cover, 'base64') });
    await expect(page.getByRole('button', { name: '恢复原封面' })).toBeVisible();
    await page.getByLabel('简介', { exact: true }).fill('第一版的简介');
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await page.getByRole('button', { name: '生成版本', exact: true }).click();
    await page.getByRole('button', { name: '生成项目', exact: true }).click();
    await page.getByRole('button', { name: '查看版本 v1' }).click();
    await page.getByRole('tab', { name: '剧本编辑' }).click();
    await page.getByRole('button', { name: '恢复原封面' }).click();
    await page.getByLabel('简介', { exact: true }).fill('尚未生成的第二版');
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await page.reload();
    await page.getByRole('tab', { name: '发布管理' }).click();
    const meta = page.locator('.version-meta');
    await expect(meta).toContainText('第一版的简介');
    await expect(meta.getByRole('img')).toHaveCSS('background-image', /data:image\/jpeg/);
    await expect(page.locator('#releasesDesk .edition-item')).toHaveCount(1);
});

test('a legacy published edition and pending candidate survive migration as distinct versions', async ({ page }) => {
    await page.getByRole('button', { name: '保存', exact: true }).click();
    await expect(page.locator('#saveStatus')).toHaveText('草稿已保存');
    await page.evaluate(async () => {
        const open = indexedDB.open('talebook-audiobook-studio-20261211-preview');
        const db = await new Promise<IDBDatabase>((resolve, reject) => {
            open.onsuccess = () => resolve(open.result);
            open.onerror = reject;
        });
        await new Promise<void>((resolve, reject) => {
            const tx = db.transaction('project', 'readwrite');
            const projects = tx.objectStore('project');
            const request = projects.get('book');
            request.onsuccess = () => {
                const old = request.result;
                old.version = 1;
                old.releaseHistory = [];
                old.firstPhase = 'done';
                old.candidate = { whole: true, chapter: 1, label: '整本', lines: old.draft, mix: old.mix, voices: old.voices };
                projects.put(old, 'legacy');
            };
            tx.oncomplete = () => resolve();
            tx.onabort = reject;
        });
        db.close();
    });
    await page.goto(new URL(file + '?project=legacy#studio', browserDirectory).href);
    await page.getByRole('tab', { name: '发布管理' }).click();
    await expect(page.locator('.edition-item')).toHaveCount(2);
    await expect(page.getByRole('button', { name: /v1 · 已发布/ })).toBeVisible();
    await expect(page.getByRole('button', { name: /v2 · 未发布/ })).toBeVisible();
    await page.reload();
    await page.getByRole('tab', { name: '发布管理' }).click();
    await expect(page.locator('.edition-item')).toHaveCount(2);
});

test('the handoff link opens the design and returns to the creation entry', async ({ page }) => {
    await page.goto('about:blank');
    await page.goto(new URL(file! + '#design', browserDirectory).href);
    const design = page.getByRole('dialog');
    await expect(design.getByRole('heading', { name: '开发交接' })).toBeVisible();
    await expect(design.getByRole('heading', { name: '现有实现与联调' })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page).toHaveURL(/#book$/);
    await expect(page.getByRole('button', { name: '创建有声书', exact: true })).toBeVisible();
});
