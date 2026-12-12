import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { useNuxtApp } from 'nuxt/app';

type BookOption = {
    id: number;
    title: string;
    authors: string[];
    formats: string[];
    label: string;
};

type LibraryBook = {
    id: number | string;
    title: string;
    authors?: string[];
    available_formats?: string[];
    files?: { format: string }[];
};

type SelectionOptions = {
    formats?: string[];
};

const toolFormats = ['EPUB', 'TXT'];

export function useBookToolSelection(options: SelectionOptions = {}) {
    const route = useRoute();
    const { $backend } = useNuxtApp();
    const allowedFormats = new Set((options.formats?.length ? options.formats : toolFormats).map(format => format.toUpperCase()));
    const bookId = ref<number | null>(null);
    const bookOptions = ref<BookOption[]>([]);
    const bookQuery = ref('');
    const booksLoading = ref(false);
    const selectedBook = computed(() => bookOptions.value.find(book => book.id === bookId.value) || null);

    const routeBookId = computed(() => {
        const raw = Array.isArray(route.query.book_id) ? route.query.book_id[0] : route.query.book_id;
        const value = Number(raw || 0);
        return Number.isSafeInteger(value) && value > 0 ? value : null;
    });

    let searchTimer: ReturnType<typeof setTimeout> | null = null;
    let latestRequest = 0;
    let requestedQuery: string | null = null;

    function clearSearchTimer() {
        if (searchTimer === null) return;
        clearTimeout(searchTimer);
        searchTimer = null;
    }

    function toBookOption(book: LibraryBook): BookOption {
        const available = new Set(
            (book.files?.map(file => file.format) ?? book.available_formats ?? []).map(format => format.toUpperCase()),
        );
        const formats = toolFormats.filter(format => available.has(format));
        const authors = book.authors ?? [];
        return {
            id: Number(book.id),
            title: book.title,
            authors,
            formats,
            label: `${book.title} — ${authors.join(', ')} [${formats.join('/')}]`,
        };
    }

    async function loadBooks(request: number, selectedId: number | null = null) {
        booksLoading.value = true;
        try {
            const query = new URLSearchParams({
                query: bookQuery.value,
                format: [...allowedFormats].join(','),
                size: '60',
            });
            const response = await $backend(selectedId === null ? `/library?${query}` : `/book/${selectedId}`);
            if (request !== latestRequest || response.err !== 'ok') return;

            const books: LibraryBook[] = selectedId === null ? (response.books ?? []) : [response.book].filter(Boolean);
            const nextOptions = books.map(toBookOption).filter(book => (
                book.formats.some(format => allowedFormats.has(format))
            ));
            if (selectedId !== null) {
                bookOptions.value = nextOptions.filter(book => book.id === selectedId);
                bookId.value = bookOptions.value.length ? selectedId : null;
                return;
            }
            const previousSelected = selectedBook.value;
            // 搜索结果改变时保留已选书籍，让下拉框仍能显示它的标题。
            if (previousSelected && !nextOptions.some(book => book.id === previousSelected.id)) {
                nextOptions.unshift(previousSelected);
            }
            bookOptions.value = nextOptions;
        } catch {
            // 搜索失败时保留已选书籍。
        } finally {
            if (request === latestRequest) booksLoading.value = false;
        }
    }

    function onBookSearch(value: string | null) {
        // 选定书籍时 Vuetify 会把完整标签写进搜索框。这不是搜索请求。
        if (value === selectedBook.value?.label) return;
        const query = value?.trim() ?? '';
        if (query === requestedQuery) return;
        requestedQuery = query;
        bookQuery.value = query;
        const previousSelected = selectedBook.value;
        bookOptions.value = previousSelected ? [previousSelected] : [];
        clearSearchTimer();
        const request = ++latestRequest;
        booksLoading.value = true;
        searchTimer = setTimeout(() => {
            searchTimer = null;
            void loadBooks(request);
        }, 300);
    }

    watch(routeBookId, selectedId => {
        clearSearchTimer();
        requestedQuery = selectedId === null ? '' : null;
        bookQuery.value = '';
        bookId.value = null;
        bookOptions.value = [];
        void loadBooks(++latestRequest, selectedId);
    }, { immediate: true });
    onBeforeUnmount(() => {
        latestRequest++;
        clearSearchTimer();
    });

    return {
        bookId,
        bookOptions,
        bookQuery,
        booksLoading,
        selectedBook,
        onBookSearch,
    };
}
