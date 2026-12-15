import { chapterHeader, formatScriptRow, parseScriptRow, readScriptHeader, spokenText } from '../public/studio/script-row.js';

export interface StudioTake {
    applied_voice_key?: string;
    selection?: string;
    asset: string;
    voice_key: string;
    tag: string;
    text: string;
    url: string;
    created_at: string;
}
export interface StudioLine {
    prompt?: string;
    locked?: boolean;
    id: string;
    locator?: Record<string, unknown>;
    source_text?: string;
    take?: Pick<StudioTake, 'asset' | 'voice_key'>;
    tag: string;
    text: string;
    gap: number;
}
export interface StudioTrack {
    kind: '音效' | '音乐';
    label: string;
    file: string;
    start: number;
    gain: number;
    duration?: number;
}
export interface StudioChapter {
    id: number;
    title: string;
    source_key: string;
    volume: string;
    heading: StudioLine;
    lines: StudioLine[];
    tracks: StudioTrack[];
}
export interface StudioRole {
    prompt?: string;
    name: string;
    speed: string;
    voice_overrides: Record<string, string>;
    voice_description: string;
}
export interface StudioDraft {
    prompt?: string;
    default_role?: string;
    title: string;
    author: string;
    description: string;
    cover: string;
    opening: StudioLine;
    characters: StudioRole[];
    chapters: StudioChapter[];
    assets: Record<string, string>;
}

export function engineLabelKey(engine?: string) {
    switch (engine) {
    case 'openai': return 'audiobook.openaiTts';
    case 'doubao3': return 'audiobook.doubao3Tts';
    case 'doubao': return 'audiobook.doubaoTts';
    case 'qwen3tts': return 'audiobook.qwenTts';
    default: return 'audiobook.edgeTts';
    }
}

export function newLine(text = '', tag = '旁白'): StudioLine {
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join(
        '',
    );
    return { id, text, tag, gap: 0 };
}

export function chapterRows(draft: StudioDraft, index: number) {
    const c = draft.chapters[index];
    return [...(index === 0 ? [draft.opening] : []), c.heading, ...c.lines];
}

function stamp(seconds: number) {
    const ms = Math.round(seconds * 1000);
    return (
        String(Math.floor(ms / 60000)).padStart(2, '0') +
        ':' +
        String(Math.floor(ms / 1000) % 60).padStart(2, '0') +
        (ms % 1000
            ? '.' +
              String(ms % 1000)
                  .padStart(3, '0')
                  .replace(/0+$/, '')
            : '')
    );
}
const fence = '```';
const escapeField = (value: string) => value.replace(/[\\)\]]/gu, '\\$&');
export function chapterMarkdown(draft: StudioDraft, index: number) {
    const lines = chapterRows(draft, index).map(
        (row) => (row.gap ? '[#空白 ' + row.gap + 's]\n' : '') + formatScriptRow(row.tag, row.text),
    );
    for (const track of draft.chapters[index].tracks) {
        lines.push(
            '',
            fence + track.kind,
            '[' + stamp(track.start) + '] (' + escapeField(track.label) + ')[' + escapeField(track.file) + ']',
            fence,
        );
    }
    return chapterHeader + lines.join('\n');
}

export function applyMarkdown(draft: StudioDraft, index: number, source: string) {
    const chapter = draft.chapters[index];
    const rows: StudioLine[] = [];
    const old = chapterRows(draft, index);
    const tracks: StudioTrack[] = [];
    const remaining = [...chapter.tracks];
    const names = new Set([...draft.characters.map((role) => role.name), '?', '音']);
    let kind: StudioTrack['kind'] | null = null;
    let ended = false;
    let gap: number | null = null;
    const { version, lines } = readScriptHeader(source);
    for (const [i, raw] of lines.entries()) {
        const value = raw.trim();
        if (!value) continue;
        if (!kind && (value === fence + '音效' || value === fence + '音乐')) {
            kind = value.slice(3) as StudioTrack['kind'];
            ended = true;
            continue;
        }
        if (kind && value === fence) {
            kind = null;
            continue;
        }
        if (kind) {
            const cue = /^\[(\d+):([0-5]\d(?:\.\d{1,3})?)\]\s+\(((?:\\.|[^)\\])+)\)\[((?:\\.|[^\]\\])+)\]$/u.exec(
                value,
            );
            if (!cue) throw new Error(String(i + 1));
            const [, minutes, seconds, label, filename] = cue;
            const file = filename.replace(/\\(.)/gu, '$1');
            const start = Number(minutes) * 60 + Number(seconds);
            if (!Object.hasOwn(draft.assets, file) || start > 14400) throw new Error(String(i + 1));
            const match = remaining.findIndex(
                (track) =>
                    track.kind === kind && track.file === file && track.label === label.replace(/\\(.)/gu, '$1'),
            );
            const previous = match >= 0 ? remaining.splice(match, 1)[0] : null;
            tracks.push({
                ...previous,
                kind,
                file,
                start,
                label: label.replace(/\\(.)/gu, '$1'),
                gain: previous?.gain ?? 1,
            });
            continue;
        }
        if (ended) throw new Error(String(i + 1));
        const pause = /^\[#空白 (\d+(?:\.\d+)?)s\]$/.exec(value);
        if (pause && gap === null && Number(pause[1]) <= 60) {
            gap = Number(pause[1]);
            continue;
        }
        const row = parseScriptRow(value, names, version);
        if (!row || !names.has(row.name)) throw new Error(String(i + 1));
        rows.push({ ...newLine(row.text, row.tag), gap: gap ?? 0 });
        gap = null;
    }
    if (kind || gap !== null || rows.length < (index === 0 ? 2 : 1))
        throw new Error(String(source.split('\n').length));
    // Preserve takes through source edits, including a paragraph moving earlier or later.
    const used = new Set<string>();
    const buckets = new Map<string, StudioLine[]>();
    const key = (r: StudioLine) => JSON.stringify([r.tag, r.text]);
    for (const row of old) {
        const group = buckets.get(key(row)) || [];
        group.push(row);
        buckets.set(key(row), group);
    }
    const matches = rows.map((row) => buckets.get(key(row))?.shift());
    matches.forEach((match) => {
        if (match) used.add(match.id);
    });
    if (old.some((row) => row.locked && !used.has(row.id))) throw new Error('locked');
    rows.forEach((row, i) => {
        const prior = matches[i] || (old[i] && !used.has(old[i].id) ? old[i] : null);
        if (prior) {
            row.id = prior.id;
            if (prior.prompt !== undefined) row.prompt = prior.prompt;
            if (prior.locked) row.locked = true;
            used.add(prior.id);
            if (matches[i] && prior.take) row.take = prior.take;
            if (prior.locator && prior.source_text && spokenText(prior.source_text) === spokenText(row.text)) {
                row.locator = prior.locator;
                row.source_text = prior.source_text;
            }
        }
    });
    if (index === 0) draft.opening = rows.shift()!;
    chapter.heading = rows.shift()!;
    chapter.lines = rows;
    chapter.tracks = tracks;
}

// Decode locally so the server accepts a bounded PCM file regardless of the user's audio container.
export async function pcmUpload(file: File) {
    if (file.size > 32 * 1024 * 1024) throw new Error('size');
    const context = new AudioContext({ sampleRate: 24000 });
    try {
        const audio = await context.decodeAudioData(await file.arrayBuffer());
        const channels = Math.min(2, audio.numberOfChannels);
        const bytes = audio.length * 2 * channels;
        if (audio.duration > 600 || bytes + 44 > 32 * 1024 * 1024) throw new Error('size');
        const out = new DataView(new ArrayBuffer(44 + bytes));
        const tag = (offset: number, s: string) =>
            [...s].forEach((v, i) => out.setUint8(offset + i, v.charCodeAt(0)));
        tag(0, 'RIFF');
        out.setUint32(4, 36 + bytes, true);
        tag(8, 'WAVE');
        tag(12, 'fmt ');
        out.setUint32(16, 16, true);
        out.setUint16(20, 1, true);
        out.setUint16(22, channels, true);
        out.setUint32(24, audio.sampleRate, true);
        out.setUint32(28, audio.sampleRate * channels * 2, true);
        out.setUint16(32, channels * 2, true);
        out.setUint16(34, 16, true);
        tag(36, 'data');
        out.setUint32(40, bytes, true);
        for (let c = 0; c < channels; c++) {
            const samples = audio.getChannelData(c);
            for (let i = 0; i < samples.length; i++)
                out.setInt16(44 + (i * channels + c) * 2, Math.max(-1, Math.min(1, samples[i])) * 32767, true);
        }
        return { body: new Blob([out.buffer], { type: 'audio/wav' }), duration: audio.duration };
    } finally {
        await context.close();
    }
}

export function studioProjectPath(bookId: number, key?: string | null) {
    return `/audio-studio/${bookId}` + (key ? `?project=${encodeURIComponent(key)}` : '');
}

export function studioJobPath(job: { book_id: number; config?: { studio_project?: string } }) {
    return studioProjectPath(job.book_id, job.config?.studio_project);
}

export function publishedBook(book: any, edition: any) {
    const m = edition?.metadata;
    if (!m) return book;
    return {
        ...book,
        title: m.title || book.title,
        img: m.cover || book.img,
        authors: m.author ? [m.author] : book.authors,
    };
}

// A book can have several live productions, including projects with identical titles.
export function editionLabel(edition: any, fallback: string) {
    const title = edition.config?.studio_title || edition.metadata?.title || fallback;
    return title + ' · #' + edition.id;
}
