import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { applyMarkdown, chapterMarkdown, engineLabelKey, newLine, studioJobPath, type StudioDraft } from '../../utils/audiobook-studio';

it('labels generated editions and legacy jobs with the selected engine', () => {
    expect(engineLabelKey('openai')).toBe('audiobook.openaiTts');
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
            source.replace('[旁白] 正文', '[陌生人] 正文'),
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
    for (const file of ['studio.js', 'api.js', 'document.js']) {
        for (const [, label] of read(file).matchAll(/\btr\('([^']+)'/g)) {
            expect(labels.has(label), label).toBe(true);
        }
    }
});
