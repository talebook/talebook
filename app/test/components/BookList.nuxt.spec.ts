// @vitest-environment nuxt
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { asyncDataState, backendMock, pushMock, setNavbarMock, routeState } = vi.hoisted(() => ({
    asyncDataState: {
        value: null as null | {
            err: string;
            title: string;
            total: number;
            books: Array<Record<string, unknown>>;
            sort?: string;
            series_index_warnings?: {
                missing: number[];
                duplicates: Array<{ index: number; book_ids: number[] }>;
            };
        },
    },
    backendMock: vi.fn(),
    pushMock: vi.fn(),
    setNavbarMock: vi.fn(),
    routeState: {
        fullPath: '/author/Jane%20Austen',
        path: '/author/Jane%20Austen',
        params: { meta: 'author', name: 'Jane Austen' } as Record<string, string>,
        query: {} as Record<string, string>,
    },
}));

vi.mock('nuxt/app', async (importOriginal) => {
    const actual = await importOriginal<typeof import('nuxt/app')>();
    const proxies = new WeakMap<object, unknown>();
    return {
        ...actual,
        useAsyncData: vi.fn(() => ({ data: asyncDataState })),
        useNuxtApp: () => {
            const app = actual.useNuxtApp();
            if (!app) return app;
            let proxy = proxies.get(app);
            if (!proxy) {
                proxy = new Proxy(app, {
                    get(target, prop) {
                        if (prop === '$backend') return backendMock;
                        return Reflect.get(target, prop, target);
                    },
                });
                proxies.set(app, proxy);
            }
            return proxy;
        },
    };
});

vi.mock('vue-router', async (importOriginal) => {
    const actual = await importOriginal<typeof import('vue-router')>();
    return {
        ...actual,
        useRoute: () => ({
            ...(actual.useRoute() || {}),
            ...routeState,
        }),
        useRouter: () => ({ ...(actual.useRouter() || {}), push: pushMock }),
    };
});

vi.mock('@/stores/main', () => ({
    useMainStore: () => ({ setNavbar: setNavbarMock }),
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import BookList from '@/components/BookList.vue';

const translation = (key: string, params?: Record<string, unknown>) => {
    if (key === 'book.seriesIndexValue') return `Series index ${params?.index}`;
    if (key === 'book.seriesIndexDuplicateWarning') return `duplicate:${params?.indexes}`;
    if (key === 'book.seriesIndexMissingWarning') return `missing:${params?.count}`;
    return key;
};

describe('BookList.vue', () => {
    beforeEach(() => {
        backendMock.mockReset();
        pushMock.mockReset();
        setNavbarMock.mockReset();
        routeState.fullPath = '/author/Jane%20Austen';
        routeState.path = '/author/Jane%20Austen';
        routeState.params = { meta: 'author', name: 'Jane Austen' };
        routeState.query = {};
        asyncDataState.value = {
            err: 'ok',
            title: '"Jane Austen"编著的书籍',
            total: 2,
            books: [
                { id: 1, title: 'Pride and Prejudice', img: '/get/cover/1.jpg', comments: 'English edition' },
                { id: 2, title: '傲慢与偏见（示例译本）', img: '/get/cover/2.jpg', comments: 'Chinese edition' },
            ],
        };
    });

    it('renders author books restored from the SSR payload without repeating the request', async () => {
        const wrapper = mount(
            { components: { BookList }, template: '<v-app><BookList /></v-app>' },
            { global: { plugins: [vuetify], mocks: { $t: translation } } },
        );
        await flushPromises();

        expect(wrapper.text()).toContain('"Jane Austen"编著的书籍');
        expect(wrapper.findAll('[data-testid="book-card"]')).toHaveLength(2);
        expect(wrapper.text()).toContain('Pride and Prejudice');
        expect(wrapper.text()).toContain('傲慢与偏见（示例译本）');
        expect(backendMock).not.toHaveBeenCalled();
        wrapper.unmount();
    });

    it('shows series index chips, warnings and sort controls on a series page', async () => {
        routeState.fullPath = '/series/%E9%AD%94%E6%88%92';
        routeState.path = '/series/%E9%AD%94%E6%88%92';
        routeState.params = { meta: 'series', name: '魔戒' };
        routeState.query = {};
        asyncDataState.value = {
            err: 'ok',
            title: '"魔戒"丛书包含的书籍',
            total: 2,
            sort: 'series_index',
            series_index_warnings: {
                missing: [7],
                duplicates: [{ index: 1, book_ids: [1, 2] }],
            },
            books: [
                { id: 1, title: '魔戒同盟', img: '/get/cover/1.jpg', comments: 'first', series: '魔戒', series_index: 1 },
                { id: 2, title: '双塔奇兵', img: '/get/cover/2.jpg', comments: 'second', series: '魔戒', series_index: 2.5 },
            ],
        };
        const wrapper = mount(
            { components: { BookList }, template: '<v-app><BookList /></v-app>' },
            { global: { plugins: [vuetify], mocks: { $t: translation } } },
        );
        await flushPromises();

        expect(wrapper.find('[data-testid="series-sort-toggle"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="series-index-warnings"]').exists()).toBe(true);
        expect(wrapper.findAll('[data-testid="series-index-chip"]')).toHaveLength(2);
        expect(wrapper.text()).toContain('2.5');
        expect(wrapper.text()).toContain('duplicate:1');
        expect(wrapper.text()).toContain('missing:1');

        const titleButton = wrapper.findAll('[data-testid="series-sort-toggle"] button')[1];
        await titleButton.trigger('click');
        await flushPromises();
        expect(pushMock).toHaveBeenCalledWith({ query: { sort: 'title' } });
        wrapper.unmount();
    });

    it('resets the selected page to one when the sort changes', async () => {
        routeState.fullPath = '/series/%E9%AD%94%E6%88%92?start=60';
        routeState.path = '/series/%E9%AD%94%E6%88%92';
        routeState.params = { meta: 'series', name: '魔戒' };
        routeState.query = { start: '60' };
        asyncDataState.value = {
            err: 'ok',
            title: '"魔戒"丛书包含的书籍',
            total: 180,
            sort: 'series_index',
            books: [{ id: 1, title: '魔戒同盟', img: '/get/cover/1.jpg', comments: 'first', series: '魔戒', series_index: 1 }],
        };
        const wrapper = mount(
            { components: { BookList }, template: '<v-app><BookList /></v-app>' },
            { global: { plugins: [vuetify], mocks: { $t: translation } } },
        );
        await flushPromises();

        expect(wrapper.find('.v-pagination__item--is-active').text()).toBe('2');
        await wrapper.findAll('[data-testid="series-sort-toggle"] button')[1].trigger('click');
        await flushPromises();
        expect(pushMock).toHaveBeenCalledWith({ query: { sort: 'title' } });
        expect(wrapper.find('.v-pagination__item--is-active').text()).toBe('1');
        wrapper.unmount();
    });
});
