import { api, projectId } from './api.js';
import { tr, locale } from './i18n.js';

const status = {
    started: tr('调用中'),
    incomplete: tr('无结果'),
    succeeded: tr('已完成'),
    failed: tr('失败'),
    cached: tr('使用缓存'),
};
const clock = new Intl.DateTimeFormat(locale, { timeStyle: 'medium', hour12: false });

export function createCallLog({ el, button, running }) {
    // Keep new controls with their module so an older cached shell can still load.
    const dialog = el('dialog');
    dialog.id = 'callLog';
    dialog.setAttribute('aria-labelledby', 'callTitle');
    const heading = el('div', 'desk-heading');
    const title = el('h2', null, tr('AI 调用明细'));
    title.id = 'callTitle';
    const close = button('', 'icon-btn', () => dialog.close(), 'x');
    close.setAttribute('aria-label', tr('关闭'));
    heading.append(title, close);
    dialog.append(heading);
    document.body.append(dialog);
    const quick = button('', 'icon-btn', () => open(null, quick.id), 'list');
    quick.id = 'previewCalls';
    quick.title = tr('试听调用明细');
    quick.setAttribute('aria-label', quick.title);
    quick.setAttribute('aria-haspopup', 'dialog');
    document.getElementById('generateLine').after(quick);
    const list = el('div', 'call-list');
    const notice = el('span');
    notice.setAttribute('role', 'status');
    const chapters = el('select');
    chapters.setAttribute('aria-label', tr('筛选调用章节'));
    chapters.onchange = () => {
        pages.length = 0;
        changePage();
    };
    const retry = button(tr('重新加载'), 'btn', load);
    const previous = button(tr('上一页'), 'btn', () => {
        pages.pop();
        changePage();
    });
    const next = button(tr('下一页'), 'btn', () => {
        pages.push(cursor);
        changePage();
    });
    const context = el('span');
    const toolbar = el('div', 'call-toolbar');
    toolbar.append(context, chapters);
    const footer = el('div', 'call-footer');
    footer.append(notice, retry, previous, next);
    dialog.append(toolbar, list, footer);

    let job, returnFocus, request = 0, timer, cursor, pending = false, previewId = 0;
    const pages = [], previews = [];

    // Keep calls from temporary previews out of draft history, local storage and exports.
    async function preview(send, role, location) {
        pending = true;
        quick.classList.add('is-pending');
        if (dialog.open && !job) showPreviews();
        let calls;
        try {
            const response = await send();
            calls = response.calls;
            return response;
        } catch (error) {
            calls = error.calls;
            throw error;
        } finally {
            // The server uses a temporary one-line script with a placeholder narrator.
            if (Array.isArray(calls))
                previews.unshift(...calls.map((call) => ({
                    ...call,
                    id: ++previewId,
                    role: call.segment === 0 ? call.role : role,
                    location: call.segment === 0 ? tr('试听章名') : location,
                })));
            previews.splice(100);
            pending = false;
            quick.classList.remove('is-pending');
            if (dialog.open && !job) showPreviews();
        }
    }
    function showPreviews() {
        render(previews);
        notice.textContent = pending ? tr('正在生成试听…') : tr('仅在当前页面保留最近 100 条试听记录。');
    }

    function row(call) {
        const item = el('details', 'call-row');
        const summary = el('summary');
        const line = el('span', 'call-summary');
        const title = call.location || [
            tr('第 {0} 章', call.chapter),
            call.segment === 0 ? tr('章名') : tr('第{0}段', call.segment),
        ].join(' · ');
        const role = call.role === '旁白' ? tr('旁白') : call.role;
        const heading = [title, role, call.attempt > 1 && tr('第 {0} 次尝试', call.attempt)].filter(Boolean);
        const time = new Date(call.timestamp);
        line.append(el('strong', null, heading.join(' · ')), el('span', null, call.text || call.voice));
        summary.append(
            el('time', null, clock.format(time)),
            line,
            el('span', 'call-result ' + call.status, status[call.status] || call.status),
            el('span', 'call-duration', call.duration_ms == null ? '—' : call.duration_ms.toLocaleString(locale) + ' ms'),
        );
        const fields = el('dl');
        const field = (label, value) => fields.append(el('dt', null, label), el('dd', null, value));
        field(tr('请求时间'), time.toLocaleString(locale, { hour12: false }));
        field(tr('语音模型'), [...new Set([call.engine, call.model].filter(Boolean))].join(' · '));
        field(tr('音色'), call.voice);
        field(tr('分片与尝试'), tr('分片 {0} · 第 {1} 次尝试', call.chunk, call.attempt));
        if (call.status === 'cached') {
            field(tr('缓存文本'), call.text);
            field(tr('使用缓存'), tr('复用已生成的音频，本次未请求语音服务。'));
        } else {
            field(tr('发送文本'), call.text);
            field(tr('发送指令'), call.instructions || tr('未发送指令'));
            if (call.engine === 'doubao3') field(tr('行内标签'), call.inline ? tr('已启用') : tr('未启用'));
        }
        if (call.audio_bytes != null)
            field(tr('音频大小'), call.audio_bytes.toLocaleString(locale) + ' B');
        if (call.error_code || call.http_status)
            field(tr('错误代码'), [call.http_status && 'HTTP ' + call.http_status, call.error_code].filter(Boolean).join(' · '));
        item.append(summary, fields);
        item.dataset.call = call.id;
        item.dataset.status = call.status;
        return item;
    }
    function render(calls) {
        const current = new Map(Array.from(list.children, (item) => [item.dataset.call, item]));
        // Reuse settled rows so polling never resets expanded content, selection or keyboard focus.
        let after = null;
        const settled = !job || !running(job.id);
        for (const entry of [...calls].reverse()) {
            const call = settled && entry.status === 'started' ? { ...entry, status: 'incomplete' } : entry;
            const id = String(call.id);
            const old = current.get(id);
            current.delete(id);
            let item = old;
            if (old?.dataset.status !== call.status) {
                item = row(call);
                item.open = old ? old.open : calls.length === 1;
                if (old) {
                    const focus = old.contains(document.activeElement);
                    old.replaceWith(item);
                    if (focus) item.firstChild.focus({ preventScroll: true });
                }
            }
            if (!item.parentNode || item.nextSibling !== after) list.insertBefore(item, after);
            after = item;
        }
        for (const stale of current.values()) stale.remove();
        if (!calls.length) list.append(el('p', 'call-empty', pending && !job ? tr('正在生成试听…') : tr('暂无调用记录')));
    }
    function changePage() {
        list.replaceChildren();
        list.scrollTop = 0;
        notice.textContent = tr('正在加载调用记录…');
        previous.disabled = next.disabled = true;
        load();
    }
    async function load() {
        clearTimeout(timer);
        const token = ++request;
        retry.hidden = true;
        const query = new URLSearchParams({ limit: 50 });
        if (chapters.value) query.set('chapter', chapters.value);
        if (pages.length) query.set('before', pages.at(-1));
        const live = running(job.id);
        try {
            const data = await api('/book/' + projectId + '/audio-studio/job/' + job.id + '/calls?' + query);
            if (token !== request || !dialog.open) return;
            render(data.calls);
            cursor = data.next_before;
            previous.disabled = !pages.length;
            next.disabled = !cursor;
            notice.textContent = tr('第 {0} 页', pages.length + 1) + (live ? tr(' · 自动刷新') : '');
            // Fetch once more after the job settles, including calls completed during this read.
            if (live) timer = setTimeout(load, 1500);
        } catch (error) {
            if (token !== request || !dialog.open) return;
            notice.textContent = error.message || tr('请求失败，请重试');
            retry.hidden = false;
            previous.disabled = !pages.length;
            next.disabled = true;
        }
    }
    function open(target, id) {
        returnFocus = id;
        job = target;
        pages.length = 0;
        retry.hidden = true;
        previous.hidden = next.hidden = chapters.hidden = !job;
        context.textContent = job ? tr('任务 #') + job.id + ' · ' + job.engine : tr('本页试听');
        if (job) {
            chapters.replaceChildren(new Option(tr('全部章节'), ''));
            for (const chapter of job.rows) {
                if (job.chapterNumber && Number(chapter.place) !== job.chapterNumber) continue;
                chapters.add(new Option(chapter.place + ' · ' + chapter.name, chapter.place));
            }
            changePage();
        } else showPreviews();
        dialog.showModal();
    }
    dialog.addEventListener('close', () => {
        clearTimeout(timer);
        ++request;
        list.replaceChildren();
        document.getElementById(returnFocus)?.focus({ preventScroll: true });
    });
    function trigger(target) {
        const id = target ? 'jobCalls-' + target.id : 'deskPreviewCalls';
        const b = button(target ? tr('AI 调用明细') : tr('试听调用明细'), 'btn', () => open(target, id), 'list');
        b.id = id;
        b.setAttribute('aria-haspopup', 'dialog');
        return b;
    }
    return { trigger, preview };
}
