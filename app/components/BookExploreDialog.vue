<template>
    <v-dialog
        :model-value="internalValue"
        max-width="960"
        scrollable
        data-testid="book-explore-dialog"
        @update:model-value="internalValue = $event"
    >
        <v-card class="book-explore-card">
            <v-card-title class="book-explore-header d-flex align-center px-5 pt-4">
                <v-avatar
                    color="primary"
                    variant="tonal"
                    size="40"
                    class="mr-3"
                >
                    <v-icon>mdi-compass-outline</v-icon>
                </v-avatar>
                <div class="flex-grow-1">
                    <div>{{ t('book.explore.title') }}</div>
                    <div
                        class="text-caption text-medium-emphasis font-weight-regular"
                        data-testid="book-explore-current"
                    >
                        {{ current?.title }}
                    </div>
                </div>
                <v-btn
                    icon="mdi-close"
                    variant="text"
                    :aria-label="t('common.close')"
                    @click="internalValue = false"
                />
            </v-card-title>

            <v-card-text
                v-if="stack.length > 0"
                class="book-explore-body px-5 pt-2"
            >
                <div
                    class="book-explore-toolbar d-flex align-center flex-wrap ga-2 mb-3"
                >
                    <v-btn
                        v-if="depth > 1"
                        variant="text"
                        size="small"
                        prepend-icon="mdi-arrow-left"
                        data-testid="book-explore-back"
                        @click="back"
                    >
                        {{ t('book.explore.back') }}
                    </v-btn>
                    <v-chip
                        v-if="current?.dimensionLabel"
                        size="small"
                        variant="tonal"
                        color="primary"
                        data-testid="book-explore-dimension"
                    >
                        {{ current.dimensionLabel }}: {{ current.value }}
                    </v-chip>
                    <v-spacer />
                    <span
                        v-if="current?.mode === 'books' && current.total > 0"
                        class="text-caption text-medium-emphasis"
                        data-testid="book-explore-total"
                    >
                        {{ t('book.explore.booksCount', { count: current.total }) }}
                    </span>
                </div>

                <v-progress-linear
                    v-if="current?.loading"
                    indeterminate
                    color="primary"
                    data-testid="book-explore-loading"
                />

                <v-alert
                    v-if="current?.error"
                    type="error"
                    variant="tonal"
                    density="compact"
                    role="alert"
                    data-testid="book-explore-error"
                >
                    <div class="d-flex align-center flex-wrap ga-2">
                        <span>{{ t('book.explore.error') }}</span>
                        <v-btn
                            size="small"
                            variant="text"
                            data-testid="book-explore-retry"
                            @click="loadCurrent"
                        >
                            {{ t('book.explore.retry') }}
                        </v-btn>
                    </div>
                </v-alert>

                <template v-else-if="current?.mode === 'dimensions'">
                    <p
                        v-if="dimensions.length === 0 && !current.loading"
                        class="text-body-2 text-medium-emphasis"
                        data-testid="book-explore-no-dimension"
                    >
                        {{ t('book.explore.noDimension') }}
                    </p>
                    <section
                        v-for="dimension in dimensions"
                        :key="dimension.key"
                        class="book-explore-section"
                    >
                        <h3 class="text-subtitle-1 mb-2">
                            {{ dimensionLabel(dimension) }}
                        </h3>
                        <div class="d-flex flex-wrap ga-2">
                            <v-btn
                                v-for="item in dimension.values"
                                :key="dimension.key + ':' + item.value"
                                size="small"
                                variant="tonal"
                                rounded="pill"
                                class="book-explore-value"
                                :data-testid="`book-explore-value-${dimension.key}`"
                                :data-value="item.value"
                                :disabled="current.loading"
                                @click="openDimension(dimension, item.value)"
                            >
                                <span class="book-explore-value__text">{{ item.value }}</span>
                                <span class="ml-2 text-medium-emphasis">{{ item.count }}</span>
                            </v-btn>
                        </div>
                    </section>
                </template>

                <template v-else>
                    <div
                        v-if="current.books.length > 0"
                        class="book-explore-grid"
                    >
                        <v-card
                            v-for="item in current.books"
                            :key="item.id"
                            :to="`/book/${item.id}`"
                            class="book-explore-book"
                            data-testid="book-explore-book"
                        >
                            <v-img
                                :src="item.img"
                                :alt="item.title"
                                aspect-ratio="11 / 15"
                                class="book-explore-cover"
                                cover
                            />
                            <div class="book-explore-book__body">
                                <div
                                    class="book-explore-book__title"
                                    :title="item.title"
                                >
                                    {{ item.title }}
                                </div>
                                <div class="text-caption text-medium-emphasis book-explore-book__author">
                                    {{ item.author || 'N/A' }}
                                </div>
                                <v-btn
                                    size="small"
                                    variant="text"
                                    color="primary"
                                    class="px-1"
                                    :data-testid="`book-explore-open-${item.id}`"
                                    :aria-label="t('book.explore.fromBook', { title: item.title })"
                                    @click.prevent.stop="exploreFrom(item)"
                                >
                                    {{ t('book.explore.continueFrom') }}
                                </v-btn>
                            </div>
                        </v-card>
                    </div>

                    <v-alert
                        v-else-if="!current.loading && !current.error"
                        type="info"
                        variant="tonal"
                        density="compact"
                        data-testid="book-explore-empty"
                    >
                        {{ t('book.explore.empty') }}
                    </v-alert>

                    <div
                        v-if="current.hasMore"
                        class="text-center mt-4"
                    >
                        <v-btn
                            variant="tonal"
                            color="primary"
                            :loading="current.loadingMore"
                            data-testid="book-explore-more"
                            @click="loadMore"
                        >
                            {{ t('book.explore.loadMore') }}
                        </v-btn>
                    </div>
                </template>
            </v-card-text>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useNuxtApp } from 'nuxt/app';

const props = defineProps({
    modelValue: { type: Boolean, default: false },
    book: { type: Object, default: () => ({ id: 0, title: '' }) },
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const { $backend } = useNuxtApp();

const PAGE_SIZE = 12;

const internalValue = computed({
    get: () => props.modelValue,
    set: value => emit('update:modelValue', value),
});

// 每一层是一个视图：先看当前书的维度，选维度后看相关书籍，再可以进入下一本书。
const EMPTY_LEVEL = {
    bookId: 0,
    title: '',
    mode: '',
    dims: [],
    dimension: '',
    dimensionLabel: '',
    value: '',
    books: [],
    total: 0,
    start: 0,
    hasMore: false,
    loading: false,
    loadingMore: false,
    error: false,
};

const stack = ref([]);
const current = computed(() => stack.value[stack.value.length - 1] ?? EMPTY_LEVEL);
const depth = computed(() => stack.value.length);
const dimensions = computed(() => current.value?.dims ?? []);

function newLevel(bookId, title, extra = {}) {
    return {
        bookId,
        title,
        mode: 'dimensions',
        dims: [],
        dimension: '',
        dimensionLabel: '',
        value: '',
        books: [],
        total: 0,
        start: 0,
        hasMore: false,
        loading: false,
        loadingMore: false,
        error: false,
        ...extra,
    };
}

function reset() {
    const bookId = Number(props.book?.id) || 0;
    stack.value = [newLevel(bookId, props.book?.title || '')];
    loadCurrent();
}

function dimensionLabel(dimension) {
    return t('book.explore.dimension.' + dimension.key);
}

async function request(path) {
    const response = await $backend(path, { silent: true });
    if (!response || response.err !== 'ok') {
        throw new Error(response?.msg || '');
    }
    return response;
}

async function loadCurrent() {
    const level = current.value;
    if (!level || !level.bookId) return;
    level.error = false;
    level.loading = true;
    try {
        if (level.mode === 'dimensions') {
            const response = await request(`/book/${level.bookId}/explore`);
            level.dims = (response.dimensions || []).filter(dimension => (dimension.values || []).length > 0);
        } else {
            level.books = [];
            level.start = 0;
            await fetchBooks(level, 0);
        }
    } catch {
        level.error = true;
    } finally {
        level.loading = false;
    }
}

async function fetchBooks(level, start) {
    const query = [
        `value=${encodeURIComponent(level.value)}`,
        `start=${start}`,
        `size=${PAGE_SIZE}`,
    ].join('&');
    const response = await request(`/book/${level.bookId}/explore/${level.dimension}?${query}`);
    level.books = start === 0 ? response.books || [] : level.books.concat(response.books || []);
    level.total = response.total || 0;
    level.start = start + (response.books || []).length;
    level.hasMore = Boolean(response.has_more);
}

async function openDimension(dimension, value) {
    if (current.value.loading) return;
    stack.value.push(newLevel(current.value.bookId, current.value.title, {
        mode: 'books',
        dimension: dimension.key,
        dimensionLabel: dimensionLabel(dimension),
        value,
    }));
    await loadCurrent();
}

async function exploreFrom(book) {
    stack.value.push(newLevel(book.id, book.title));
    await loadCurrent();
}

function back() {
    if (stack.value.length > 1) stack.value.pop();
}

async function loadMore() {
    const level = current.value;
    if (!level?.hasMore || level.loadingMore) return;
    level.loadingMore = true;
    level.error = false;
    try {
        await fetchBooks(level, level.start);
    } catch {
        level.error = true;
    } finally {
        level.loadingMore = false;
    }
}

watch(
    () => props.modelValue,
    value => {
        if (value) reset();
        else stack.value = [];
    },
    { immediate: true },
);

watch(
    () => props.book?.id,
    () => {
        if (props.modelValue) reset();
    },
);
</script>

<style scoped>
.book-explore-card {
    max-height: 90vh;
}

.book-explore-header {
    gap: 4px;
}

.book-explore-body {
    padding-bottom: 24px;
}

.book-explore-section + .book-explore-section {
    margin-top: 18px;
}

.book-explore-value {
    text-transform: none;
}

.book-explore-value__text {
    max-width: 220px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.book-explore-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 160px), 1fr));
    gap: 12px;
}

.book-explore-book {
    display: flex;
    flex-direction: column;
    padding: 8px;
    text-decoration: none;
}

.book-explore-cover {
    border-radius: 6px;
}

.book-explore-book__body {
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding-top: 6px;
}

.book-explore-book__title {
    font-weight: 600;
    font-size: .92rem;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
}

.book-explore-book__author {
    display: -webkit-box;
    -webkit-line-clamp: 1;
    line-clamp: 1;
    -webkit-box-orient: vertical;
    overflow: hidden;
}
</style>
