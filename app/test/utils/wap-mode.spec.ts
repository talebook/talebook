import { describe, expect, it } from 'vitest';
import { wapModePath } from '../../utils/wap-mode';

describe('WAP version links', () => {
    it('carries the keyword and starts a fresh WAP search', () => {
        expect(wapModePath('/search', ' 百年 & 书 ', '/shelf')).toBe('/shelf/wap/?q=%E7%99%BE%E5%B9%B4+%26+%E4%B9%A6');
    });

    it('keeps the book and links other pages to the WAP home', () => {
        expect(wapModePath('/book/123/', undefined, '/shelf/')).toBe('/shelf/wap/book/123');
        expect(wapModePath('/book/123/readtxt', undefined, '')).toBe('/wap/');
        expect(wapModePath('/search', ['first', 'second'], '/shelf')).toBe('/shelf/wap/');
        expect(wapModePath('/', undefined, '')).toBe('/wap/');
    });
});
