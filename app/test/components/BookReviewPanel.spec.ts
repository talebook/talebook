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

import BookReviewPanel from '@/components/BookReviewPanel.vue';

const baseStats = {
    err: 'ok',
    rating_count: 4,
    rating_average: 8.5,
    reading_count: 2,
    finished_count: 3,
    favorite_count: 5,
    recommend_count: 4,
};

function makeReview(overrides: Record<string, unknown> = {}) {
    return {
        id: 10,
        book_id: 1,
        reader_id: 7,
        nickname: 'Alice',
        avatar: '',
        rating: 9,
        comment: 'Great read',
        status: 'approved',
        update_time: '2026-12-26T10:00:00',
        is_own: false,
        ...overrides,
    };
}

function mockServer(options: {
    stats?: Record<string, unknown>;
    reviews?: Array<Record<string, unknown>>;
    own?: Record<string, unknown> | null;
    submit?: Record<string, unknown>;
    remove?: Record<string, unknown>;
} = {}) {
    const state = {
        stats: { ...baseStats, ...(options.stats || {}) },
        reviews: options.reviews ?? [makeReview()],
        own: options.own === undefined ? null : options.own,
        submit: options.submit ?? { err: 'ok', review: makeReview({ is_own: true }) },
        remove: options.remove ?? { err: 'ok', deleted: true },
        calls: [] as Array<{ url: string; options?: Record<string, unknown> }>,
    };
    backendMock.mockImplementation(async (url: string, init?: Record<string, unknown>) => {
        state.calls.push({ url, options: init });
        const method = String(init?.method || 'GET').toUpperCase();
        if (url === '/book/1/social-stats') return state.stats;
        if (url === '/book/1/reviews') {
            return { err: 'ok', total: state.reviews.length, reviews: state.reviews };
        }
        if (url === '/book/1/review' && method === 'GET') {
            return { err: 'ok', review: state.own };
        }
        if (url === '/book/1/review' && method === 'POST') {
            return state.submit;
        }
        if (url === '/book/1/review' && method === 'DELETE') {
            return state.remove;
        }
        return { err: 'params.invalid', msg: 'unexpected' };
    });
    return state;
}

async function mountPanel(props: Record<string, unknown> = {}) {
    const wrapper = mount(BookReviewPanel, {
        props: { bookId: 1, isLogin: false, backend: backendMock, ...props },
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

describe('BookReviewPanel', () => {
    beforeEach(() => {
        backendMock.mockReset();
        document.body.innerHTML = '';
    });

    it('shows stats, average stars and public reviews to guests without calling the own review API', async () => {
        const state = mockServer();
        const wrapper = await mountPanel();
        const vm = wrapper.vm as unknown as {
            stats: Record<string, unknown>;
            reviews: Array<Record<string, unknown>>;
            loading: boolean;
        };

        expect(vm.loading).toBe(false);
        expect(state.calls.map(call => call.url)).toEqual(['/book/1/social-stats', '/book/1/reviews']);
        expect(wrapper.get('[data-testid="review-rating-average"]').text()).toBe(
            'reviews.ratingValue:{"rating":"8.5"}',
        );
        expect(wrapper.get('[data-testid="review-rating-count"]').text()).toContain('4');
        expect(wrapper.get('[data-testid="review-stat-reading"]').text()).toContain('2');
        expect(wrapper.get('[data-testid="review-stat-finished"]').text()).toContain('3');
        expect(wrapper.get('[data-testid="review-stat-favorite"]').text()).toContain('5');
        expect(wrapper.get('[data-testid="review-stat-recommend"]').text()).toContain('4');
        expect(wrapper.find('[data-testid="review-login-prompt"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="review-form"]').exists()).toBe(false);
        expect(wrapper.text()).toContain('Alice');
        expect(wrapper.text()).toContain('Great read');
        expect(wrapper.text()).toContain('9/10');
        expect(wrapper.findAll('.review-card')).toHaveLength(1);
        wrapper.unmount();
    });

    it('renders empty stats and empty review state', async () => {
        mockServer({
            stats: {
                rating_count: 0,
                rating_average: null,
                reading_count: 0,
                finished_count: 0,
                favorite_count: 0,
                recommend_count: 0,
            },
            reviews: [],
        });
        const wrapper = await mountPanel();
        expect(wrapper.get('[data-testid="review-rating-average"]').text()).toBe('—');
        expect(wrapper.find('[data-testid="review-empty"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="review-feedback"]').exists()).toBe(false);
        wrapper.unmount();
    });

    it('loads the signed-in reader own review, pins its status and supports editing', async () => {
        const own = makeReview({
            id: 11,
            reader_id: 1,
            nickname: 'Me',
            rating: 7,
            comment: 'Original opinion',
            status: 'pending',
            is_own: true,
        });
        const state = mockServer({ own, reviews: [own, makeReview()] });
        state.submit = { err: 'ok', review: { ...own, rating: 10, comment: 'Updated opinion' } };
        const wrapper = await mountPanel({ isLogin: true });
        const vm = wrapper.vm as unknown as {
            form: { rating: number; comment: string };
            editing: boolean;
            ownReview: Record<string, unknown> | null;
        };

        expect(state.calls.map(call => call.url)).toEqual([
            '/book/1/social-stats',
            '/book/1/reviews',
            '/book/1/review',
        ]);
        expect(vm.ownReview?.id).toBe(11);
        expect(vm.form.rating).toBe(7);
        expect(vm.form.comment).toBe('Original opinion');
        expect(wrapper.find('[data-testid="review-status-pending"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="review-form"]').exists()).toBe(true);

        await wrapper.get('[data-testid="review-edit"]').trigger('click');
        expect(vm.editing).toBe(true);
        expect(wrapper.find('[data-testid="review-cancel-edit"]').exists()).toBe(true);

        vm.form.rating = 10;
        vm.form.comment = 'Updated opinion';
        await wrapper.get('[data-testid="review-form"]').trigger('submit.prevent');
        await flushPromises();

        const post = state.calls.find(call => call.options?.method === 'POST');
        expect(post).toBeTruthy();
        expect(JSON.parse(String(post?.options?.body))).toEqual({
            rating: 10,
            comment: 'Updated opinion',
        });
        expect(wrapper.get('[data-testid="review-feedback"]').attributes('data-feedback-code')).toBe('ok');
        expect(wrapper.get('[data-testid="review-feedback"]').text()).toBe('reviews.form.success');
        expect(vm.editing).toBe(false);
        wrapper.unmount();
    });

    it('validates rating range and comment length before submitting', async () => {
        const state = mockServer();
        const wrapper = await mountPanel({ isLogin: true });
        const vm = wrapper.vm as unknown as {
            form: { rating: number; comment: string };
            feedback: { code: string; message: string } | null;
        };

        vm.form.rating = 11;
        await wrapper.get('[data-testid="review-form"]').trigger('submit.prevent');
        expect(wrapper.get('[data-testid="review-feedback"]').attributes('data-feedback-code')).toBe(
            'params.invalid',
        );
        expect(wrapper.get('[data-testid="review-feedback"]').text()).toBe('reviews.form.invalidRating');
        expect(state.calls.some(call => call.options?.method === 'POST')).toBe(false);

        vm.form.rating = 3.5;
        await wrapper.get('[data-testid="review-form"]').trigger('submit.prevent');
        expect(wrapper.get('[data-testid="review-feedback"]').text()).toBe('reviews.form.invalidRating');
        expect(state.calls.some(call => call.options?.method === 'POST')).toBe(false);

        vm.form.rating = 8;
        vm.form.comment = 'x'.repeat(5001);
        await wrapper.get('[data-testid="review-form"]').trigger('submit.prevent');
        expect(wrapper.get('[data-testid="review-feedback"]').text()).toBe(
            'reviews.form.commentTooLong:{"max":5000}',
        );
        expect(state.calls.some(call => call.options?.method === 'POST')).toBe(false);
        wrapper.unmount();
    });

    it('surfaces server rejection such as a review ban and keeps the form editable', async () => {
        mockServer({ submit: { err: 'review.banned', msg: 'You are banned' } });
        const wrapper = await mountPanel({ isLogin: true });
        await wrapper.get('[data-testid="review-form"]').trigger('submit.prevent');
        await flushPromises();
        const feedback = wrapper.get('[data-testid="review-feedback"]');
        expect(feedback.attributes('data-feedback-code')).toBe('review.banned');
        expect(feedback.text()).toBe('You are banned');
        expect(wrapper.find('[data-testid="review-form"]').exists()).toBe(true);
        wrapper.unmount();
    });

    it('explains that a hidden review stays hidden after editing or resubmitting', async () => {
        const hiddenOwn = makeReview({
            id: 13,
            reader_id: 1,
            is_own: true,
            status: 'hidden',
            rating: 5,
            comment: 'Hidden opinion',
        });
        const state = mockServer({ own: hiddenOwn, reviews: [hiddenOwn] });
        const wrapper = await mountPanel({ isLogin: true });

        expect(wrapper.get('[data-testid="review-hidden-notice"]').text()).toBe('reviews.form.hiddenNotice');
        expect(wrapper.find('[data-testid="review-status-hidden"]').exists()).toBe(true);
        expect(wrapper.find('[data-testid="review-form"]').exists()).toBe(true);

        await wrapper.get('[data-testid="review-form"]').trigger('submit.prevent');
        await flushPromises();

        expect(state.calls.some(call => call.options?.method === 'POST')).toBe(true);
        expect(wrapper.get('[data-testid="review-hidden-notice"]').text()).toBe('reviews.form.hiddenNotice');
        expect(wrapper.find('[data-testid="review-status-hidden"]').exists()).toBe(true);
        wrapper.unmount();
    });

    it('confirms before soft-deleting the own review and reloads', async () => {
        const own = makeReview({ id: 12, is_own: true, status: 'approved' });
        const state = mockServer({ own, reviews: [own] });
        const wrapper = await mountPanel({ isLogin: true });
        await wrapper.get('[data-testid="review-delete"]').trigger('click');
        await flushPromises();
        expect(buttonByTestId('review-delete-confirm')).toBeTruthy();
        expect(state.calls.some(call => call.options?.method === 'DELETE')).toBe(false);

        state.own = null;
        state.reviews = [];
        buttonByTestId('review-delete-confirm')?.click();
        await flushPromises();

        expect(state.calls.some(call => call.options?.method === 'DELETE')).toBe(true);
        expect(wrapper.get('[data-testid="review-feedback"]').attributes('data-feedback-code')).toBe('ok');
        expect(wrapper.get('[data-testid="review-feedback"]').text()).toBe('reviews.form.deleted');
        expect(wrapper.find('[data-testid="review-empty"]').exists()).toBe(true);
        wrapper.unmount();
    });

    it('shows a load error when stats fail', async () => {
        backendMock.mockImplementation(async (url: string) => {
            if (url.endsWith('/social-stats')) return { err: 'book.not_found', msg: 'Book missing' };
            return { err: 'ok', reviews: [] };
        });
        const wrapper = await mountPanel();
        expect(wrapper.get('[data-testid="review-load-error"]').text()).toBe('Book missing');
        expect(wrapper.find('[data-testid="review-empty"]').exists()).toBe(false);
        expect(wrapper.find('[data-testid="review-form"]').exists()).toBe(false);
        wrapper.unmount();
    });

    it('shows a load error instead of overwriting when the own review cannot be loaded', async () => {
        backendMock.mockImplementation(async (url: string) => {
            if (url.endsWith('/social-stats')) return baseStats;
            if (url.endsWith('/reviews')) return { err: 'ok', total: 0, reviews: [] };
            return { err: 'server.error', msg: 'Unable to load own review' };
        });
        const wrapper = await mountPanel({ isLogin: true });
        expect(wrapper.get('[data-testid="review-load-error"]').text()).toBe('Unable to load own review');
        expect(wrapper.find('[data-testid="review-form"]').exists()).toBe(false);
        wrapper.unmount();
    });
});
