import { describe, expect, it } from 'vitest';
import { mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import BookCards from '@/components/BookCards.vue';
import BookCards_Small from '@/components/BookCards_Small.vue';
import { sanitizeBookComments } from '@/utils/safe-html';

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

const payload = [
    '<p>安全简介 <strong>加粗</strong></p>',
    '<img src=x onerror="window.__xss=1">',
    '<svg onload="window.__xss=2"><text>隐藏</text></svg>',
    '<script>window.__xss=3</script>',
    '<a href="javascript:alert(4)" onclick="alert(5)">危险链接</a>',
    '<a href="https://example.com" onclick="alert(6)">正常链接</a>',
].join('');

const books = [{ id: 1, title: 'XSS 测试书籍', img: 'img1.jpg', comments: payload }];

const globalOptions = {
    plugins: [vuetify],
    mocks: {
        $t: (key: string) => ({
            'messages.clickToView': '点击查看简介',
            'readingState.done': '已读',
            'messages.noBooks': '暂无书籍',
            'messages.addBooksFirst': '请先添加书籍',
        }[key] || key),
    },
};

describe('book comments XSS rendering', () => {
    it('sanitizes book comments in the shared helper', () => {
        const cleaned = sanitizeBookComments(payload);
        expect(cleaned).toContain('<p>安全简介 <strong>加粗</strong></p>');
        expect(cleaned).not.toContain('<img');
        expect(cleaned).not.toContain('<svg');
        expect(cleaned).not.toContain('<script');
        expect(cleaned).not.toContain('onerror');
        expect(cleaned).not.toContain('onload');
        expect(cleaned).not.toContain('javascript:');
    });

    it.each([
        ['BookCards', BookCards],
        ['BookCards_Small', BookCards_Small],
    ])('%s renders list-view comments safely and keeps formatting', (_name, component) => {
        const wrapper = mount(component, {
            global: globalOptions,
            props: { books },
        });

        const comments = wrapper.get('.book-comments');
        expect(comments.text()).toContain('安全简介');
        expect(comments.get('strong').text()).toBe('加粗');
        expect(comments.find('img').exists()).toBe(false);
        expect(comments.find('svg').exists()).toBe(false);
        expect(comments.find('script').exists()).toBe(false);
        expect(comments.html()).not.toContain('onerror');
        expect(comments.html()).not.toContain('onload');
        expect(comments.html()).not.toContain('javascript:');
        const link = comments.get('a');
        expect(link.attributes('href')).toBe('https://example.com');
        expect(link.attributes('rel')).toBe('noopener noreferrer nofollow');
    });
});
