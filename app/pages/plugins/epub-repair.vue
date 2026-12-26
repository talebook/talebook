<template>
    <v-card class="booktool">
        <v-card-title class="d-flex align-center flex-wrap ga-2 px-4 pt-4">
            <v-btn icon="mdi-arrow-left" variant="text" :aria-label="t('common.back')" @click="router.back()" />
            <div>
                <h1 class="text-h6">{{ t('bookTools.epubRepair.title') }}</h1>
                <div class="text-body-2 text-medium-emphasis font-weight-regular">{{ t('bookTools.epubRepair.description') }}</div>
            </div>
        </v-card-title>
        <v-card-text>
            <v-alert v-if="!isAdmin" type="warning" variant="tonal" density="compact" class="mb-4">
                {{ t('bookTools.epubRepair.adminOnly') }}
            </v-alert>
            <template v-else>
                <v-alert type="info" variant="tonal" density="compact" class="mb-4">{{ t('bookTools.epubRepair.readOnly') }}</v-alert>
                <v-alert v-if="optionsError" type="error" variant="tonal" density="compact" class="mb-4">{{ optionsError }}</v-alert>

                <section aria-labelledby="epub-repair-single-title">
                    <h2 id="epub-repair-single-title" class="text-subtitle-1 mb-3">{{ t('bookTools.epubRepair.singleTitle') }}</h2>
                    <v-autocomplete
                        v-model="bookId"
                        :items="bookOptions"
                        item-title="label"
                        item-value="id"
                        :label="t('bookTools.common.bookSelect')"
                        :hint="selectedBook ? t('bookTools.common.bookHint', { formats: (selectedBook.formats || []).join(', ') }) : t('bookTools.common.bookSearchHint')"
                        persistent-hint
                        variant="outlined"
                        density="compact"
                        clearable
                        :loading="booksLoading"
                        :no-data-text="bookQuery ? t('bookTools.common.noBooks') : t('bookTools.common.typeToSearch')"
                        @update:search="onBookSearch"
                    />

                    <div class="d-flex flex-wrap align-center ga-4 mt-3">
                        <v-switch
                            v-model="singleForceReconvert"
                            :label="t('bookTools.epubRepair.forceReconvert')"
                            :disabled="!options.force_reconvert_available"
                            density="compact"
                            hide-details
                            color="warning"
                        />
                        <span v-if="!options.force_reconvert_available" class="text-caption text-medium-emphasis">
                            {{ t('bookTools.epubRepair.forceReconvertUnavailable') }}
                        </span>
                    </div>
                    <div class="text-caption text-medium-emphasis mt-1">{{ t('bookTools.epubRepair.forceReconvertHint') }}</div>

                    <div class="d-flex flex-wrap ga-3 mt-4">
                        <v-btn color="primary" variant="tonal" :loading="singleBusy === 'detect'" :disabled="!bookId" @click="doPreview">
                            {{ t('bookTools.epubRepair.detectAction') }}
                        </v-btn>
                        <v-btn color="primary" variant="flat" :loading="singleBusy === 'repair'" :disabled="!bookId" @click="doRepair">
                            {{ t('bookTools.epubRepair.repairSingleAction') }}
                        </v-btn>
                    </div>

                    <div v-if="report" class="mt-4">
                        <v-card variant="outlined" density="compact">
                            <v-card-text>
                                <div class="d-flex flex-wrap align-center ga-2 mb-2">
                                    <strong>{{ t('bookTools.epubRepair.singleReportTitle') }}</strong>
                                    <v-chip
                                        size="small"
                                        :color="report.rejected ? 'error' : report.issues && report.issues.length ? 'warning' : 'success'"
                                    >
                                        <template v-if="report.rejected">{{ t('bookTools.epubRepair.reportRejectedTag') }}</template>
                                        <template v-else-if="report.issues && report.issues.length">
                                            {{ t('bookTools.epubRepair.reportStatusIssues', { count: report.issues.length }) }}
                                        </template>
                                        <template v-else>{{ t('bookTools.epubRepair.reportStatusClean') }}</template>
                                    </v-chip>
                                    <v-chip v-if="report.needs_reconvert" size="small" color="error" variant="tonal">
                                        {{ t('bookTools.epubRepair.reportNeedsReconvert') }}
                                    </v-chip>
                                    <v-chip v-if="report.can_repair && !report.rejected && !report.repaired" size="small" color="primary" variant="tonal">
                                        {{ t('bookTools.epubRepair.reportCanRepair') }}
                                    </v-chip>
                                </div>
                                <div class="text-body-2 mb-1">
                                    {{ t('bookTools.epubRepair.reportTitleLabel', { title: report.metadata?.title || '-' }) }}
                                    · {{ t('bookTools.epubRepair.reportAuthorLabel', { authors: (report.metadata?.authors || []).join(', ') || '-' }) }}
                                </div>
                                <v-alert v-if="report.rejected" type="error" variant="tonal" density="compact" class="mt-2">
                                    {{ report.message }}
                                </v-alert>
                                <div v-else-if="report.counts" class="d-flex flex-wrap ga-2 mt-2">
                                    <v-chip v-for="item in countItems" :key="item.key" size="small" variant="tonal">{{ item.label }}</v-chip>
                                </div>
                                <div v-if="report.issues && report.issues.length" class="mt-3">
                                    <div class="text-caption text-medium-emphasis mb-1">{{ t('bookTools.epubRepair.issuesListTitle') }}</div>
                                    <div class="booktool-issues pa-2 rounded border text-body-2">
                                        <div v-for="(issue, index) in report.issues" :key="index" class="py-1">
                                            <span class="text-medium-emphasis">{{ issue.path || '-' }}：</span>{{ issue.message }}
                                        </div>
                                    </div>
                                </div>
                                <div v-if="report.repaired" class="mt-3 text-body-2">
                                    <div>{{ statsSummary }}</div>
                                    <div v-if="report.reconverted" class="mt-1">{{ t('bookTools.epubRepair.reconvertedNote') }}</div>
                                </div>
                                <div class="text-caption text-medium-emphasis mt-3">{{ t('bookTools.epubRepair.metadataPreserved') }}</div>
                            </v-card-text>
                        </v-card>
                    </div>

                    <v-divider class="my-4" />

                    <v-radio-group v-model="outputMode" inline density="compact" hide-details>
                        <v-radio value="new" :label="t('bookTools.common.newBook')" />
                        <v-radio value="overwrite" :label="t('bookTools.common.overwrite')" />
                    </v-radio-group>
                    <div class="text-caption text-medium-emphasis mt-1">{{ t('bookTools.epubRepair.backupHint') }}</div>

                    <v-alert v-if="singleError" type="error" variant="tonal" closable class="mt-4" @click:close="singleError = ''">{{ singleError }}</v-alert>
                    <v-alert v-if="singleSuccess" type="success" variant="tonal" closable class="mt-4" @click:close="singleSuccess = ''">{{ singleSuccess }}</v-alert>
                </section>

                <v-divider class="my-6" />

                <section aria-labelledby="epub-repair-batch-title">
                    <h2 id="epub-repair-batch-title" class="text-subtitle-1 mb-1">{{ t('bookTools.epubRepair.batchTitle') }}</h2>
                    <div class="text-body-2 text-medium-emphasis mb-3">{{ t('bookTools.epubRepair.batchDescription') }}</div>

                    <div class="d-flex flex-wrap ga-3">
                        <v-select
                            v-model="batchMode"
                            :items="modeItems"
                            item-title="title"
                            item-value="value"
                            :label="t('bookTools.epubRepair.mode')"
                            variant="outlined"
                            density="compact"
                            class="booktool-field"
                            hide-details
                        />
                        <v-select
                            v-model="batchSaveMode"
                            :items="saveModeItems"
                            item-title="title"
                            item-value="value"
                            :label="t('bookTools.epubRepair.batchSaveMode')"
                            variant="outlined"
                            density="compact"
                            class="booktool-field"
                            hide-details
                            :disabled="batchMode !== 'repair'"
                        />
                        <v-select
                            v-model="batchScope"
                            :items="scopeItems"
                            item-title="title"
                            item-value="value"
                            :label="t('bookTools.epubRepair.scope')"
                            variant="outlined"
                            density="compact"
                            class="booktool-field"
                            hide-details
                        />
                    </div>
                    <v-text-field
                        v-if="batchScope === 'ids'"
                        v-model="batchIdsText"
                        :label="t('bookTools.epubRepair.idsLabel')"
                        :hint="t('bookTools.epubRepair.idsHint')"
                        persistent-hint
                        variant="outlined"
                        density="compact"
                        class="mt-3"
                    />
                    <div class="d-flex flex-wrap align-center ga-4 mt-3">
                        <v-switch
                            v-model="batchForceReconvert"
                            :label="t('bookTools.epubRepair.forceReconvert')"
                            :disabled="!options.force_reconvert_available || batchMode !== 'repair'"
                            density="compact"
                            hide-details
                            color="warning"
                        />
                    </div>

                    <div class="d-flex flex-wrap ga-3 mt-4">
                        <v-btn
                            color="primary"
                            variant="flat"
                            :loading="batchBusy"
                            :disabled="batchBusy || batchStatus.is_running"
                            @click="startBatch('repair')"
                        >
                            {{ t('bookTools.epubRepair.repairAction') }}
                        </v-btn>
                        <v-btn
                            color="primary"
                            variant="tonal"
                            :loading="batchBusy"
                            :disabled="batchBusy || batchStatus.is_running"
                            @click="startBatch('detect')"
                        >
                            {{ t('bookTools.epubRepair.detectAction') }}
                        </v-btn>
                        <v-btn
                            v-if="batchStatus.is_running"
                            color="error"
                            variant="outlined"
                            :loading="cancelBusy"
                            @click="cancelBatch"
                        >
                            {{ t('bookTools.epubRepair.cancelTask') }}
                        </v-btn>
                    </div>

                    <v-alert v-if="batchError" type="error" variant="tonal" closable class="mt-4" @click:close="batchError = ''">{{ batchError }}</v-alert>
                    <v-alert v-if="batchNotice" type="success" variant="tonal" closable class="mt-4" @click:close="batchNotice = ''">{{ batchNotice }}</v-alert>

                    <v-card variant="outlined" density="compact" class="mt-4">
                        <v-card-text>
                            <div class="d-flex flex-wrap align-center ga-2 mb-2">
                                <strong>{{ t('bookTools.epubRepair.statusTitle') }}</strong>
                                <v-chip size="small" :color="statusColor">{{ statusLabel }}</v-chip>
                                <span v-if="batchStatus.task_id" class="text-caption text-medium-emphasis">#{{ batchStatus.task_id }}</span>
                            </div>
                            <template v-if="batchStatus.is_running || batchStatus.checked || batchStatus.total">
                                <v-progress-linear
                                    :model-value="progressPercent"
                                    color="primary"
                                    height="8"
                                    rounded
                                    class="mb-2"
                                />
                                <div class="text-body-2 mb-2">
                                    {{ t('bookTools.epubRepair.progress', { done: batchStatus.checked || 0, total: batchStatus.total || 0 }) }}
                                </div>
                                <div class="text-body-2">
                                    {{ batchMode === 'detect' ? detectSummary : repairSummary }}
                                </div>
                                <div class="text-body-2 mt-1">{{ t('bookTools.epubRepair.issuesFound', { count: batchStatus.issues || 0 }) }}</div>
                                <div v-if="batchStatus.last_message" class="text-body-2 text-medium-emphasis mt-2">{{ batchStatus.last_message }}</div>
                                <div v-if="(batchStatus.new_book_ids || []).length" class="text-body-2 mt-2">
                                    {{ t('bookTools.epubRepair.newBooksTitle', { ids: batchStatus.new_book_ids.join(', ') }) }}
                                </div>
                                <div v-if="(batchStatus.backups || []).length" class="mt-3">
                                    <div class="text-caption text-medium-emphasis mb-1">{{ t('bookTools.epubRepair.backupsTitle') }}</div>
                                    <div v-for="item in batchStatus.backups" :key="item.book_id" class="text-body-2">
                                        {{ t('bookTools.epubRepair.backupItem', { id: item.book_id, path: item.backup_path }) }}
                                    </div>
                                </div>
                                <div v-if="(batchStatus.errors || []).length" class="mt-3">
                                    <div class="text-caption text-medium-emphasis mb-1">{{ t('bookTools.epubRepair.errorsTitle') }}</div>
                                    <div v-for="item in batchStatus.errors" :key="item.book_id + ':' + item.code" class="text-body-2">
                                        {{ t('bookTools.epubRepair.errorItem', { id: item.book_id, message: item.error || item.code }) }}
                                    </div>
                                </div>
                            </template>
                            <div v-else class="text-body-2 text-medium-emphasis">{{ t('bookTools.epubRepair.notRunning') }}</div>
                        </v-card-text>
                    </v-card>
                </section>
            </template>
        </v-card-text>
    </v-card>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useMainStore } from '@/stores/main';
import { bookToolUrl, confirmDestructiveBookWrite } from '@/utils/book-tools';
import { useBookToolSelection } from '@/composables/useBookToolSelection';
import { useBookToolPreview } from '@/composables/useBookToolPreview';

const { t } = useI18n();
const { $backend } = useNuxtApp();
const router = useRouter();
const store = useMainStore();
store.setNavbar(true);

const isAdmin = computed(() => Boolean(store.user?.is_admin));
const { bookId, bookOptions, bookQuery, booksLoading, selectedBook, onBookSearch } = useBookToolSelection({ formats: ['EPUB'] });
const PLUGIN_KEY = 'talebook.tool.epub-repair';
const { requestPreview, resetVerification } = useBookToolPreview(PLUGIN_KEY, bookId);

const options = ref({ force_reconvert_available: false });
const optionsError = ref('');
const singleForceReconvert = ref(false);
const outputMode = ref('new');
const singleBusy = ref('');
const singleError = ref('');
const singleSuccess = ref('');
const report = ref(null);

const batchMode = ref('repair');
const batchSaveMode = ref('new');
const batchScope = ref('all');
const batchIdsText = ref('');
const batchForceReconvert = ref(false);
const batchBusy = ref(false);
const batchError = ref('');
const batchNotice = ref('');
const cancelBusy = ref(false);
const batchStatus = ref({ is_running: false, checked: 0, total: 0, task_id: null });
let pollTimer = null;
let disposed = false;

const modeItems = computed(() => [
    { title: t('bookTools.epubRepair.modeDetect'), value: 'detect' },
    { title: t('bookTools.epubRepair.modeRepair'), value: 'repair' },
]);
const saveModeItems = computed(() => [
    { title: t('bookTools.epubRepair.saveModeNew'), value: 'new' },
    { title: t('bookTools.epubRepair.saveModeOverwrite'), value: 'overwrite' },
]);
const scopeItems = computed(() => [
    { title: t('bookTools.epubRepair.scopeAll'), value: 'all' },
    { title: t('bookTools.epubRepair.scopeIds'), value: 'ids' },
]);

const countItems = computed(() => {
    const counts = report.value?.counts || {};
    const entries = [
        ['broken_toc_links', 'issueBrokenToc'],
        ['missing_manifest_entries', 'issueMissingManifest'],
        ['missing_resources', 'issueMissingResource'],
        ['unreferenced_resources', 'issueUnreferenced'],
        ['junk_files', 'issueJunk'],
        ['non_utf8_files', 'issueEncoding'],
        ['total_issues', 'issueTotal'],
    ];
    return entries
        .filter(([key]) => Number(counts[key]) > 0 || key === 'total_issues')
        .map(([key, label]) => ({
            key,
            label: t(`bookTools.epubRepair.${label}`, { count: Number(counts[key]) || 0 }),
        }));
});

const statsSummary = computed(() => {
    const stats = report.value?.stats || {};
    return t('bookTools.epubRepair.statsRepairResult', {
        encoding: stats.converted_encoding || 0,
        added: stats.added_manifest || 0,
        toc: stats.fixed_toc || 0,
        unreferenced: stats.removed_unreferenced || 0,
        junk: stats.removed_junk || 0,
        removed: stats.removed_manifest || 0,
    });
});

const progressPercent = computed(() => {
    if (batchStatus.value.task?.progress !== undefined && batchStatus.value.task?.progress !== null) {
        return Number(batchStatus.value.task.progress) || 0;
    }
    const total = Number(batchStatus.value.total) || 0;
    if (!total) return 0;
    return Math.round((Number(batchStatus.value.checked) || 0) * 100 / total);
});
const statusLabel = computed(() => {
    if (batchStatus.value.is_running) return t('bookTools.epubRepair.running');
    const status = batchStatus.value.task?.status;
    if (status === 'cancelled') return t('bookTools.epubRepair.cancelled');
    if (status === 'failed') return t('bookTools.epubRepair.failed');
    if (status === 'completed') return t('bookTools.epubRepair.completed');
    return t('bookTools.epubRepair.notRunning');
});
const statusColor = computed(() => {
    if (batchStatus.value.is_running) return 'primary';
    const status = batchStatus.value.task?.status;
    if (status === 'completed') return 'success';
    if (status === 'cancelled' || status === 'failed') return 'warning';
    return 'default';
});
const detectSummary = computed(() => t('bookTools.epubRepair.statsDetect', {
    detected: batchStatus.value.detected || 0,
    clean: batchStatus.value.clean || 0,
    skipped: batchStatus.value.skipped || 0,
    rejected: batchStatus.value.rejected || 0,
    failed: batchStatus.value.failed || 0,
}));
const repairSummary = computed(() => t('bookTools.epubRepair.statsRepair', {
    repaired: batchStatus.value.repaired || 0,
    clean: batchStatus.value.clean || 0,
    skipped: batchStatus.value.skipped || 0,
    rejected: batchStatus.value.rejected || 0,
    failed: batchStatus.value.failed || 0,
}));

watch(bookId, () => {
    resetVerification();
    report.value = null;
    singleError.value = '';
    singleSuccess.value = '';
});

function parseBatchIds() {
    if (batchScope.value !== 'ids') return null;
    const parts = batchIdsText.value.split(/[,，\s]+/).map(item => item.trim()).filter(Boolean);
    if (!parts.length) return [];
    const ids = [];
    for (const part of parts) {
        if (!/^[1-9]\d*$/.test(part)) return null;
        const value = Number(part);
        if (!Number.isSafeInteger(value) || ids.includes(value)) continue;
        ids.push(value);
    }
    return ids;
}

async function loadOptions() {
    try {
        const rsp = await $backend(bookToolUrl(PLUGIN_KEY, 'describe'), { method: 'POST', body: '{}' });
        if (rsp.err === 'ok') {
            options.value = rsp.options || {};
        } else {
            optionsError.value = rsp.msg || rsp.err;
        }
    } catch (e) {
        optionsError.value = String(e);
    }
}

async function doPreview() {
    singleError.value = '';
    singleSuccess.value = '';
    report.value = null;
    singleBusy.value = 'detect';
    try {
        const rsp = await requestPreview({ force_reconvert: false });
        if (rsp.err === 'ok') {
            report.value = rsp;
        } else {
            singleError.value = rsp.msg || rsp.err;
        }
    } catch (e) {
        singleError.value = String(e);
    } finally {
        singleBusy.value = '';
    }
}

async function doRepair() {
    if (!confirmDestructiveBookWrite(
        outputMode.value === 'overwrite',
        t('bookTools.common.overwriteConfirm', { title: selectedBook.value?.title || '' }),
    )) return;
    if (singleForceReconvert.value && !window.confirm(t('bookTools.epubRepair.confirmForceReconvert'))) return;
    resetVerification();
    singleError.value = '';
    singleSuccess.value = '';
    singleBusy.value = 'repair';
    try {
        const rsp = await $backend(bookToolUrl(PLUGIN_KEY, 'run'), {
            method: 'POST',
            body: JSON.stringify({
                book_id: bookId.value,
                output_mode: outputMode.value,
                params: { force_reconvert: singleForceReconvert.value },
            }),
        });
        if (rsp.err === 'ok') {
            const result = { ...(rsp.report || {}), ...rsp };
            if (Array.isArray(rsp.issues_after)) {
                result.issues = rsp.issues_after;
                result.counts = rsp.post_check?.counts || { total_issues: rsp.issues_after.length };
            }
            report.value = result;
            if (rsp.output_mode === 'new') {
                singleSuccess.value = t('bookTools.epubRepair.successNew', { id: rsp.book_id });
            } else if (rsp.backup_path) {
                singleSuccess.value = t('bookTools.epubRepair.successOverwrite', { id: rsp.book_id, backup: rsp.backup_path });
            } else {
                singleSuccess.value = t('bookTools.epubRepair.successOverwriteNoBackup', { id: rsp.book_id });
            }
        } else {
            singleError.value = rsp.msg || rsp.err;
        }
    } catch (e) {
        singleError.value = String(e);
    } finally {
        singleBusy.value = '';
    }
}

function applyStatus(status) {
    batchStatus.value = status || { is_running: false, checked: 0, total: 0, task_id: null };
}

async function refreshStatus() {
    const rsp = await $backend('/admin/book/epub-repair');
    if (rsp.err === 'ok') applyStatus(rsp.status);
    else batchError.value = rsp.msg || rsp.err;
    return rsp;
}

function schedulePoll() {
    if (disposed) return;
    if (pollTimer) clearTimeout(pollTimer);
    if (!batchStatus.value.is_running) return;
    pollTimer = setTimeout(async () => {
        pollTimer = null;
        try {
            await refreshStatus();
        } catch (e) {
            batchError.value = String(e);
        }
        if (batchStatus.value.is_running) schedulePoll();
        else if (batchStatus.value.last_message) batchNotice.value = batchStatus.value.last_message;
    }, 1500);
}

async function startBatch(forcedMode = null) {
    batchError.value = '';
    batchNotice.value = '';
    const mode = forcedMode || batchMode.value;
    if (forcedMode) batchMode.value = forcedMode;
    const ids = parseBatchIds();
    if (ids === null || (batchScope.value === 'ids' && ids.length === 0)) {
        batchError.value = t('bookTools.epubRepair.idsInvalid');
        return;
    }
    const saveMode = mode === 'detect' ? 'new' : batchSaveMode.value;
    const forceReconvert = mode === 'repair' && batchForceReconvert.value;
    if (mode === 'repair') {
        const message = saveMode === 'overwrite'
            ? t('bookTools.epubRepair.confirmBatchOverwrite', { count: ids ? ids.length : t('bookTools.epubRepair.allCount') })
            : t('bookTools.epubRepair.confirmBatchRepair');
        if (!window.confirm(message)) return;
        if (forceReconvert && !window.confirm(t('bookTools.epubRepair.confirmForceReconvert'))) return;
    }
    batchBusy.value = true;
    try {
        const payload = {
            mode,
            save_mode: saveMode,
            force_reconvert: forceReconvert,
            idlist: ids || undefined,
        };
        const rsp = await $backend('/admin/book/epub-repair', { method: 'POST', body: JSON.stringify(payload) });
        if (rsp.err === 'ok') {
            batchNotice.value = rsp.msg || t('bookTools.epubRepair.startRequested');
            applyStatus(rsp.status || { is_running: true, mode, save_mode: saveMode, force_reconvert: forceReconvert, task_id: rsp.task_id });
            schedulePoll();
        } else {
            batchError.value = rsp.msg || rsp.err;
        }
    } catch (e) {
        batchError.value = `${t('bookTools.epubRepair.startFailed')}：${String(e)}`;
    } finally {
        batchBusy.value = false;
    }
}

async function cancelBatch() {
    if (!window.confirm(t('bookTools.epubRepair.cancelConfirm'))) return;
    cancelBusy.value = true;
    batchError.value = '';
    try {
        const rsp = await $backend('/admin/book/epub-repair/cancel', {
            method: 'POST',
            body: JSON.stringify({ task_id: batchStatus.value.task_id }),
        });
        if (rsp.err === 'ok') {
            batchNotice.value = rsp.msg || t('bookTools.epubRepair.cancelRequested');
            await refreshStatus();
        } else {
            batchError.value = rsp.msg || rsp.err;
        }
    } catch (e) {
        batchError.value = String(e);
    } finally {
        cancelBusy.value = false;
    }
}

onMounted(async () => {
    if (!isAdmin.value) return;
    await Promise.allSettled([loadOptions(), refreshStatus().then(() => {
        if (batchStatus.value.is_running) schedulePoll();
    })]);
});

watch(isAdmin, async value => {
    if (!value || !isAdmin.value) return;
    await loadOptions();
    try {
        await refreshStatus();
        if (batchStatus.value.is_running) schedulePoll();
    } catch { /* 已由 refreshStatus 记录 */ }
    if (optionsError.value) batchError.value = optionsError.value;
});

onBeforeUnmount(() => {
    disposed = true;
    if (pollTimer) clearTimeout(pollTimer);
});

useHead(() => ({ title: t('bookTools.epubRepair.title') }));
</script>

<style scoped>
.booktool-issues {
    max-height: 260px;
    overflow: auto;
    overflow-wrap: anywhere;
}
</style>
