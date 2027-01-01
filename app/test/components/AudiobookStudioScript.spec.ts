import { readFileSync } from 'node:fs';
import { effects } from '../../public/studio/effects.js';
import { describe, expect, it } from 'vitest';
import { formatScriptRow, parseScriptRow, inlineTags, spokenText, voiceTags } from '../../public/studio/script-row.js';
import { applyMarkdown, chapterMarkdown, engineLabelKey, newLine, studioJobPath, type StudioDraft } from '../../utils/audiobook-studio';

it('labels generated editions and legacy jobs with the selected engine', () => {
    expect(engineLabelKey('openai')).toBe('audiobook.openaiTts');
    expect(engineLabelKey('doubao3')).toBe('audiobook.doubao3Tts');
    expect(engineLabelKey('doubao')).toBe('audiobook.doubaoTts');
    expect(engineLabelKey('qwen3tts')).toBe('audiobook.qwenTts');
    expect(engineLabelKey('edgetts')).toBe('audiobook.edgeTts');
    expect(engineLabelKey()).toBe('audiobook.edgeTts');
});

function draft(): StudioDraft {
    return {
        title: '书名',
        author: '',
        description: '',
        cover: '',
        opening: newLine('书名'),
        characters: [{ name: '旁白', speed: '自动', voice_overrides: {}, voice_description: '' }],
        assets: { 'bell.wav': 'hash' },
        chapters: [
            {
                id: 1,
                title: '一',
                source_key: 'a',
                volume: '',
                heading: newLine('一'),
                lines: [{ ...newLine('正文'), gap: 1.5, take: { asset: 'take', voice_key: 'voice' } }],
                tracks: [{ kind: '音效', label: '铃)', file: 'bell.wav', start: 62.125, gain: 0.7 }],
            },
        ],
    };
}
describe('studio Markdown', () => {
    it('uses the same inline controls and aliases as Voicebook', () => {
        const catalog = JSON.parse(readFileSync('../voicebook/src/book2audio/inline_tags.json', 'utf8'));
        expect(voiceTags.map(({ zh, en, kind, aliases, ru }) => {
            expect(ru.trim()).not.toBe('');
            return { zh, en, kind, ...(aliases.length ? { aliases } : {}) };
        })).toEqual(catalog);
    });
    it('keeps roles independent from age, delivery state, human sounds and literal brackets', () => {
        const names = new Set(['旁白', '杨间']);
        const lines = [
            ['[@杨间][抽泣] 你回来了。[叹气]真好。', '杨间', '[抽泣] 你回来了。[叹气]真好。'],
            ['[@杨间][惊讶][吸气]你回来了？', '杨间@惊讶', '[吸气]你回来了？'],
            ['[@杨间@老年][惊讶] 你回来了？', '杨间@老年', '[惊讶] 你回来了？'],
            ['[@杨间] [惊讶] 这是手动标签。', '杨间', '[惊讶] 这是手动标签。'],
            ['[@音][抽泣]', '音', '[抽泣]'],
            ['[@?] 谁？', '?', '谁？'],
            ['[@旁白] 详见[图 1]。', '旁白', '详见[图 1]。'],
        ];
        for (const [row, tag, text] of lines) {
            expect(parseScriptRow(row, names)).toMatchObject({ tag, text });
            expect(formatScriptRow(tag, text)).toBe(row);
        }
        expect(parseScriptRow('[@新角色] 谁？', names)?.name).toBe('新角色');
        for (const bad of ['[抽泣] 错误。', '[新角色] 谁？', '[@] 谁？', '[@杨间@] 走吧。', '[@杨间] 走。[@张伟] 停。']) {
            expect(parseScriptRow(bad, names)).toBeNull();
        }
        const mixed = '\\[哭声\\] [sobs] 我[嗤笑]没事。[脚注]';
        expect(Array.from(inlineTags(mixed), (t) => t.token)).toEqual(['[sobs]', '[嗤笑]']);
        expect(spokenText(mixed)).toBe('[哭声]  我没事。[脚注]');
        expect(parseScriptRow('[杨间] 屏幕上写着[抽泣]。', names)?.text).toBe('屏幕上写着\\[抽泣]。');
    });
    it('reads older role marks without losing a paragraph override', () => {
        const doc = draft();
        const line = doc.chapters[0].lines[0];
        Object.assign(line, { tag: '旁白@惊讶', prompt: '轻声说' });
        const old = chapterMarkdown(doc, 0).split('---\n\n')[1].replaceAll('[@旁白]', '[旁白]').replace('[旁白][惊讶]', '[旁白@惊讶]');
        applyMarkdown(doc, 0, old);
        applyMarkdown(doc, 0, '---\n格式: voicebook-script\n版本: 1\n---\n' + old);
        expect(doc.chapters[0].lines[0]).toEqual(line);
        expect(chapterMarkdown(doc, 0)).toContain('[@旁白][惊讶] 正文');
    });
    it('retains a locator through a changed tone but only reuses a take for the original performance', () => {
        const doc = draft();
        Object.assign(doc.chapters[0].lines[0], { locator: { start_char: 5 }, source_text: '正文' });
        applyMarkdown(doc, 0, chapterMarkdown(doc, 0).replace('正文', '正[叹气]文'));
        const line = doc.chapters[0].lines[0];
        expect(line.locator).toEqual({ start_char: 5 });
        expect(line.take).toBeUndefined();
        applyMarkdown(doc, 0, chapterMarkdown(doc, 0).replace('正[叹气]文', '修改'));
        expect(doc.chapters[0].lines[0].locator).toBeUndefined();
    });
    it('requires a valid chapter schema and version before mutating any text or audio', () => {
        const doc = draft();
        const original = structuredClone(doc);
        const header = '---\nschema: voicebook-script\nversion: 2\n---\n\n';
        const raw = chapterMarkdown(doc, 0);
        expect(raw.startsWith(header)).toBe(true);
        for (const invalid of [
            raw.replace('voicebook-script', 'another-script'),
            raw.replace('version: 2', 'version: 3'),
            raw.replace('version: 2', 'version: 2\n版本: 1'),
            raw.replace('version: 2\n---', 'version: 2'),
            header + raw,
            raw.replace('[@旁白]', '[旁白]'),
        ]) {
            expect(() => applyMarkdown(doc, 0, invalid)).toThrow();
            expect(doc).toEqual(original);
        }
        applyMarkdown(doc, 0, raw.slice(header.length));
        applyMarkdown(doc, 0, raw.replace('schema:', '格式:').replace('version:', '版本:'));
        expect(doc).toEqual(original);
    });
    it('round trips title casting, gap, stable take, escaped cue and gain', () => {
        const doc = draft();
        const original = structuredClone(doc);
        const source = chapterMarkdown(doc, 0);
        expect(source).toContain('[#空白 1.5s]');
        expect(source).toContain('[01:02.125]');
        applyMarkdown(doc, 0, source);
        expect(doc).toEqual(original);
    });
    it('protects locked text in source mode while allowing changes to its preceding pause', () => {
        const doc = draft();
        doc.chapters[0].lines[0].locked = true;
        const source = chapterMarkdown(doc, 0);
        expect(() => applyMarkdown(doc, 0, source.replace('正文', '已修改'))).toThrow('locked');
        applyMarkdown(doc, 0, source.replace('1.5s', '2s'));
        expect(doc.chapters[0].lines[0]).toMatchObject({ text: '正文', gap: 2, locked: true });
    });
    it('leaves the entire draft intact when a role or imported cue is unknown', () => {
        const doc = draft();
        const original = structuredClone(doc);
        const source = chapterMarkdown(doc, 0);
        for (const invalid of [
            source.replace('[@旁白] 正文', '[@陌生人] 正文'),
            source.replace('bell.wav', 'missing.wav'),
        ]) {
            expect(() => applyMarkdown(doc, 0, invalid)).toThrow();
            expect(doc).toEqual(original);
        }
    });
});

it('returns an execution to its own project when a book has multiple projects', () => {
    const key = 'a'.repeat(32);
    expect(studioJobPath({ book_id: 10 })).toBe('/audio-studio/10');
    expect(studioJobPath({ book_id: 10, config: { studio_project: key } })).toBe(`/audio-studio/10?project=${key}`);
});

it('supplies both translations and preserves all parameters for studio controls', () => {
    const read = (file: string) => readFileSync(new URL('../../public/studio/' + file, import.meta.url), 'utf8');
    const labels = new Set<string>();
    const parameters = (text: string) => (text.match(/\{\d+\}/g) || []).sort();
    for (const match of read('i18n.js').matchAll(/^    ("[^"]+"): (\[.*\]),$/gm)) {
        const source = JSON.parse(match[1]);
        const translations = JSON.parse(match[2]);
        expect(labels.has(source), source).toBe(false);
        labels.add(source);
        expect(translations).toHaveLength(2);
        for (const translation of translations) {
            expect(translation.trim(), source).not.toBe('');
            expect(parameters(translation), source).toEqual(parameters(source));
        }
    }
    for (const { label, category } of effects) {
        expect(labels.has(label), label).toBe(true);
        expect(labels.has(category), category).toBe(true);
    }
    for (const file of ['studio.js', 'api.js', 'document.js', 'tag-picker.js', 'call-log.js']) {
        for (const [, label] of read(file).matchAll(/\btr\('([^']+)'/g)) {
            expect(labels.has(label), label).toBe(true);
        }
    }
});

it('ships distinct short mono effects at the studio sample rate with accurate durations', () => {
    const sounds = new Set<string>();
    for (const { id, duration } of effects) {
        const wav = readFileSync(new URL('../../public/studio/effects/' + id + '.wav', import.meta.url));
        expect(wav.toString('ascii', 8, 12)).toBe('WAVE');
        expect(wav.readUInt16LE(22)).toBe(1);
        expect(wav.readUInt32LE(24)).toBe(24000);
        expect(wav.readUInt16LE(34)).toBe(16);
        const pcm = new Int16Array(wav.buffer, wav.byteOffset + 44, (wav.length - 44) / 2);
        expect(pcm.length / 24000).toBeCloseTo(duration, 2);
        expect(duration).toBeGreaterThanOrEqual(0.1);
        const sustained = ['bird', 'cat', 'dog', 'crow', 'fire'].includes(id);
        expect(duration).toBeLessThanOrEqual(sustained ? 5 : 2);
        if (sustained) {
            const audible = (sample: number) => Math.abs(sample) > 1000;
            expect(pcm.subarray(0, 24000).some(audible), id).toBe(true);
            expect(pcm.subarray(36000).some(audible), id).toBe(true);
            expect(duration).toBeGreaterThan(2);
        }
        expect(pcm.some(sample => Math.abs(sample) > 2000)).toBe(true);
        expect(pcm.every(sample => Math.abs(sample) < 32767)).toBe(true);
        sounds.add(wav.toString('base64'));
    }
    expect(sounds.size).toBe(effects.length);
    expect(sounds.size).toBeGreaterThanOrEqual(30);
});
