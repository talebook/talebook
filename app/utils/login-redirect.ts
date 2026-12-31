import { normalizeBasePath, withBasePath } from './base-path';

const basePath = normalizeBasePath(import.meta.env.TALEBOOK_BASE_PATH || '');
const localOrigin = 'https://talebook.invalid';

export function isLoginEntry(path: string) {
    return ['/login', '/signup'].includes(path.replace(/\/+$/, '').toLowerCase());
}

export function loginLocation(fullPath: string) {
    return { path: '/login', query: { redirect: basePath + fullPath } };
}

export function loginReturnPath(target: unknown, hash = '', prefix = basePath) {
    const home = withBasePath('/', prefix);
    if (typeof target !== 'string' || !target.startsWith('/') || target.startsWith('//')) return home;
    if (/[\\\t\r\n]/.test(target.split(/[?#]/, 1)[0])) return home;

    const url = new URL(target, localOrigin);
    if (url.origin !== localOrigin || url.pathname.startsWith('//')) return home;

    const publicPath = withBasePath(url.pathname, prefix);
    if (isLoginEntry(publicPath.slice(prefix.length))) return home;

    // An HTTP redirect can carry the source fragment on the login URL itself.
    return publicPath + url.search + (url.hash || hash);
}
