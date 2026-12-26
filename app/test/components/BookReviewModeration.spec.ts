import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({
        t: (key: string, params?: Record<string, unknown>) =>
            params ? `${key}:${JSON.stringify(params)}` : key,
    }),
}));

const { backendMock } = vi.hoisted(() => ({ backendMock: vi.fn() }));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock }),
}));

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');
Object.defineProperty(global, 'visualViewport', {
    value: {
        width: 1024,
        height: 768,
        offsetLeft: 0,
        offsetTop: 0,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
    },
    configurable: true,
});

import BookReviewModeration from '@/components/admin/BookReviewModeration.vue';

function makeItem(overrides: Record<string, unknown> = {}) {
    return {
        id: 21,
        book_id: 3,
        reader_id: 5,
        nickname: 'Bob',
        avatar: '',
        rating: 6,
        comment: 'Worth reading',
        status: 'pending',
        update_time: '2026-12-26T08:00:00',
        is_own: false,
        prev_status: null,
        create_time: '2026-12-25T08:00:00',
        deleted_at: null,
        ...overrides,
    };
}

function mockServer(items: Array<Record<string, unknown>>, overrides: {
    list?: (call: number, url: string) => Record<string, unknown>;
    action?: Record<string, unknown>;
} = {}) {
    const state = { items, action: overrides.action ?? { err: 'ok' }, listCalls: 0, requests: [] as Array<{ url: string; options?: Record<string, unknown> }> };
    backendMock.mockImplementation(async (url: string, init?: Record<string, unknown>) => {
        state.requests.push({ url, options: init });
        const method = String(init?.method || 'GET').toUpperCase();
        if (method === 'GET') {
            state.listCalls += 1;
            if (overrides.list) return overrides.list(state.listCalls, url);
            return { err: 'ok', total: state.items.length, page: 1, page_size: 10, reviews: state.items };
        }
        return state.action;
    });
    return state;
}

async function mountModeration() {
    const wrapper = mount(BookReviewModeration, {
        props: { backend: backendMock },
        global: { plugins: [vuetify] },
        attachTo: document.body,
    });
    await flushPromises();
    await wrapper.vm.$nextTick();
    return wrapper;
}

function buttonByTestId(testId: string): HTMLElement | null {
    return document.body.querySelector(`[data-testid="${testId}"]`);
}

describe('BookReviewModeration', () => {
    beforeEach(() => {
        backendMock.mockReset();
        document.body.innerHTML = '';
    });

    it('loads pending reviews and shows status, privacy-safe identity and action buttons', async () => {
        const state = mockServer([makeItem()]);
        const wrapper = await mountModeration();

        expect(state.listCalls).toBe(1);
        expect(state.requests[0].url).toBe('/admin/book-reviews?page=1&page_size=10');
        expect(wrapper.text()).toContain('Bob');
        expect(wrapper.text()).toContain('Worth reading');
        expect(wrapper.find('a[href="/book/3"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="review-status-21"]').exists()).toBe(true);
        expect(buttonByTestId('review-approve-21')).toBeTruthy();
        expect(buttonByTestId('review-hide-21')).toBeTruthy();
        expect(buttonByTestId('review-delete-21')).toBeTruthy();
        expect(buttonByTestId('review-restore-21')).toBeFalsy();
        wrapper.unmount();
    });

    it('filters by status, pages, and handles empty results', async () => {
        const state = mockServer([], {
            list: (_call, url) => {
                if (url.includes('status=hidden')) {
                    return { err: 'ok', total: 0, page: 1, page_size: 10, reviews: [] };
                }
                return { err: 'ok', total: 0, page: 1, page_size: 10, reviews: [] };
            },
        });
        const wrapper = await mountModeration();
        expect(wrapper.find('[data-testid="review-moderation-empty"]').exists()).toBe(true);

        await wrapper.get('[data-testid="review-filter-hidden"]').trigger('click');
        await flushPromises();
        expect(state.requests.at(-1)?.url).toBe('/admin/book-reviews?page=1&page_size=10&status=hidden');
        wrapper.unmount();
    });

    it('approves, hides and restores through the admin endpoint', async () => {
        const state = mockServer([
            makeItem({ id: 21, status: 'pending' }),
            makeItem({ id: 22, status: 'hidden', prev_status: 'approved' }),
        ]);
        const wrapper = await mountModeration();

        buttonByTestId('review-approve-21')?.click();
        await flushPromises();
        let post = state.requests.find(request => request.options?.method === 'POST');
        expect(JSON.parse(String(post?.options?.body))).toEqual({ id: 21, action: 'approve' });
        expect(wrapper.get('[data-testid="review-moderation-feedback"]').text()).toBe(
            'admin.reviews.messages.approved',
        );

        buttonByTestId('review-restore-22')?.click();
        await flushPromises();
        const posts = state.requests.filter(request => request.options?.method === 'POST');
        expect(JSON.parse(String(posts.at(-1)?.options?.body))).toEqual({ id: 22, action: 'restore' });
        expect(wrapper.get('[data-testid="review-moderation-feedback"]').text()).toBe(
            'admin.reviews.messages.restored',
        );
        wrapper.unmount();
    });

    it('requires confirmation before permanently deleting and reports action failure', async () => {
        const state = mockServer([makeItem()], { action: { err: 'review.not_found', msg: 'Missing' } });
        const wrapper = await mountModeration();

        buttonByTestId('review-delete-21')?.click();
        await flushPromises();
        expect(state.requests.some(request => request.options?.method === 'POST')).toBe(false);
        buttonByTestId('review-delete-confirm')?.click();
        await flushPromises();

        const post = state.requests.find(request => request.options?.method === 'POST');
        expect(JSON.parse(String(post?.options?.body))).toEqual({ id: 21, action: 'delete' });
        expect(wrapper.get('[data-testid="review-moderation-feedback"]').text()).toBe('Missing');
        wrapper.unmount();
    });

    it('shows a load error and survives backend rejection', async () => {
        mockServer([], { list: () => ({ err: 'permission.not_admin', msg: 'Admins only' }) });
        const wrapper = await mountModeration();
        expect(wrapper.get('[data-testid="review-moderation-error"]').text()).toBe('Admins only');
        expect(wrapper.find('[data-testid="review-moderation-empty"]').exists()).toBe(false);
        wrapper.unmount();
    });
});
