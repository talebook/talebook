import { describe, expect, it } from 'vitest';
import { loginLocation, loginReturnPath } from '../../utils/login-redirect';

describe('login return addresses', () => {
    it('keeps the original query and fragment as a single redirect value', () => {
        const source = '/me/shelf?tag=a%26b&tab=read#books';
        expect(loginLocation(source)).toEqual({ path: '/login', query: { redirect: source } });
        expect(loginReturnPath(source)).toBe(source);
    });

    it('uses the inherited fragment after an HTTP redirect', () => {
        expect(loginReturnPath('/read/1?reader=candle', '#chapter')).toBe('/read/1?reader=candle#chapter');
        expect(loginReturnPath('/read/1#original', '#inherited')).toBe('/read/1#original');
    });

    it('returns within the deployment path for current and legacy addresses', () => {
        expect(loginReturnPath('/team/books/read/1?reader=candle', '', '/team/books')).toBe(
            '/team/books/read/1?reader=candle',
        );
        expect(loginReturnPath('/read/1', '', '/team/books')).toBe('/team/books/read/1');
    });

    const invalidTargets = [null, ['/me/shelf'], 'https://example.invalid/', '//example.invalid/', '/\\', '/./login/', '/signup'];
    it.each(invalidTargets.map(target => [target]))(
        'uses the deployment home when the return address is invalid (%s)',
        target => expect(loginReturnPath(target, '', '/team/books')).toBe('/team/books/'),
    );
});
