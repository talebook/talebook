import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({
        locale: { value: 'zh-CN' },
        locales: { value: [{ code: 'zh-CN', name: '简体中文' }] },
        t: (key: string) => key,
    }),
}));

const { backend, storeState, routeState, routerMock } = vi.hoisted(() => ({
    backend: vi.fn(),
    storeState: {
        theme: 'light',
        nav: false,
        user: { is_login: false, is_admin: false, nickname: '', email: '', avatar: '' },
        sys: { allow: {} },
        setNavbar: vi.fn(),
        login: vi.fn(),
        toggleTheme: vi.fn(),
        setAlert: vi.fn(),
    },
    routeState: {
        params: { bid: '2' },
        path: '/book/2/readtxt',
        fullPath: '/book/2/readtxt',
        query: {} as Record<string, string>,
    },
    routerMock: {
        afterEach: vi.fn(() => vi.fn()),
        push: vi.fn(),
        replace: vi.fn(),
    },
}));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backend }),
    useHead: vi.fn(),
}));
vi.mock('vue-router', () => ({
    useRoute: () => routeState,
    useRouter: () => routerMock,
}));
vi.mock('@/stores/main', () => ({ useMainStore: () => storeState }));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');
(globalThis as Record<string, unknown>).visualViewport = {
    addEventListener: () => {},
    removeEventListener: () => {},
    width: 1024,
    height: 768,
    scale: 1,
    offsetLeft: 0,
    offsetTop: 0,
};

import ReadTxtPage from '@/pages/book/[bid]/readtxt.vue';

function mockBackend(secondChapterError = false) {
    backend.mockImplementation(async (path: string) => {
        if (path === '/user/info') return { err: 'user.need_login' };
        if (path === '/book/2') return { err: 'ok', book: { files: [{ format: 'txt' }] } };
        if (path.startsWith('/book/txt/init')) {
            return {
                err: 'ok',
                msg: '已解析',
                data: {
                    name: '无障碍测试书',
                    content: [
                        { title: '第一章', start: 0, end: 100 },
                        { title: '第二章', start: 100, end: 200 },
                    ],
                },
            };
        }
        if (path.startsWith('/book/2/progress')) return { err: 'user.need_login' };
        if (path.startsWith('/read/txt')) {
            const start = Number(new URL(path, 'http://test').searchParams.get('start'));
            if (start === 100 && secondChapterError) return { err: 'read.failed', msg: '读取失败' };
            return { err: 'ok', content: `正文 ${start}` };
        }
        return { err: 'ok' };
    });
}

function mountReader() {
    return mount({
        components: { ReadTxtPage },
        template: '<v-app><ReadTxtPage /></v-app>',
    }, {
        attachTo: document.body,
        global: {
            plugins: [vuetify],
            mocks: { $selectLocale: vi.fn() },
            stubs: {
                AnnotationPanel: true,
            },
        },
    });
}

describe('TXT reader accessibility', () => {
    beforeEach(() => {
        backend.mockReset();
        storeState.setNavbar.mockReset();
        Object.defineProperty(document.documentElement, 'scrollTo', { value: vi.fn(), configurable: true });
        window.scrollTo = vi.fn();
    });

    afterEach(() => {
        document.body.innerHTML = '';
    });

    it('names its icon controls, provides a real title link and announces chapter changes', async () => {
        mockBackend();
        const wrapper = mountReader();
        await flushPromises();
        await wrapper.vm.$nextTick();

        expect(wrapper.get('.reader-title-link').text()).toBe('无障碍测试书');
        expect(wrapper.find('button[aria-label="navigation.toggle"]').exists()).toBe(true);
        expect(wrapper.find('button[aria-label="navigation.switchTheme"]').exists()).toBe(true);
        expect(wrapper.get('h1').text()).toBe('无障碍测试书');

        const status = wrapper.get('.reader-status');
        expect(status.attributes('role')).toBe('status');
        expect(status.attributes('aria-live')).toBe('polite');
        expect(status.text()).toContain('第一章');

        const next = wrapper.findAll('button').find(button => button.text() === 'book.nextChapter');
        expect(next).toBeTruthy();
        await next!.trigger('click');
        await flushPromises();

        expect(status.text()).toContain('第二章');
        expect(wrapper.get('.novel-content').text()).toContain('正文 100');
        wrapper.unmount();
    });

    it('announces chapter load failures through the same live region', async () => {
        mockBackend(true);
        const wrapper = mountReader();
        await flushPromises();
        await wrapper.vm.$nextTick();

        const next = wrapper.findAll('button').find(button => button.text() === 'book.nextChapter');
        await next!.trigger('click');
        await flushPromises();

        expect(wrapper.get('.reader-status').text()).toContain('book.contentError');
        wrapper.unmount();
    });
});
