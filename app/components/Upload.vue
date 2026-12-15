<template>
    <div>
        <v-dialog
            v-model="dialog"
            aria-labelledby="book-upload-title"
            max-width="640"
            scrollable
        >
            <template #activator="{ props }">
                <v-btn
                    v-bind="props"
                    class="upload-btn"
                    color="pink"
                    icon="mdi-upload"
                    size="large"
                    elevation="4"
                    :aria-label="t('messages.uploadBooks')"
                />
            </template>
            <v-card>
                <v-toolbar
                    flat
                    density="compact"
                    color="primary"
                >
                    <v-toolbar-title id="book-upload-title">
                        {{ t('messages.uploadBooks') }}
                    </v-toolbar-title>
                    <v-spacer />
                    <v-btn
                        variant="text"
                        @click="dialog = false"
                    >
                        {{ t('messages.dialogClose') }}
                    </v-btn>
                </v-toolbar>
                <v-card-text>
                    <p v-if="uploadSettings?.chunk_enabled !== false">
                        {{ t('messages.uploadNotice') }}
                    </p>
                    <p class="text-caption mb-4">
                        {{ t('book.supportedFormatsUpload') }}
                    </p>
                    <input
                        ref="fileInput"
                        type="file"
                        accept=".epub,.mobi,.azw,.azw3,.pdf,.txt,.djvu,.uvz,.cbz,.zip,.cbr,.rar"
                        :multiple="maxBooks > 1"
                        hidden
                        @change="selectFiles"
                    >
                    <div class="d-flex flex-wrap align-center ga-3 mb-2">
                        <v-btn
                            ref="selectButton"
                            variant="outlined"
                            prepend-icon="mdi-plus"
                            :disabled="loading"
                            @click="fileInput?.click()"
                        >
                            {{ t('messages.selectEbook') }}
                        </v-btn>
                        <span class="text-body-2">{{ t('messages.uploadBatchLimit', { count: maxBooks }) }}</span>
                    </div>
                    <p
                        v-if="selectionError"
                        class="text-error text-body-2"
                        role="alert"
                    >
                        {{ t('messages.uploadTooManyFiles', { count: maxBooks }) }}
                    </p>
                    <ul
                        v-if="queue.length"
                        class="upload-list"
                        role="list"
                    >
                        <li
                            v-for="entry in queue"
                            :key="entry.id"
                            class="upload-row"
                        >
                            <v-icon
                                icon="mdi-file-document-outline"
                                aria-hidden="true"
                            />
                            <div class="upload-file">
                                <div class="font-weight-medium">
                                    {{ entry.file.name }}
                                </div>
                                <div class="text-body-2">
                                    {{ formatFileSize(entry.file.size) }} ·
                                    <template v-if="entry.status === 'uploading' && entry.progress !== null">
                                        {{ t('messages.uploadProgress', { percent: entry.progress }) }}
                                    </template>
                                    <template v-else-if="entry.status === 'merging'">
                                        {{ t('messages.uploadMerging') }}
                                    </template>
                                    <template v-else>
                                        {{ t('messages.uploadStatus.' + entry.status) }}
                                    </template>
                                </div>
                                <p
                                    v-if="entry.status === 'failed'"
                                    class="text-error text-body-2"
                                >
                                    {{ entry.error }}
                                </p>
                                <v-progress-linear
                                    v-if="['uploading', 'merging', 'success'].includes(entry.status)"
                                    class="upload-progress mt-2"
                                    :model-value="entry.progress ?? 0"
                                    :indeterminate="entry.status === 'merging' || entry.progress === null"
                                    :aria-label="entry.file.name"
                                    color="primary"
                                    height="4"
                                    rounded
                                />
                            </div>
                            <v-btn
                                v-if="entry.status === 'pending' && !loading"
                                variant="text"
                                icon="mdi-close"
                                density="comfortable"
                                :aria-label="t('messages.removeUploadFile', { name: entry.file.name })"
                                @click="removeFile(entry.id)"
                            />
                            <v-btn
                                v-else-if="entry.bookId"
                                variant="text"
                                icon="mdi-book-open-outline"
                                density="comfortable"
                                :to="'/book/' + entry.bookId"
                                :aria-label="t('messages.openUploadedBook', { name: entry.file.name })"
                                @click="dialog = false"
                            />
                        </li>
                    </ul>
                </v-card-text>
                <v-card-actions class="px-6">
                    <span
                        class="text-body-2"
                        role="status"
                    >
                        <template v-if="completed">
                            {{ t('messages.uploadBatchSummary', { done: completed, total: queue.length, failed: failures }) }}
                        </template>
                    </span>
                    <v-spacer />
                    <v-btn
                        variant="flat"
                        color="primary"
                        :loading="loading"
                        :disabled="!pendingCount || pendingCount > maxBooks"
                        @click="uploadQueue"
                    >
                        {{ t('actions.upload') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </div>
</template>

<script setup>
import { computed, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useMainStore } from '@/stores/main';

const { $backend, $alert } = useNuxtApp();
const { t, n } = useI18n();
const router = useRouter();
const store = useMainStore();

const loading = ref(false);
const dialog = ref(false);
const fileInput = ref(null);
const selectButton = ref(null);
const queue = ref([]);
const selectionError = ref(false);
let nextEntryId = 0;

const uploadSettings = computed(() => store.sys?.upload);
const maxBooks = computed(() => uploadSettings.value?.max_books ?? 10);
const pendingCount = computed(() => queue.value.filter(entry => entry.status === 'pending').length);
const completed = computed(() => queue.value.filter(entry => ['success', 'existing', 'failed'].includes(entry.status)).length);
const failures = computed(() => queue.value.filter(entry => entry.status === 'failed').length);

function formatFileSize(bytes) {
    if (bytes < 1024) return n(bytes) + ' B';
    const unit = bytes >= 1024 * 1024 ? 'MB' : 'KB';
    const divisor = unit === 'MB' ? 1024 * 1024 : 1024;
    return n(bytes / divisor, { maximumFractionDigits: 1 }) + ' ' + unit;
}

function selectFiles(event) {
    const input = event.target;
    const files = Array.from(input.files);
    input.value = '';
    if (loading.value || !files.length) return;
    selectionError.value = pendingCount.value + files.length > maxBooks.value;
    if (selectionError.value) return;

    if (!pendingCount.value) queue.value = [];
    queue.value.push(...files.map(file => ({
        id: nextEntryId++,
        file,
        status: 'pending',
        progress: null,
        error: '',
        bookId: null,
    })));
}

function removeFile(id) {
    queue.value = queue.value.filter(entry => entry.id !== id);
    selectionError.value = false;
    selectButton.value?.$el.focus();
}

function generateUploadId() {
    if (typeof crypto !== 'undefined' && crypto.randomUUID) {
        return crypto.randomUUID().replace(/-/g, '');
    }
    return Date.now().toString(36) + Math.random().toString(36).slice(2);
}

function uploadWhole(file) {
    const data = new FormData();
    data.append('ebook', file, encodeURIComponent(file.name || 'upload.bin'));
    return $backend('/book/upload', { method: 'POST', body: data });
}

async function uploadInChunks(entry, chunkSize) {
    const file = entry.file;
    const uploadId = generateUploadId();
    const totalChunks = Math.ceil(file.size / chunkSize);
    entry.progress = 0;

    for (let index = 0; index < totalChunks; index++) {
        const start = index * chunkSize;
        const end = Math.min(start + chunkSize, file.size);
        const data = new FormData();
        data.append('chunk', file.slice(start, end));
        data.append('upload_id', uploadId);
        data.append('chunk_index', index);
        data.append('total_chunks', totalChunks);

        const rsp = await $backend('/book/upload/chunk', { method: 'POST', body: data });
        if (rsp.err !== 'ok') return rsp;
        entry.progress = Math.floor((end / file.size) * 100);
    }

    entry.status = 'merging';
    const data = new FormData();
    data.append('upload_id', uploadId);
    data.append('filename', encodeURIComponent(file.name || 'upload.bin'));
    data.append('total_chunks', totalChunks);
    return $backend('/book/upload/complete', { method: 'POST', body: data });
}

async function uploadQueue() {
    if (loading.value || !pendingCount.value) return;
    selectionError.value = pendingCount.value > maxBooks.value;
    if (selectionError.value) return;

    loading.value = true;
    const {
        chunk_enabled: chunkEnabled = true,
        chunk_threshold: chunkThreshold = 8 * 1024 * 1024,
        chunk_size: chunkSize = 4 * 1024 * 1024,
    } = uploadSettings.value ?? {};

    try {
        for (const entry of queue.value) {
            entry.status = 'uploading';
            try {
                const rsp = chunkEnabled && entry.file.size > chunkThreshold
                    ? await uploadInChunks(entry, chunkSize)
                    : await uploadWhole(entry.file);
                if (rsp.err === 'ok' || rsp.err === 'samebook') {
                    entry.status = rsp.err === 'ok' ? 'success' : 'existing';
                    entry.progress = 100;
                    entry.bookId = rsp.book_id;
                    if (rsp.err === 'samebook') entry.error = rsp.msg || '';
                } else {
                    entry.status = 'failed';
                    entry.error = rsp.msg || t('messages.uploadFileError');
                }
            } catch {
                entry.status = 'failed';
                entry.error = t('messages.uploadFileError');
            }
        }
    } finally {
        loading.value = false;
    }

    const [entry] = queue.value;
    if (queue.value.length === 1 && entry.bookId && dialog.value) {
        const path = '/book/' + entry.bookId;
        dialog.value = false;
        if (entry.status === 'success') {
            $alert('success', t('messages.uploadSuccess'), path);
        } else {
            $alert('error', entry.error || t('messages.uploadStatus.existing'), path);
        }
        router.push(path);
    }
}
</script>

<style scoped>
.upload-btn {
    position: fixed;
    bottom: 16px;
    right: 16px;
    z-index: 100;
}

.upload-list {
    list-style: none;
    padding: 0;
}

.upload-row {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    border-bottom: thin solid rgba(var(--v-border-color), var(--v-border-opacity));
    padding: 12px 0;
}

.upload-file {
    flex: 1;
    min-width: 0;
    overflow-wrap: anywhere;
}

@media (prefers-reduced-motion: reduce) {
    .upload-progress :deep(.v-progress-linear__indeterminate > *) {
        animation: none;
    }
}
</style>
