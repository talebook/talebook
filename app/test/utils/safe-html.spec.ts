import { describe, expect, it } from 'vitest';
import { sanitizeBookComments } from '../../utils/safe-html';

const payload = [
    '<p>正常简介 <strong>加粗</strong> 与 <em>斜体</em><br>换行</p>',
    '<img src=x onerror="alert(1)">',
    '<svg onload="alert(2)"><circle>隐藏</circle></svg>',
    '<script>alert(3)</script>',
    '<iframe src="https://evil.example"></iframe>',
    '<style>body{display:none}</style>',
    '<a href="javascript:alert(4)" onclick="alert(5)">危险链接</a>',
    '<a href="https://example.com/book?x=1&amp;y=2" onclick="alert(6)">安全链接</a>',
].join('');

describe('sanitizeBookComments', () => {
    it('removes dangerous tags, event attributes and unsafe links', () => {
        const cleaned = sanitizeBookComments(payload);

        for (const forbidden of ['<img', '<svg', '<script', '<iframe', '<style', 'onerror', 'onload', 'onclick', 'javascript:', 'alert(']) {
            expect(cleaned).not.toContain(forbidden);
        }
        expect(cleaned).toContain('<p>正常简介 <strong>加粗</strong> 与 <em>斜体</em><br>换行</p>');
        expect(cleaned).toContain('<a href="https://example.com/book?x=1&amp;y=2" rel="noopener noreferrer nofollow">安全链接</a>');
        expect(cleaned).toContain('危险链接');
    });

    it('keeps common Calibre HTML formatting and strips unknown attributes', () => {
        const cleaned = sanitizeBookComments(
            '<div class="x" style="color:red" onclick="evil()"><p>段落</p>'
            + '<ul><li>条目</li></ul><blockquote>引用</blockquote>'
            + '<b>粗体</b><i>斜体</i><a title="t" href="https://example.com">链接</a></div>',
        );

        expect(cleaned).toBe(
            '<div><p>段落</p><ul><li>条目</li></ul><blockquote>引用</blockquote>'
            + '<b>粗体</b><i>斜体</i><a href="https://example.com" rel="noopener noreferrer nofollow">链接</a></div>',
        );
    });

    it('preserves plain text and entities without double escaping', () => {
        expect(sanitizeBookComments('冰与火的魔法故事')).toBe('冰与火的魔法故事');
        expect(sanitizeBookComments('&lt;b&gt;不是标签&lt;/b&gt; &amp; &nbsp;'))
            .toBe('&lt;b&gt;不是标签&lt;/b&gt; &amp; \u00a0');
        expect(sanitizeBookComments('第一行\n第二行')).toBe('第一行\n第二行');
    });

    it.each([null, undefined, '', '   ', {}, 123])('handles missing or non-string comments: %s', (value) => {
        expect(sanitizeBookComments(value)).toBe('');
    });

    it('rejects protocol-relative and data links while allowing http links', () => {
        expect(sanitizeBookComments('<a href="//evil.example">x</a>')).toBe('x');
        expect(sanitizeBookComments('<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a>')).toBe('x');
        expect(sanitizeBookComments('<a href="http://example.com">x</a>'))
            .toBe('<a href="http://example.com" rel="noopener noreferrer nofollow">x</a>');
    });

    it('escapes unclosed dangerous markup instead of emitting tags', () => {
        const cleaned = sanitizeBookComments('<p>可见文字</p><img src=x onerror=alert(1)');
        expect(cleaned).toContain('<p>可见文字</p>');
        expect(cleaned).not.toContain('<img');
        expect(cleaned).not.toContain('<script');
    });
});
