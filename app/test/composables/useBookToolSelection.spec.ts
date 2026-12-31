import { flushPromises, mount, type VueWrapper } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { defineComponent } from 'vue';
import { createMemoryHistory, createRouter } from 'vue-router';
import { useBookToolSelection } from '@/composables/useBookToolSelection';

const backend = vi.hoisted(() => vi.fn());
vi.mock('nuxt/app', async (importOriginal) => ({
    ...await importOriginal<typeof import('nuxt/app')>(),
    useNuxtApp: () => ({ $backend: backend }),
}));

let wrapper: VueWrapper | undefined;

async function mountPicker(bookId?: string, formats?: string[]) {
    const router = createRouter({
        history: createMemoryHistory(),
        routes: [{ path: '/', component: { template: '<div />' } }],
    });
    await router.push({ path: '/', query: bookId ? { book_id: bookId } : {} });
    let picker!: ReturnType<typeof useBookToolSelection>;
    wrapper = mount(defineComponent({
        setup() {
            picker = useBookToolSelection({ formats });
            return () => null;
        },
    }), { global: { plugins: [router] } });
    await flushPromises();
    return { picker, router };
}

const detail = (id: number, format: string) => ({
    err: 'ok',
    book: { id, title: `Book ${id}`, authors: ['Author'], files: [{ format }] },
});

const library = (id: number, format: string) => ({
    err: 'ok',
    books: [{ id, title: `Book ${id}`, authors: ['Author'], available_formats: [format] }],
});

const deferred = <T>() => {
    let resolve!: (value: T) => void;
    const promise = new Promise<T>(resolvePromise => { resolve = resolvePromise; });
    return { promise, resolve };
};

beforeEach(() => {
    backend.mockReset();
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
});

afterEach(() => {
    wrapper?.unmount();
    wrapper = undefined;
    vi.useRealTimers();
});

describe('useBookToolSelection', () => {
    it('preselects a compatible book from the normal book detail API', async () => {
        backend.mockResolvedValueOnce(detail(3, 'epub'));
        const { picker } = await mountPicker('3');

        expect(backend.mock.calls).toEqual([['/book/3']]);
        expect(picker.bookId.value).toBe(3);
        expect(picker.selectedBook.value?.label).toBe('Book 3 — Author [EPUB]');

        picker.onBookSearch(picker.selectedBook.value!.label);
        await vi.advanceTimersByTimeAsync(300);
        expect(backend).toHaveBeenCalledTimes(1);
    });

    it('rejects an incompatible preselection and searches for only the selected tool format', async () => {
        backend.mockResolvedValueOnce(detail(3, 'epub')).mockResolvedValueOnce(library(4, 'TXT'));
        const { picker } = await mountPicker('3', ['TXT']);
        expect(picker.bookId.value).toBeNull();

        picker.onBookSearch(' 陈 & 林 ');
        await vi.advanceTimersByTimeAsync(300);
        const request = new URL(backend.mock.lastCall![0], 'https://talebook.invalid');
        expect(request.pathname).toBe('/library');
        expect(Object.fromEntries(request.searchParams)).toEqual({ query: '陈 & 林', format: 'TXT', size: '60' });
        expect(picker.bookOptions.value.map(book => book.id)).toEqual([4]);
    });

    it('ignores a response superseded during debounce and keeps a selection outside later results', async () => {
        const first = deferred<ReturnType<typeof library>>();
        const current = { err: 'ok', books: [...library(2, 'TXT').books, ...library(4, 'EPUB').books] };
        backend
            .mockReturnValueOnce(first.promise)
            .mockResolvedValueOnce(current)
            .mockResolvedValueOnce(library(3, 'EPUB'));
        const { picker } = await mountPicker();
        expect(backend).toHaveBeenCalledWith('/library?query=&format=EPUB%2CTXT&size=60');

        picker.onBookSearch('next');
        first.resolve(library(1, 'EPUB'));
        await flushPromises();
        expect(picker.bookOptions.value).toEqual([]);
        expect(picker.booksLoading.value).toBe(true);
        await vi.advanceTimersByTimeAsync(300);
        expect(picker.bookOptions.value.map(book => book.id)).toEqual([2, 4]);

        picker.onBookSearch(' next ');
        await vi.advanceTimersByTimeAsync(300);
        expect(backend).toHaveBeenCalledTimes(2);
        expect(picker.bookOptions.value.map(book => book.id)).toEqual([2, 4]);

        picker.bookId.value = 2;
        picker.onBookSearch('later');
        expect(picker.bookOptions.value.map(book => book.id)).toEqual([2]);
        await vi.advanceTimersByTimeAsync(300);
        expect(picker.bookOptions.value.map(book => book.id)).toEqual([2, 3]);
        expect(picker.selectedBook.value?.id).toBe(2);
    });

    it('does not let old book detail replace a newer route preselection', async () => {
        const first = deferred<ReturnType<typeof detail>>();
        backend.mockReturnValueOnce(first.promise).mockResolvedValueOnce(detail(4, 'TXT'));
        const { picker, router } = await mountPicker('3');
        await router.push({ path: '/', query: { book_id: '4' } });
        await flushPromises();
        first.resolve(detail(3, 'EPUB'));
        await flushPromises();

        expect(picker.bookId.value).toBe(4);
        expect(picker.bookOptions.value.map(book => book.id)).toEqual([4]);
        expect(picker.booksLoading.value).toBe(false);
    });
});
