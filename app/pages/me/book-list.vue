<template>
    <section :aria-label="t('bookLists.title')">
        <div class="d-flex flex-wrap align-center ga-3 mb-4">
            <v-select
                v-if="lists.length"
                :model-value="selectedId"
                :items="lists"
                :label="t('bookLists.selectList')"
                item-title="name"
                item-value="id"
                class="flex-grow-1"
                :disabled="busy"
                hide-details
                @update:model-value="selectList"
            />
            <v-btn
                ref="createButton"
                color="primary"
                prepend-icon="mdi-plus"
                :disabled="busy"
                @click="openEditor('create', $event)"
            >
                {{ t('bookLists.create') }}
            </v-btn>
        </div>
        <v-alert
            v-if="error"
            type="error"
            variant="tonal"
            class="mb-4"
            role="alert"
        >
            {{ error }}
            <v-btn
                variant="text"
                :disabled="busy"
                @click="refresh"
            >
                {{ t('bookLists.refresh') }}
            </v-btn>
        </v-alert>
        <v-progress-linear
            v-if="busy"
            :aria-label="t('bookLists.loading')"
            indeterminate
        />
        <p v-if="!busy && !error && !lists.length">
            {{ t('bookLists.emptyLists') }}
        </p>
        <div v-if="detail">
            <div class="d-flex flex-wrap ga-2 my-4">
                <v-btn
                    variant="text"
                    :disabled="busy"
                    @click="openEditor('rename', $event)"
                >
                    {{ t('bookLists.rename') }}
                </v-btn>
                <v-btn
                    variant="text"
                    color="error"
                    :disabled="busy"
                    @click="openEditor('delete', $event)"
                >
                    {{ t('bookLists.delete') }}
                </v-btn>
                <v-btn
                    variant="tonal"
                    :disabled="busy"
                    @click="setSharing(!detail.share_token)"
                >
                    {{ t(detail.share_token ? 'bookLists.revoke' : 'bookLists.share') }}
                </v-btn>
            </div>
            <div
                v-if="detail.share_token"
                class="mb-4"
            >
                <v-text-field
                    :model-value="shareUrl"
                    :label="t('bookLists.shareLink')"
                    :hint="t('bookLists.shareHint')"
                    persistent-hint
                    readonly
                />
                <v-btn
                    variant="tonal"
                    @click="copyLink"
                >
                    {{ t('bookLists.copy') }}
                </v-btn>
                <span
                    class="ml-3"
                    aria-live="polite"
                >{{ copyMessage }}</span>
            </div>
            <p v-if="!books.length">
                {{ t('bookLists.emptyOwnedBooks') }}
            </p>
            <v-list v-else>
                <v-list-item
                    v-for="book in books"
                    :key="book.id"
                >
                    <NuxtLink
                        :to="`/book/${book.id}`"
                        class="text-break"
                    >
                        {{ book.title }}
                    </NuxtLink>
                    <v-list-item-subtitle>{{ book.author }}</v-list-item-subtitle>
                    <template #append>
                        <v-btn
                            icon="mdi-playlist-remove"
                            variant="text"
                            :aria-label="t('bookLists.remove', { title: book.title })"
                            :disabled="busy"
                            @click="removeBook(book.id)"
                        />
                    </template>
                </v-list-item>
            </v-list>
        </div>
        <v-dialog
            v-model="editorOpen"
            max-width="480"
            :aria-label="t(editorTitle)"
            :persistent="busy"
            @after-leave="restoreEditorFocus"
        >
            <v-card :title="t(editorTitle)">
                <form @submit.prevent="saveEditor">
                    <v-card-text>
                        <v-alert
                            v-if="editorError"
                            type="error"
                            role="alert"
                            variant="tonal"
                            class="mb-3"
                        >
                            {{ editorError }}
                        </v-alert>
                        <p v-if="editor === 'delete'">
                            {{ t('bookLists.deleteConfirm', { name: detail?.name }) }}
                        </p>
                        <v-text-field
                            v-else
                            v-model="name"
                            :label="t('bookLists.name')"
                            maxlength="100"
                            :disabled="busy"
                            autofocus
                        />
                    </v-card-text>
                    <v-card-actions>
                        <v-spacer />
                        <v-btn
                            :disabled="busy"
                            @click="editorOpen = false"
                        >
                            {{ t('common.cancel') }}
                        </v-btn>
                        <v-btn
                            type="submit"
                            :color="editor === 'delete' ? 'error' : 'primary'"
                            :disabled="editor !== 'delete' && !name.trim()"
                            :loading="busy"
                        >
                            {{ t(editor === 'delete' ? 'bookLists.delete' : 'bookLists.save') }}
                        </v-btn>
                    </v-card-actions>
                </form>
            </v-card>
        </v-dialog>
    </section>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

const { t } = useI18n();
const { $backend } = useNuxtApp();
const router = useRouter();
const lists = ref([]);
const selectedId = ref(null);
const detail = ref(null);
const books = ref([]);
const busy = ref(true);
const error = ref('');
const copyMessage = ref('');
const editorOpen = ref(false);
const editor = ref('create');
const editorTitle = computed(() => ({
    create: 'bookLists.create',
    rename: 'bookLists.rename',
    delete: 'bookLists.delete',
})[editor.value]);
const editorError = ref('');
const name = ref('');
const createButton = ref(null);
let editorTrigger = null;
const listPath = computed(() => `/book-list/${selectedId.value}`);
const shareUrl = computed(() => {
    if (!import.meta.client || !detail.value?.share_token) return '';
    const href = router.resolve(`/shared-book-list/${detail.value.share_token}`).href;
    return new URL(href, window.location.origin).href;
});

async function request(path, options) {
    const result = await $backend(path, options);
    if (result.err === 'params.book.invalid') throw new Error(t('bookLists.bookUnavailable'));
    if (result.err !== 'ok') throw new Error();
    return result;
}

async function loadDetail(id) {
    detail.value = null;
    books.value = [];
    copyMessage.value = '';
    selectedId.value = id;
    if (id === null) return;
    const result = await request(listPath.value);
    detail.value = result.list;
    books.value = result.books;
}

async function loadLists(preferredId = selectedId.value) {
    const result = await request('/book-list');
    lists.value = result.lists;
    const selected = lists.value.find(list => list.id === preferredId) ?? lists.value[0];
    await loadDetail(selected?.id ?? null);
}

async function run(action, fallback, feedback = error) {
    if (busy.value) return;
    busy.value = true;
    feedback.value = '';
    try {
        await action();
    } catch (failure) {
        feedback.value = failure instanceof Error && failure.message ? failure.message : t(fallback);
    } finally {
        busy.value = false;
    }
}

function refresh() {
    return run(() => loadLists(), 'bookLists.loadError');
}

function selectList(id) {
    return run(() => loadDetail(id), 'bookLists.loadError');
}

function openEditor(mode, event) {
    editorTrigger = event.currentTarget;
    editorError.value = '';
    editor.value = mode;
    name.value = mode === 'rename' ? detail.value.name : '';
    editorOpen.value = true;
}

function restoreEditorFocus() {
    if (editorTrigger?.isConnected) {
        editorTrigger.focus();
    } else {
        createButton.value?.$el.focus();
    }
}

function saveEditor() {
    return run(async () => {
        let id = selectedId.value;
        if (editor.value === 'delete') {
            await request(listPath.value, { method: 'DELETE' });
        } else {
            const create = editor.value === 'create';
            const result = await request(create ? '/book-list' : listPath.value, {
                method: create ? 'POST' : 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ name: name.value.trim() }),
            });
            if (create) id = result.list.id;
        }
        editorOpen.value = false;
        error.value = '';
        try {
            await loadLists(id);
        } catch {
            error.value = t('bookLists.loadError');
        }
    }, 'bookLists.saveError', editorError);
}

function setSharing(enabled) {
    return run(async () => {
        const result = await request(`${listPath.value}/share`, { method: enabled ? 'PUT' : 'DELETE' });
        detail.value.share_token = enabled ? result.list.share_token : null;
        copyMessage.value = '';
    }, 'bookLists.saveError');
}

async function copyLink() {
    try {
        await navigator.clipboard.writeText(shareUrl.value);
        copyMessage.value = t('bookLists.copied');
    } catch {
        copyMessage.value = t('bookLists.copyError');
    }
}

function removeBook(id) {
    return run(async () => {
        await request(`${listPath.value}/book/${id}`, { method: 'DELETE' });
        books.value = books.value.filter(book => book.id !== id);
    }, 'bookLists.saveError');
}

onMounted(() => {
    busy.value = false;
    return refresh();
});
</script>
