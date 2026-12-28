<template>
    <v-card>
        <v-card-title class="d-flex align-center flex-wrap ga-2 px-4 pt-4">
            <v-btn
                icon="mdi-arrow-left"
                variant="text"
                :aria-label="t('common.back')"
                @click="router.back()"
            />
            <h1 class="text-h6">
                {{ t('bookTools.epubMerge.title') }}
            </h1>
        </v-card-title>

        <v-card-text>
            <v-alert
                v-if="availabilityError"
                type="error"
                variant="tonal"
            >
                {{ availabilityError }}
            </v-alert>
            <template v-else>
                <p class="mb-4">
                    {{ t('bookTools.epubMerge.instructions') }}
                </p>
                <div class="d-flex flex-wrap align-start ga-2 mb-4">
                    <v-autocomplete
                        v-model="bookId"
                        class="merge-search"
                        :items="candidates"
                        item-title="label"
                        item-value="id"
                        :label="t('bookTools.common.bookSelect')"
                        :no-data-text="t('bookTools.common.noBooks')"
                        :loading="booksLoading"
                        :disabled="!available || !!busy"
                        variant="outlined"
                        density="compact"
                        hide-details
                        no-filter
                        @update:search="onBookSearch"
                    />
                    <v-btn
                        variant="tonal"
                        :disabled="!available || !selectedBook || !!busy"
                        @click="addBook"
                    >
                        {{ t('bookTools.epubMerge.addBook') }}
                    </v-btn>
                </div>

                <ol
                    v-if="books.length"
                    class="merge-order mb-5"
                    :aria-label="t('bookTools.epubMerge.order')"
                >
                    <li
                        v-for="(book, index) in books"
                        :key="book.id"
                        class="py-2"
                    >
                        <div class="d-flex flex-wrap align-center justify-space-between ga-2">
                            <div class="merge-label">
                                <div class="font-weight-medium">
                                    {{ book.title }}
                                </div>
                                <div
                                    v-if="book.authors.length"
                                    class="text-body-2 text-medium-emphasis"
                                >
                                    {{ book.authors.join(', ') }}
                                </div>
                            </div>
                            <div class="d-flex">
                                <v-btn
                                    icon="mdi-chevron-up"
                                    variant="text"
                                    :aria-label="t('bookTools.epubMerge.moveUp', { title: book.title })"
                                    :disabled="index === 0 || !!busy"
                                    @click="moveBook(index, -1, $event)"
                                />
                                <v-btn
                                    icon="mdi-chevron-down"
                                    variant="text"
                                    :aria-label="t('bookTools.epubMerge.moveDown', { title: book.title })"
                                    :disabled="index === books.length - 1 || !!busy"
                                    @click="moveBook(index, 1, $event)"
                                />
                                <v-btn
                                    icon="mdi-close"
                                    variant="text"
                                    :aria-label="t('bookTools.epubMerge.remove', { title: book.title })"
                                    :disabled="!!busy"
                                    @click="books.splice(index, 1)"
                                />
                            </div>
                        </div>
                        <details
                            v-if="preview?.books[index]?.chapters.length"
                            class="mt-1"
                        >
                            <summary>{{ t('bookTools.epubMerge.chapters') }}</summary>
                            <EpubMergeChapters :chapters="preview.books[index].chapters" />
                        </details>
                    </li>
                </ol>

                <v-text-field
                    v-model="title"
                    class="merge-title"
                    :label="t('bookTools.epubMerge.newTitle')"
                    :placeholder="books.length ? books[0].title + defaultSuffix : undefined"
                    :disabled="!available || !!busy"
                    variant="outlined"
                    density="compact"
                />

                <div class="d-flex flex-wrap ga-2">
                    <v-btn
                        variant="tonal"
                        :loading="busy === 'preview'"
                        :disabled="!available || books.length < 2 || !!busy"
                        @click="execute('preview')"
                    >
                        {{ t('bookTools.common.preview') }}
                    </v-btn>
                    <v-btn
                        color="primary"
                        :loading="busy === 'run'"
                        :disabled="!preview || !!busy || !!resultBookId"
                        @click="execute('run')"
                    >
                        {{ t('bookTools.common.saveNewAction') }}
                    </v-btn>
                </div>
                <v-alert
                    v-if="error"
                    type="error"
                    variant="tonal"
                    class="mt-4"
                >
                    {{ error }}
                </v-alert>
                <v-alert
                    v-else-if="resultBookId"
                    type="success"
                    variant="tonal"
                    class="mt-4"
                    role="status"
                >
                    <div class="d-flex align-center flex-wrap ga-2">
                        {{ t('bookTools.epubMerge.saved') }}
                        <v-btn
                            :to="`/book/${resultBookId}`"
                            variant="text"
                        >
                            {{ t('bookTools.epubMerge.openBook') }}
                        </v-btn>
                    </div>
                </v-alert>
                <p
                    v-else-if="preview"
                    class="mt-3 mb-0"
                    role="status"
                >
                    {{ t('bookTools.epubMerge.previewReady', { title: preview.title }) }}
                </p>
            </template>
        </v-card-text>
    </v-card>
</template>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useBookToolSelection } from '@/composables/useBookToolSelection';
import { useMainStore } from '@/stores/main';
import { bookToolUrl } from '@/utils/book-tools';

const { t } = useI18n();
const { $backend } = useNuxtApp();
const router = useRouter();
const route = useRoute();
useMainStore().setNavbar(true);
useHead(() => ({ title: t('bookTools.epubMerge.title') }));

const pluginKey = 'talebook.tool.epub-merge';
const { bookId, bookOptions, booksLoading, selectedBook, onBookSearch } = useBookToolSelection({ formats: ['EPUB'] });
const books = ref([]);
const candidates = computed(() => bookOptions.value.filter(book => !books.value.some(selected => selected.id === book.id)));
const title = ref('');
const preview = ref(null);
const resultBookId = ref(null);
const busy = ref('');
const error = ref('');
const available = ref(false);
const availabilityError = ref('');
const defaultSuffix = ref('');

function addBook() {
    const book = candidates.value.find(candidate => candidate.id === bookId.value);
    if (!book) return;
    books.value.push(book);
    bookId.value = null;
    onBookSearch('');
}

let preselect = !!route.query.book_id;
watch(selectedBook, book => {
    if (book && preselect) {
        preselect = false;
        addBook();
    }
});

const payload = computed(() => ({
    book_ids: books.value.map(book => book.id),
    params: { title: title.value.trim() },
}));

watch(payload, () => {
    preview.value = null;
    resultBookId.value = null;
    error.value = '';
});

async function moveBook(index, offset, event) {
    const button = event.currentTarget;
    const destination = index + offset;
    const [book] = books.value.splice(index, 1);
    books.value.splice(destination, 0, book);
    await nextTick();
    if (button.disabled) {
        (offset < 0 ? button.nextElementSibling : button.previousElementSibling)?.focus();
    } else {
        button.focus();
    }
}

async function execute(action) {
    if (busy.value) return;
    busy.value = action;
    error.value = '';
    resultBookId.value = null;
    if (action === 'preview') preview.value = null;
    try {
        const response = await $backend(bookToolUrl(pluginKey, action), {
            method: 'POST',
            body: JSON.stringify(payload.value),
        });
        if (response.err !== 'ok') error.value = response.msg || response.err;
        else if (action === 'preview') preview.value = response;
        else resultBookId.value = response.book_id;
    } catch (cause) {
        error.value = String(cause);
    } finally {
        busy.value = '';
    }
}

onMounted(async () => {
    try {
        const response = await $backend(bookToolUrl(pluginKey, 'describe'), { method: 'POST', body: '{}' });
        if (response.err === 'ok') {
            defaultSuffix.value = response.options?.default_title_suffix || '';
            available.value = true;
        } else {
            availabilityError.value = response.msg || response.err;
        }
    } catch (cause) {
        availabilityError.value = String(cause);
    }
});
</script>

<style scoped>
.merge-search { flex: 1 1 15rem; }
.merge-title { max-width: 32rem; }
.merge-order { padding-inline-start: 2rem; }
.merge-order > li { border-block-end: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); }
.merge-label { min-width: 0; overflow-wrap: anywhere; }
</style>
