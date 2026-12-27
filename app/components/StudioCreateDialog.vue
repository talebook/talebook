<template>
    <v-dialog
        :model-value="true"
        max-width="440"
        aria-labelledby="create-project-title"
        @update:model-value="emit('close')"
    >
        <form
            class="studio-create"
            @submit.prevent="create"
        >
            <div class="dialog-heading">
                <span>Talebook · {{ t('studio.name') }}</span>
                <button
                    type="button"
                    :aria-label="t('common.close')"
                    @click="emit('close')"
                >
                    <v-icon
                        icon="mdi-close"
                        size="18"
                    />
                </button>
            </div>
            <h2 id="create-project-title">
                {{ t('studio.createProjectTitle') }}
            </h2>
            <button
                v-if="selected && !picking"
                type="button"
                class="book-row selected"
                data-testid="selected-book-panel"
                :aria-label="t('studio.chooseSource')"
                @click="pickAnother"
            >
                <img
                    :src="selected.img || selected.thumb"
                    alt=""
                >
                <span>
                    <strong>{{ selected.title }}</strong>
                    <small>{{ [selected.author, formats.join(' / ')].filter(Boolean).join(' · ') }}</small>
                </span>
                <v-icon
                    icon="mdi-chevron-down"
                    size="18"
                />
            </button>
            <div v-else>
                <label class="studio-search">
                    <v-icon
                        icon="mdi-magnify"
                        size="20"
                    />
                    <input
                        ref="searchBox"
                        v-model="query"
                        type="search"
                        :placeholder="t('studio.sourceSearch')"
                        :aria-label="t('studio.sourceSearch')"
                        @keydown.enter.prevent
                    >
                </label>
                <div class="results">
                    <button
                        v-for="book in books"
                        :key="book.id"
                        type="button"
                        class="book-row"
                        :data-testid="'select-audiobook-book-' + book.id"
                        @click="selectBook(book)"
                    >
                        <img
                            :src="book.thumb || book.img"
                            alt=""
                            loading="lazy"
                        >
                        <span>
                            <strong>{{ book.title }}</strong>
                            <small>{{ book.author }}</small>
                        </span>
                        <v-icon
                            v-if="book.id === selected?.id"
                            icon="mdi-check"
                            size="16"
                        />
                    </button>
                    <v-progress-circular
                        v-if="loading"
                        indeterminate
                        size="18"
                    />
                    <button
                        v-else-if="hasMore"
                        class="more"
                        type="button"
                        @click="loadBooks(offset)"
                    >
                        {{ t('studio.moreBooks') }}
                    </button>
                    <p v-else-if="!books.length && !error">
                        {{ t('audiobook.noSelectableBooks') }}
                    </p>
                </div>
            </div>
            <div
                v-if="error"
                class="notice"
                role="alert"
            >
                {{ error }}
                <button
                    type="button"
                    @click="retry"
                >
                    {{ t('common.retry') }}
                </button>
            </div>
            <template v-if="selected && !picking">
                <label class="project-field">
                    {{ t('studio.projectTitle') }}
                    <input
                        ref="titleInput"
                        v-model="title"
                        maxlength="100"
                        required
                    >
                </label>
                <p
                    v-if="unavailable"
                    class="notice"
                    role="status"
                >
                    {{ unavailable }}
                    <NuxtLink
                        v-if="needsConversion"
                        :to="'/book/' + selected.id + '?convert=epub'"
                    >
                        {{ t('audiobook.convertToEpubThenCreate') }}
                    </NuxtLink>
                </p>
            </template>
            <div class="actions">
                <button
                    class="studio-button"
                    type="button"
                    @click="emit('close')"
                >
                    {{ t('common.cancel') }}
                </button>
                <button
                    class="studio-button primary-action"
                    :disabled="picking || !ready || !!unavailable || !title.trim() || saving"
                    type="submit"
                >
                    {{ t('studio.createProject') }}
                </button>
            </div>
        </form>
    </v-dialog>
</template>
<script setup lang="ts">
interface SourceBook {
    id: number;
    title: string;
    author: string;
    thumb: string;
    img: string;
    media_type: string;
    available_formats?: string[];
    files?: { format: string }[];
}
const emit = defineEmits<{ close: [] }>();
const { t } = useI18n();
const { $backend } = useNuxtApp();
const query = ref('');
const title = ref('');
const searchBox = ref<HTMLInputElement>();
const titleInput = ref<HTMLInputElement>();
const books = ref<SourceBook[]>([]);
const selected = ref<SourceBook>();
const picking = ref(true);
const loading = ref(false);
const ready = ref(false);
const saving = ref(false);
const error = ref('');
const unavailable = ref('');
const needsConversion = ref(false);
const offset = ref(0);
const hasMore = ref(false);
const formats = computed(() => selected.value?.available_formats?.length
    ? selected.value.available_formats
    : selected.value?.files?.map(file => file.format) || []);
let requestId = 0;

async function loadBooks(start: number) {
    const id = ++requestId;
    loading.value = true;
    error.value = '';
    const keyword = query.value.trim();
    const path = keyword ? '/search?name=' + encodeURIComponent(keyword) + '&' : '/library?';
    try {
        const data = await $backend(path + 'size=30&start=' + start);
        if (id !== requestId) return;
        if (data.err !== 'ok') throw new Error(data.msg);
        const batch: SourceBook[] = data.books;
        books.value.push(...batch.filter(book => book.media_type !== 'comic'));
        offset.value = start + batch.length;
        hasMore.value = batch.length > 0 && offset.value < data.total;
    } catch (failure) {
        if (id === requestId) error.value = (failure as Error).message || t('audiobook.loadFailed');
    } finally {
        if (id === requestId) loading.value = false;
    }
}

watch(query, (_value, _old, onCleanup) => {
    requestId++;
    books.value = [];
    offset.value = 0;
    loading.value = true;
    const timer = setTimeout(() => loadBooks(0), 220);
    onCleanup(() => clearTimeout(timer));
});
onMounted(() => {
    searchBox.value?.focus();
    void loadBooks(0);
});

async function pickAnother() {
    requestId++;
    picking.value = true;
    error.value = '';
    await nextTick();
    searchBox.value?.focus();
}

async function selectBook(book: SourceBook) {
    const id = ++requestId;
    if (book.id !== selected.value?.id) title.value = book.title;
    selected.value = book;
    picking.value = false;
    loading.value = false;
    ready.value = false;
    error.value = '';
    unavailable.value = '';
    needsConversion.value = false;
    await nextTick();
    titleInput.value?.select();
    try {
        const result = await $backend('/book/' + book.id + '/audios');
        if (id !== requestId) return;
        if (result.err !== 'ok') throw new Error(result.msg);
        selected.value = result.book;
        const { generation } = result;
        needsConversion.value = generation.reason === 'format.not_supported';
        const reasons: Record<string, string> = {
            'format.not_supported': 'audiobook.unsupportedFormatDescription',
            'disk.low': 'audiobook.capacityUnavailable',
            permission: 'audiobook.permissionDeniedForGeneration',
            disabled: 'audiobook.audiobookDisabled',
        };
        if (!generation.can_generate) unavailable.value = t(reasons[generation.reason] || 'audiobook.createUnavailable');
        ready.value = true;
    } catch (failure) {
        if (id === requestId) error.value = (failure as Error).message || t('audiobook.loadFailed');
    }
}

function retry() {
    if (!picking.value && selected.value) return selectBook(selected.value);
    return loadBooks(offset.value);
}
async function create() {
    if (!selected.value || !ready.value || picking.value || unavailable.value || !title.value.trim() || saving.value) return;
    saving.value = true;
    try {
        const key = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
        sessionStorage.setItem('studio-new-' + key, title.value.trim());
        await navigateTo({ path: '/audio-studio/' + selected.value.id, query: { create: '1', project: key } });
    } catch (failure) {
        error.value = (failure as Error).message || t('audiobook.createUnavailable');
    } finally {
        saving.value = false;
    }
}
</script>
<style scoped>
.studio-create {
    background: rgb(var(--v-theme-surface));
    color: rgb(var(--v-theme-on-surface));
    border: 1px solid var(--studio-line);
    border-radius: 16px;
    padding: 20px 22px;
    font: 14px/1.5 StudioInter, system-ui, sans-serif;
    box-shadow: 0 16px 56px #0002;
    overflow: auto;
}
.dialog-heading, .actions { display: flex; justify-content: space-between; align-items: center; }
.dialog-heading, small, .more { color: var(--studio-muted); font-size: 12px; }
.dialog-heading button { width: 26px; height: 26px; border-radius: 6px; }
h2 { font-size: 19px; font-weight: 600; margin: 12px 0 18px; }
.results { max-height: min(320px, 44vh); overflow: auto; margin: 10px -6px; }
.book-row {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 8px;
    width: 100%;
    border-radius: 9px;
    text-align: left;
}
.book-row:hover, .dialog-heading button:hover { background: var(--studio-soft); }
.book-row.selected { border: 1px solid var(--studio-line); padding: 13px 16px; }
.book-row img { width: 32px; height: 47px; border-radius: 3px; object-fit: cover; }
.book-row span { display: grid; min-width: 0; flex: 1; gap: 3px; }
.book-row strong, small { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.book-row strong { font-weight: 550; }
.more, .results p { width: 100%; padding: 12px; text-align: center; }
.project-field { display: grid; gap: 6px; font-size: 13px; margin-top: 18px; }
.project-field input { color: inherit; padding: 8px 10px; font-size: 14px; border: 1px solid var(--studio-line); border-radius: 8px; }
.project-field input:focus { outline: 1px solid currentColor; }
.notice { margin: 12px 0 0; font-size: 13px; }
.notice button, .notice a { text-decoration: underline; color: inherit; }
.actions { justify-content: flex-end; gap: 8px; margin-top: 24px; }
</style>
