import { studioError, tr } from './i18n.js';
const params = new URLSearchParams(location.search);
export const projectId = /^\d+$/.test(params.get('book') || '') ? Number(params.get('book')) : null;
export const projectKey = /^[0-9a-f]{32}$/.test(params.get('project') || '') ? params.get('project') : null;
export const fromStudio = params.get('from') === 'studio' || !!projectKey;
export const initialScreen = params.get('screen') || 'workshop';
const base = new URL('../', location.href).pathname.replace(/\/$/, '');
export const assetUrl = (book, asset) =>
    base + '/media/audio-studio/' + book + '/asset/' + asset + '.wav' + (projectKey ? '?project=' + projectKey : '');
export async function api(path, method = 'GET', data, stream) {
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
        throw Error(tr('正在打开工作室'));
    }
    const options = { method, cache: 'no-store' };
    if (stream) Object.assign(options, { stream: true, signal: stream.signal });
    if (data !== undefined) {
        options.headers = { 'Content-Type': binary ? 'audio/wav' : 'application/json' };
        options.body = binary ? data : JSON.stringify(data);
    }
    let result = await new Promise((resolve, reject) =>
        host.dispatchEvent(new CustomEvent('studio-request', { detail: { path, options, resolve, reject } })),
    );
    if (stream && result[Symbol.asyncIterator]) {
        const rows = result;
        result = null;
        for await (const row of rows) {
            if (row.pcm) stream.push(row.pcm);
            else result = row;
        }
        if (!result || (result.err === 'ok' && !result.done && !result.take)) throw Error(tr('音频无法读取'));
    }
    if (result.err !== 'ok') {
        const e = new Error(studioError(result.msg, result.err));
        e.code = result.err;
        if (Array.isArray(result.calls)) e.calls = result.calls;
        throw e;
    }
    return result;
}
export function navigate(path) {
    if (parent !== window) parent.postMessage({ type: 'studio-path', path }, location.origin);
    else location.assign(base + path);
}
export async function realVoices() {
    const { catalog } = await api('/audio-voices?all_languages=1');
    return catalog?.voices || [];
}
