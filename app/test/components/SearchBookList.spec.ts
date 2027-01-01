// @vitest-environment nuxt
import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { state, backendMock, pushMock, setNavbarMock } = vi.hoisted(() => ({
    state: {
        data: null as null | { value: unknown },
        route: {
            path: '/search',
            fullPath: '/search?name=%E7%AB%A5%E8%AF%9D',
            query: {} as Record<string, unknown>,
        },
    },
    backendMock: vi.fn(),
    pushMock: vi.fn(),
    setNavbarMock: vi.fn(),
}));

vi.mock('nuxt/app', async () => {
    const { ref } = await import('vue');
    state.data = ref(null);
    return {
        useAsyncData: vi.fn(() => ({ data: state.data })),
        useNuxtApp: () => ({ $backend: backendMock }),
    };
});

vi.mock('vue-router', () => ({
    useRoute: () => state.route,
    useRouter: () => ({ push: pushMock }),
}));

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

vi.mock('@/stores/main', () => ({
    useMainStore: () => ({ setNavbar: setNavbarMock }),
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');

import BookList from '@/components/BookList.vue';

const filtersPayload = {
    schema_version: 1,
    match: 'all',
    clauses: [
        { field: 'title', op: 'contains', value: '童话', negate: false },
        { field: 'format', op: 'exact', value: 'EPUB', negate: false },
    ],
};

function okResponse(overrides: Record<string, unknown> = {}) {
    return {
        err: 'ok',
        title: '搜索：童话',
        total: 1,
        hit_count: 1,
        canonical_query: 'title:"童话" and formats:"=EPUB"',
        human_readable: '全部满足：书名包含“童话”且格式为“EPUB”',
        clauses: [
            { index: 0, kind: 'filter', field: 'title', op: 'contains', text: '书名包含“童话”', canonical: 'title:"童话"' },
            { index: 1, kind: 'filter', field: 'format', op: 'exact', text: '格式为“EPUB”', canonical: 'formats:"=EPUB"' },
        ],
        books: [{ id: 1, title: '安徒生童话', img: '/get/cover/1.jpg', comments: '' }],
        search: {
            mode: 'structured',
            filters: filtersPayload,
            sort: null,
            order: null,
            clauses: [
                { index: 0, kind: 'filter', field: 'title', op: 'contains', text: '书名包含“童话”', canonical: 'title:"童话"' },
                { index: 1, kind: 'filter', field: 'format', op: 'exact', text: '格式为“EPUB”', canonical: 'formats:"=EPUB"' },
            ],
            hit_count: 1,
        },
        ...overrides,
    };
}

function mountBookList() {
    return mount(
        { components: { BookList }, template: '<v-app><BookList search-mode /></v-app>' },
        { attachTo: document.body, global: { plugins: [vuetify], mocks: { $t: (key: string) => key } } },
    );
}

beforeEach(() => {
    backendMock.mockReset();
    backendMock.mockResolvedValue({ err: 'ok', fields: [], limits: { max_clauses: 20 } });
    pushMock.mockReset();
    setNavbarMock.mockReset();
    state.data!.value = okResponse();
    state.route.path = '/search';
    state.route.fullPath = '/search?name=%E7%AB%A5%E8%AF%9D';
    state.route.query = {
        name: '童话',
        filters: JSON.stringify(filtersPayload),
        start: '60',
    };
});

describe('BookList search mode', () => {
    it('renders filter chips and removes one condition from the URL query', async () => {
        const wrapper = mountBookList();
        await flushPromises();

        expect(wrapper.text()).toContain('书名包含“童话”');
        expect(wrapper.text()).toContain('格式为“EPUB”');
        await wrapper.get('[data-testid="search-chip-1"] .v-chip__close').trigger('click');

        expect(pushMock).toHaveBeenCalledTimes(1);
        const target = pushMock.mock.calls[0]?.[0];
        expect(target.path).toBe('/search');
        expect(target.query.name).toBe('童话');
        expect(target.query.start).toBeUndefined();
        expect(JSON.parse(target.query.filters)).toEqual({
            schema_version: 1,
            match: 'all',
            clauses: [filtersPayload.clauses[0]],
        });
        wrapper.unmount();
    });

    it('removes the keyword chip while preserving structured filters', async () => {
        state.data!.value = okResponse({
            clauses: [
                { index: 0, kind: 'keyword', text: '关键词“童话”', canonical: '"童话"' },
                ...okResponse().clauses,
            ],
        });
        const wrapper = mountBookList();
        await flushPromises();

        await wrapper.get('[data-testid="search-chip-0"] .v-chip__close').trigger('click');
        const target = pushMock.mock.calls[0]?.[0];
        expect(target.query.name).toBeUndefined();
        expect(target.query.filters).toBe(JSON.stringify(filtersPayload));
        wrapper.unmount();
    });

    it('applies drawer filters, resets page offset, and closes on a successful response', async () => {
        state.route.query = { name: '童话' };
        state.data!.value = okResponse({ books: [], search: { mode: 'raw', filters: null, clauses: [] } });
        const wrapper = mountBookList();
        await flushPromises();

        await wrapper.get('[data-testid="advanced-open"]').trigger('click');
        await flushPromises();
        const input = document.querySelector<HTMLInputElement>('[data-testid="advanced-value-0"] input');
        expect(input).not.toBeNull();
        const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')?.set;
        setter?.call(input, '百年');
        input!.dispatchEvent(new Event('input', { bubbles: true }));
        await flushPromises();
        document.querySelector<HTMLElement>('[data-testid="advanced-apply"]')?.click();
        await flushPromises();

        expect(pushMock).toHaveBeenCalledTimes(1);
        const target = pushMock.mock.calls[0]?.[0];
        expect(target.query.name).toBe('童话');
        expect(target.query.start).toBeUndefined();
        expect(JSON.parse(target.query.filters)).toEqual({
            schema_version: 1,
            match: 'all',
            clauses: [{ field: 'title', op: 'contains', value: '百年', negate: false }],
        });

        state.data!.value = okResponse();
        await flushPromises();
        expect(wrapper.findComponent({ name: 'SearchAdvancedPanel' }).props('loading')).toBe(false);
        wrapper.unmount();
    });

    it('updates sort order in the URL and shows structured server errors', async () => {
        state.data!.value = okResponse({
            search: {
                mode: 'structured',
                filters: filtersPayload,
                sort: 'rating',
                order: 'desc',
                clauses: okResponse().clauses,
                hit_count: 1,
            },
        });
        state.route.query = { filters: JSON.stringify(filtersPayload), sort: 'rating', order: 'desc', start: '120' };
        const wrapper = mountBookList();
        await flushPromises();

        await wrapper.get('[data-testid="advanced-order"]').trigger('click');
        const target = pushMock.mock.calls[0]?.[0];
        expect(target.query).toMatchObject({ sort: 'rating', order: 'asc' });
        expect(target.query.start).toBeUndefined();
        wrapper.unmount();

        state.data!.value = {
            err: 'params.search.invalid',
            msg: '搜索条件有误',
            errors: [{ path: 'filters.clauses[0].value', code: 'value.required', message: '请输入筛选值' }],
        };
        const errorWrapper = mountBookList();
        await flushPromises();
        expect(errorWrapper.text()).toContain('搜索条件有误');
        expect(errorWrapper.text()).toContain('请输入筛选值');
        errorWrapper.unmount();
    });
});
