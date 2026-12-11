const params = new URLSearchParams(location.search);
export const projectId = /^\d+$/.test(params.get('book') || '') ? Number(params.get('book')) : null;
export const projectKey = /^[0-9a-f]{32}$/.test(params.get('project') || '') ? params.get('project') : null;
export const initialScreen = params.get('screen') || 'workshop';
const base = new URL('../', location.href).pathname.replace(/\/$/, '');
export const assetUrl = (book, asset) =>
    base + '/media/audio-studio/' + book + '/asset/' + asset + '.wav' + (projectKey ? '?project=' + projectKey : '');
export async function api(path, method = 'GET', data) {
    if (projectKey && path.includes('/audio-studio'))
        path += (path.includes('?') ? '&' : '?') + 'project=' + projectKey;
    if (projectKey && path.endsWith('/audio-jobs') && method === 'POST')
        data = {
            ...data,
            studio_project: projectKey,
            studio_title: sessionStorage.getItem('studio-new-' + projectKey) || undefined,
        };
    const binary = data instanceof Blob;
    // The surrounding Nuxt page owns session prompts, redirects and deployment-version checks.
    const host = window.frameElement;
    if (!host) {
        location.replace(base + '/audio-studio' + (projectId ? '/' + projectId : '') + location.search + location.hash);
        throw Error('正在打开工作室');
    }
    const options = { method, cache: 'no-store' };
    if (data !== undefined) {
        options.headers = { 'Content-Type': binary ? 'audio/wav' : 'application/json' };
        options.body = binary ? data : JSON.stringify(data);
    }
    const result = await new Promise((resolve, reject) =>
        host.dispatchEvent(new CustomEvent('studio-request', { detail: { path, options, resolve, reject } })),
    );
    if (result.err !== 'ok') {
        const e = new Error(result.msg || result.err);
        e.code = result.err;
        throw e;
    }
    return result;
}
export function navigate(path) {
    if (parent !== window) parent.postMessage({ type: 'studio-path', path }, location.origin);
    else location.assign(base + path);
}
export async function readProjects() {
    const { projects } = await api('/audio-studios');
    return projects.map((p) => ({
        id: p.book_id + (p.project_key ? '?project=' + p.project_key : ''),
        title: p.title,
        bookTitle: p.book_title,
        author: p.author || '',
        cover: p.cover || '',
        versions: p.versions || 0,
        published: p.published_version || Number(p.published),
        savedAt: p.saved_at || 0,
    }));
}
export async function getBook(id) {
    return (await api('/book/' + id + '/audios')).book;
}
export async function selectBook(body, { el, icon, coverArt, action, closeModal, sayStatus }) {
    const books = [];
    for (let offset = 0; ;) {
        const result = await api('/library?size=80&start=' + offset);
        const batch = result.books || [];
        books.push(...batch);
        offset += batch.length;
        if (!batch.length || offset >= result.total) break;
    }
    const eligible = books.filter((b) => b.media_type !== 'comic');
    const wrap = el('label', 'project-field', '原书'),
        search = el('input'),
        select = el('select'),
        name = el('input'),
        field = el('label', 'project-field', '项目名称');
    search.placeholder = '搜索书名或作者';
    search.setAttribute('aria-label', '搜索原书');
    select.setAttribute('aria-label', '选择原书');
    wrap.append(search, select);
    name.required = true;
    name.maxLength = 100;
    field.append(name);
    const card = el('button', 'source-book');
    card.type = 'button';
    card.title = '选择原书';
    card.setAttribute('aria-label', '选择原书');
    card.style.width = '100%';
    card.style.textAlign = 'left';
    body.append(card, wrap, field);
    wrap.hidden = true;
    const sourceDetails = new Map();
    function details(id) {
        if (!sourceDetails.has(id)) {
            sourceDetails.set(
                id,
                Promise.all([getBook(id), api('/book/' + id + '/audio-studio?status=1').catch(() => null)])
                    .then(([book, project]) => {
                        const formats = book.available_formats || book.files?.map((f) => f.format) || [];
                        const count = project?.jobs?.find(
                            (job) => !job.chapter_selection && !job.data?.revision && job.plan?.chapters?.length,
                        )?.plan.chapters.length;
                        return { book, formats, count };
                    })
                    .catch((error) => {
                        sourceDetails.delete(id);
                        throw error;
                    }),
            );
        }
        return sourceDetails.get(id);
    }
    function describe() {
        const book = eligible.find((b) => String(b.id) === select.value);
        name.value = book?.title || '';
        const caption = el('div'),
            author = book?.author || book?.authors?.join('、') || '',
            byline = el('small', null, author);
        caption.append(el('strong', null, name.value || '选择原书'), byline);
        card.replaceChildren(coverArt({ title: name.value, cover: book?.cover_url || '' }), caption, icon('check'));
        if (book)
            details(book.id)
                .then(({ formats, count }) => {
                    byline.textContent = [author, formats.join(' / '), count ? '原书 ' + count + ' 章' : '']
                        .filter(Boolean)
                        .join(' · ');
                })
                .catch(() => {});
    }
    const fill = () => {
        select.replaceChildren();
        for (const b of eligible.filter((b) =>
            (b.title + ' ' + (b.author || b.authors || '')).toLowerCase().includes(search.value.toLowerCase()),
        ))
            select.add(new Option(b.title, b.id));
        describe();
    };
    card.onclick = () => {
        wrap.hidden = !wrap.hidden;
        if (!wrap.hidden) search.focus();
    };
    search.oninput = fill;
    select.onchange = () => {
        describe();
        wrap.hidden = true;
        name.focus();
    };
    fill();
    name.select();
    action('取消', closeModal);
    const next = action(
        '创建项目',
        async () => {
            if (!select.value || !name.value.trim()) {
                sayStatus('请选择原书并填写项目名称');
                return;
            }
            try {
                const { book } = await details(Number(select.value));
                if (
                    !(book.available_formats || book.files?.map((f) => f.format) || []).some((f) =>
                        ['EPUB', 'TXT'].includes(String(f).toUpperCase()),
                    )
                ) {
                    sayStatus('原书需要包含 EPUB 或 TXT 格式');
                    return;
                }
            } catch (e) {
                sayStatus(e.message);
                return;
            }
            const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
                b.toString(16).padStart(2, '0'),
            ).join('');
            sessionStorage.setItem('studio-new-' + key, name.value.trim());
            navigate('/audio-studio/' + select.value + '?create=1&project=' + key);
        },
        true,
    );
    next.disabled = !eligible.length;
}
export async function realVoices() {
    const { catalog } = await api('/audio-voices');
    return catalog?.voices || [];
}
