// The editor uses stable array positions for roles and chapters so that undo, drag
// operations, and role deep links refer to the same objects after reordering.
export function toEditor(doc) {
    const settings = doc.editor || {};
    const names = settings.roleNames || doc.characters.map((r) => r.name);
    const characters = names.map((name) => doc.characters.find((r) => r.name === name) || { name });
    const profiles = names.map((name, i) => ({
        description: characters[i].voice_description || '',
        volume: 1,
        stability: 50,
        ...settings.profiles?.[i],
    }));
    const titles = [],
        lines = [],
        mixes = [],
        sources = [],
        order = [];
    const readLine = (row, heading) => {
        const [name, ...state] = row.tag.split('@');
        return {
            ...row.editor,
            id: row.id,
            text: row.text,
            gap: row.gap || 0,
            role: Math.max(0, names.indexOf(name)),
            ...(name === '?' || name === '音' ? { specialTag: name } : {}),
            ...(state.length ? { tagState: '@' + state.join('@') } : {}),
            ...(heading ? { heading, kind: 1, autoText: row.text } : {}),
            locked: !!row.locked,
            ...(row.locator ? { locator: row.locator, source_text: row.source_text } : {}),
            ...(row.take ? { take: row.take } : {}),
        };
    };
    doc.chapters.forEach((c, i) => {
        const k = c.editorIndex ?? i;
        order.push(k);
        titles[k] = c.title;
        sources[k] = { id: c.id, source_key: c.source_key, volume: c.volume || '' };
        lines[k] = [
            ...(i === 0 && doc.include_opening !== false ? [readLine(doc.opening, 'book')] : []),
            readLine(c.heading, 'chapter'),
            ...c.lines.map((row) => readLine(row)),
        ];
        mixes[k] = {
            volume: 1,
            muted: false,
            ...c.mix,
            tracks: c.tracks.map((t, j) => ({
                id: t.editor?.id || j + 1,
                type: t.kind === '音乐' ? 'music' : 'sfx',
                name: t.editor?.name || t.kind + ' ' + (j + 1),
                label: t.label,
                asset: t.file,
                start: t.start,
                offset: t.editor?.offset || 0,
                length: t.editor?.length ?? t.duration ?? 1,
                volume: t.editor?.volume ?? t.gain,
                muted: !!t.editor?.muted,
            })),
        };
        for (const row of lines[k]) if (row.recording) row.recording = row.recordingFile || row.recording;
    });
    return {
        names,
        characters,
        profiles,
        titles,
        lines,
        mixes,
        sources,
        order,
        settings,
        metadata: { title: doc.title, author: doc.author, summary: doc.description, cover: doc.cover },
    };
}
export function toDocument(base, state) {
    const {
        names,
        profiles,
        characters,
        voices,
        voiceOptions,
        settings,
        meta,
        assets,
        order,
        titles,
        lines,
        mixes,
        sources,
        mediaNames,
        history,
        engine,
    } = state;
    const forLine = (row) => {
        const { id, role, text, heading: autoHeading, gap, locked, locator, source_text, take, ...editor } = row;
        const tag = (row.specialTag || names[role] || '旁白') + (row.tagState || '');
        if (editor.recording)
            editor.recording = editor.recordingFile = mediaNames.get(editor.recording) || editor.recording;
        const value = { id, tag, text, gap: gap || 0, locked: !!locked, editor };
        if (locator) Object.assign(value, { locator, source_text });
        if (take) value.take = take;
        if (row.processedAsset && row.processedSignature === state.signature(row, voices))
            value.rendered_asset = row.processedAsset;
        return value;
    };
    const chapters = order.map((k) => {
        const rows = lines[k];
        const header = rows.find((l) => l.heading === 'chapter');
        if (!header) throw Error('章节标题缺失');
        return {
            ...(sources[k] || {
                id: Math.max(0, ...sources.filter(Boolean).map((s) => s.id)) + k + 1,
                source_key: '',
                volume: '',
            }),
            editorIndex: k,
            title: titles[k],
            heading: forLine(header),
            lines: rows.filter((l) => !l.heading).map(forLine),
            mix: { volume: mixes[k].volume, muted: mixes[k].muted },
            tracks: mixes[k].tracks.map((t) => ({
                kind: t.type === 'music' ? '音乐' : '音效',
                label: t.label,
                file: mediaNames.get(t.asset) || t.asset,
                start: t.start,
                gain: t.muted ? 0 : t.volume,
                duration: t.length,
                editor: {
                    id: t.id,
                    name: t.name,
                    offset: t.offset,
                    length: t.length,
                    volume: t.volume,
                    muted: t.muted,
                },
            })),
        };
    });
    const opening = lines[order[0]].find((l) => l.heading === 'book');
    if (!opening) throw Error('开篇书名缺失');
    return {
        ...base,
        title: meta.title,
        author: meta.author,
        description: meta.summary,
        cover: meta.cover,
        opening: forLine(opening),
        default_role: names[settings.role] || '旁白',
        assets,
        chapters,
        characters: names.flatMap((name, i) =>
            profiles[i]?.removed
                ? []
                : [
                      {
                          ...characters[i],
                          name,
                          voice_description: profiles[i]?.description || '',
                          voice_overrides: {
                              ...(characters[i]?.voice_overrides || {}),
                              ...(voiceOptions[voices[i]]?.[engine]
                                  ? { [engine]: voiceOptions[voices[i]][engine] }
                                  : {}),
                          },
                      },
                  ],
        ),
        editor: {
            savedAt: state.savedAt,
            roleNames: names,
            profiles,
            voices,
            voiceOptions,
            settings,
            history,
            phase: state.phase,
        },
    };
}
