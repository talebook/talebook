import { withBasePath } from './base-path';

export const WAP_MODE_LABEL = 'WAP';

export function wapModePath(path: string, search: unknown, basePath?: string): string {
    const book = /^\/book\/([0-9]{1,18})\/?$/.exec(path);
    if (book) return withBasePath(`/wap/book/${book[1]}`, basePath);

    const keyword = typeof search === 'string' ? search.trim() : '';
    if ((path === '/search' || path === '/search/') && keyword) {
        return withBasePath(`/wap/?${new URLSearchParams({ q: keyword })}`, basePath);
    }
    return withBasePath('/wap/', basePath);
}
