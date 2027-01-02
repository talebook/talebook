import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { flushPromises, mount, VueWrapper } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';

vi.mock('vue-i18n', () => ({
    useI18n: () => ({ t: (key: string) => key }),
}));

const { backendMock } = vi.hoisted(() => ({ backendMock: vi.fn() }));

vi.mock('nuxt/app', () => ({
    useNuxtApp: () => ({ $backend: backendMock }),
}));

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

import BookExploreDialog from '@/components/BookExploreDialog.vue';

const book = { id: 12, title: '百年孤独' };

function dimensionsPayload(bookId = 12, overrides: Record<string, unknown> = {}) {
    return {
        err: 'ok',
        book_id: bookId,
        dimensions: [
            { key: 'author', field: 'authors', label: '作者', value_count: 1, total: 2, values: [{ value: '加西亚·马尔克斯', count: 2 }] },
            { key: 'publisher', field: 'publisher', label: '出版社', value_count: 1, total: 1, values: [{ value: '南海出版公司', count: 1 }] },
            { key: 'tag', field: 'tags', label: '标签', value_count: 2, total: 3, values: [{ value: '魔幻现实主义', count: 3 }, { value: '经典', count: 0 }] },
            { key: 'series', field: 'series', label: '丛书', value_count: 1, total: 0, values: [{ value: '新经典文库', count: 0 }] },
        ],
        ...overrides,
    };
}

const relatedBooks = [
    { id: 21, title: '霍乱时期的爱情', authors: ['加西亚·马尔克斯'], author: '加西亚·马尔克斯', img: '/get/cover/21.jpg' },
    { id: 22, title: '族长的秋天', authors: ['加西亚·马尔克斯'], author: '加西亚·马尔克斯', img: '/get/cover/22.jpg' },
];

const mounted: VueWrapper[] = [];

function mountDialog(modelValue = true) {
    const wrapper = mount(BookExploreDialog, {
        attachTo: document.body,
        global: { plugins: [vuetify] },
        props: { modelValue, book },
    });
    mounted.push(wrapper);
    return wrapper;
}

function testId(id: string): HTMLElement | null {
    return document.body.querySelector(`[data-testid="${id}"]`);
}

function button(id: string): HTMLButtonElement {
    const element = testId(id) as HTMLButtonElement | null;
    if (!element) throw new Error(`element not found: ${id}`);
    return element;
}

beforeEach(() => {
    backendMock.mockReset();
});

afterEach(() => {
    while (mounted.length) mounted.pop()?.unmount();
    document.body.innerHTML = '';
});

describe('BookExploreDialog.vue', () => {
    it('loads the explorable dimensions of the current book when opened', async () => {
        backendMock.mockResolvedValueOnce(dimensionsPayload());
        mountDialog();
        await flushPromises();

        expect(backendMock).toHaveBeenCalledWith('/book/12/explore', { silent: true });
        expect(testId('book-explore-current')?.textContent).toContain('百年孤独');
        for (const key of ['author', 'publisher', 'tag', 'series']) {
            expect(testId(`book-explore-value-${key}`)).not.toBeNull();
        }
        expect(document.body.textContent).toContain('book.explore.dimension.author');
        expect(document.body.textContent).toContain('book.explore.dimension.series');
        expect(document.body.textContent).toContain('加西亚·马尔克斯');
        expect(document.body.textContent).toContain('新经典文库');
        expect(testId('book-explore-back')).toBeNull();
    });

    it('does not request anything while the dialog stays closed', async () => {
        mountDialog(false);
        await flushPromises();
        expect(backendMock).not.toHaveBeenCalled();
        expect(testId('book-explore-dialog')).toBeNull();
    });

    it('loads related books for the chosen dimension and hides the current book link target', async () => {
        backendMock.mockResolvedValueOnce(dimensionsPayload());
        backendMock.mockResolvedValueOnce({ err: 'ok', book_id: 12, dimension: 'author', value: '加西亚·马尔克斯', total: 2, start: 0, size: 12, has_more: false, books: relatedBooks });
        mountDialog();
        await flushPromises();

        button('book-explore-value-author').click();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith(
            `/book/12/explore/author?value=${encodeURIComponent('加西亚·马尔克斯')}&start=0&size=12`,
            { silent: true },
        );
        expect(document.body.querySelectorAll('[data-testid="book-explore-book"]')).toHaveLength(2);
        expect(document.body.textContent).toContain('霍乱时期的爱情');
        expect(document.body.textContent).toContain('book.explore.booksCount');
        expect(testId('book-explore-back')).not.toBeNull();
        expect(testId('book-explore-dimension')?.textContent).toContain('加西亚·马尔克斯');
        expect(document.body.querySelector('[data-testid="book-explore-open-21"]')).not.toBeNull();
    });

    it('shows the empty state when a dimension has no other visible books', async () => {
        backendMock.mockResolvedValueOnce(dimensionsPayload());
        backendMock.mockResolvedValueOnce({ err: 'ok', book_id: 12, dimension: 'series', value: '新经典文库', total: 0, start: 0, size: 12, has_more: false, books: [] });
        mountDialog();
        await flushPromises();

        button('book-explore-value-series').click();
        await flushPromises();

        expect(testId('book-explore-empty')).not.toBeNull();
        expect(document.body.textContent).toContain('book.explore.empty');
    });

    it('shows a retryable error when loading fails', async () => {
        backendMock.mockRejectedValueOnce(new Error('network'));
        backendMock.mockResolvedValueOnce(dimensionsPayload());
        mountDialog();
        await flushPromises();
        expect(testId('book-explore-error')).not.toBeNull();

        button('book-explore-retry').click();
        await flushPromises();

        expect(testId('book-explore-error')).toBeNull();
        expect(testId('book-explore-value-author')).not.toBeNull();
    });

    it('keeps the error state for structured failures', async () => {
        backendMock.mockResolvedValueOnce({ err: 'book.not_found', msg: '书籍不存在' });
        mountDialog();
        await flushPromises();
        expect(testId('book-explore-error')).not.toBeNull();
        expect(testId('book-explore-value-author')).toBeNull();
    });

    it('walks into another book and back without losing the previous list', async () => {
        backendMock.mockResolvedValueOnce(dimensionsPayload());
        backendMock.mockResolvedValueOnce({ err: 'ok', book_id: 12, dimension: 'author', value: '加西亚·马尔克斯', total: 2, start: 0, size: 12, has_more: false, books: relatedBooks });
        backendMock.mockResolvedValueOnce(dimensionsPayload(21, {
            dimensions: [
                { key: 'tag', field: 'tags', label: '标签', value_count: 1, total: 1, values: [{ value: '爱情', count: 1 }] },
            ],
        }));
        mountDialog();
        await flushPromises();

        button('book-explore-value-author').click();
        await flushPromises();
        button('book-explore-open-21').click();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith('/book/21/explore', { silent: true });
        expect(testId('book-explore-current')?.textContent).toContain('霍乱时期的爱情');
        expect(testId('book-explore-value-tag')).not.toBeNull();
        expect(document.body.querySelectorAll('[data-testid="book-explore-book"]')).toHaveLength(0);

        button('book-explore-back').click();
        await flushPromises();

        expect(document.body.querySelectorAll('[data-testid="book-explore-book"]')).toHaveLength(2);
        expect(testId('book-explore-value-tag')).toBeNull();
        expect(backendMock).toHaveBeenCalledTimes(3);
    });

    it('appends the next page when more related books exist', async () => {
        backendMock.mockResolvedValueOnce(dimensionsPayload());
        backendMock.mockResolvedValueOnce({ err: 'ok', book_id: 12, dimension: 'tag', value: '魔幻现实主义', total: 3, start: 0, size: 12, has_more: true, books: relatedBooks });
        backendMock.mockResolvedValueOnce({ err: 'ok', book_id: 12, dimension: 'tag', value: '魔幻现实主义', total: 3, start: 2, size: 12, has_more: false, books: [{ id: 23, title: '迷宫中的将军', author: '加西亚·马尔克斯', img: '/get/cover/23.jpg' }] });
        mountDialog();
        await flushPromises();

        button('book-explore-value-tag').click();
        await flushPromises();
        expect(testId('book-explore-more')).not.toBeNull();
        button('book-explore-more').click();
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith(
            `/book/12/explore/tag?value=${encodeURIComponent('魔幻现实主义')}&start=2&size=12`,
            { silent: true },
        );
        expect(document.body.querySelectorAll('[data-testid="book-explore-book"]')).toHaveLength(3);
        expect(testId('book-explore-more')).toBeNull();
    });

    it('reloads from the new book when the dialog is reused for another book', async () => {
        backendMock.mockResolvedValue(dimensionsPayload(12));
        backendMock.mockResolvedValue(dimensionsPayload(31));
        const wrapper = mountDialog();
        await flushPromises();
        button('book-explore-value-author').click();
        await flushPromises();

        await wrapper.setProps({ modelValue: false });
        await wrapper.setProps({ modelValue: true, book: { id: 31, title: '族长的秋天' } });
        await flushPromises();

        expect(backendMock).toHaveBeenLastCalledWith('/book/31/explore', { silent: true });
        expect(testId('book-explore-current')?.textContent).toContain('族长的秋天');
    });
});
