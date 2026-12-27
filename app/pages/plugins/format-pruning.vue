<template>
    <v-card class="booktool">
        <v-card-title class="d-flex align-center flex-wrap ga-2 px-4 pt-4">
            <v-btn icon="mdi-arrow-left" variant="text" :aria-label="t('common.back')" @click="router.back()" />
            <div>
                <h1 class="text-h6">{{ t('bookTools.formatPruning.title') }}</h1>
                <div class="text-body-2 text-medium-emphasis font-weight-regular">{{ t('bookTools.formatPruning.description') }}</div>
            </div>
        </v-card-title>
        <v-card-text>
            <v-alert v-if="!isAdmin" type="warning" variant="tonal" density="compact" class="mb-4">
                {{ t('bookTools.formatPruning.adminOnly') }}
            </v-alert>
            <template v-else>
                <v-alert type="warning" variant="tonal" density="compact" class="mb-4">{{ t('bookTools.formatPruning.warning') }}</v-alert>

                <div class="text-subtitle-2 mb-2">{{ t('bookTools.formatPruning.groupsLabel') }}</div>
                <div class="d-flex flex-wrap ga-2 mb-2">
                    <v-checkbox
                        v-for="group in groups"
                        :key="group.key"
                        v-model="selected"
                        :value="group.key"
                        :label="group.label"
                        :hint="group.formats.join(', ')"
                        persistent-hint
                        density="compact"
                        class="pruning-group"
                    />
                </div>
                <div class="text-caption text-medium-emphasis mb-3">{{ t('bookTools.formatPruning.selectedCount', { count: selected.length }) }}</div>
                <v-alert v-if="allSelected" type="error" variant="tonal" density="compact" class="mb-3">{{ t('bookTools.formatPruning.allSelected') }}</v-alert>
                <v-alert v-else-if="!selected.length" type="info" variant="tonal" density="compact" class="mb-3">{{ t('bookTools.formatPruning.groupsEmpty') }}</v-alert>

                <div class="d-flex flex-wrap ga-3">
                    <v-btn
                        color="primary"
                        variant="tonal"
                        :loading="submitting === 'check'"
                        :disabled="!canSubmit || running"
                        @click="startTask(true)"
                    >
                        {{ t('bookTools.formatPruning.checkAction') }}
                    </v-btn>
                    <v-btn
                        color="error"
                        :loading="submitting === 'clean'"
                        :disabled="!canSubmit || running"
                        @click="startTask(false)"
                    >
                        {{ t('bookTools.formatPruning.cleanAction') }}
                    </v-btn>
                    <v-btn v-if="running" variant="outlined" :loading="cancelling" @click="cancelTask">{{ t('bookTools.formatPruning.cancel') }}</v-btn>
                    <v-btn variant="text" :loading="loading" @click="loadStatus">{{ t('bookTools.formatPruning.refresh') }}</v-btn>
                </div>

                <v-alert v-if="error" type="error" variant="tonal" closable class="mt-4" @click:close="error = ''">{{ error }}</v-alert>
                <v-alert v-if="success" type="success" variant="tonal" closable class="mt-4" @click:close="success = ''">{{ success }}</v-alert>

                <v-card v-if="hasStatus" variant="outlined" density="compact" class="mt-4">
                    <v-card-title class="text-subtitle-1 d-flex flex-wrap align-center ga-2">
                        {{ t('bookTools.formatPruning.statsTitle') }}
                        <v-chip v-if="running" size="small" color="primary" variant="tonal">{{ t('bookTools.formatPruning.running') }}</v-chip>
                    </v-card-title>
                    <v-card-text>
                        <div class="d-flex align-center ga-2 mb-3">
                            <v-progress-linear :model-value="progress" color="primary" height="8" rounded />
                            <span class="text-caption text-no-wrap">{{ t('bookTools.formatPruning.progress', { progress }) }}</span>
                        </div>
                        <div class="d-flex flex-wrap ga-2 mb-3">
                            <v-chip size="small" variant="tonal">{{ t('bookTools.formatPruning.statChecked') }}: {{ status.checked }} / {{ status.total }}</v-chip>
                            <v-chip size="small" color="success" variant="tonal">{{ t('bookTools.formatPruning.statCleaned') }}: {{ status.cleaned }}</v-chip>
                            <v-chip size="small" color="success" variant="tonal">{{ t('bookTools.formatPruning.statDeleted') }}: {{ status.deleted_formats }}</v-chip>
                            <v-chip size="small" color="warning" variant="tonal">{{ t('bookTools.formatPruning.statProtected') }}: {{ status.protected }}</v-chip>
                            <v-chip size="small" variant="tonal">{{ t('bookTools.formatPruning.statSkipped') }}: {{ status.skipped }}</v-chip>
                            <v-chip size="small" :color="status.failed ? 'error' : 'default'" variant="tonal">{{ t('bookTools.formatPruning.statFailed') }}: {{ status.failed }}</v-chip>
                        </div>
                        <div v-if="resultText" class="text-body-2 mb-2">{{ resultText }}</div>
                        <div v-if="status.errors && status.errors.length" class="mt-3">
                            <div class="text-subtitle-2 mb-1">{{ t('bookTools.formatPruning.errorsTitle') }}</div>
                            <div v-for="item in status.errors" :key="item.book_id" class="text-body-2 text-error">
                                {{ t('bookTools.formatPruning.errorItem', { id: item.book_id, error: item.error }) }}
                            </div>
                        </div>
                    </v-card-text>
                </v-card>
            </template>
        </v-card-text>
    </v-card>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useMainStore } from '@/stores/main';

const API_URL = '/admin/book/format-pruning';
const CANCEL_URL = '/admin/book/format-pruning/cancel';

const { t } = useI18n();
const { $backend } = useNuxtApp();
const router = useRouter();
const store = useMainStore();
store.setNavbar(true);

const isAdmin = computed(() => Boolean(store.user?.is_admin));

const groups = ref([]);
const selected = ref([]);
const status = ref({
    is_running: false,
    task_id: null,
    dry_run: false,
    groups: [],
    total: 0,
    checked: 0,
    cleaned: 0,
    deleted_formats: 0,
    protected: 0,
    skipped: 0,
    failed: 0,
    errors: [],
    last_message: '',
    task: null,
});
const loading = ref(false);
const submitting = ref('');
const cancelling = ref(false);
const error = ref('');
const success = ref('');
let timer = null;
let disposed = false;

const running = computed(() => Boolean(status.value.is_running));
const allSelected = computed(() => groups.value.length > 0 && selected.value.length === groups.value.length);
const canSubmit = computed(() => selected.value.length > 0 && !allSelected.value);
const hasStatus = computed(() => Boolean(
    running.value
    || status.value.task_id
    || status.value.checked
    || status.value.last_message
    || (status.value.errors && status.value.errors.length),
));
const progress = computed(() => {
    const task = status.value.task;
    if (!running.value && task && task.status === 'completed') return 100;
    if (task && typeof task.progress === 'number') return task.progress;
    const total = status.value.total || 0;
    return total ? Math.min(100, Math.round((status.value.checked * 100) / total)) : 0;
});
const resultText = computed(() => {
    const current = status.value;
    if (running.value || !current.last_message) return '';
    if (current.task && current.task.status === 'cancelled') {
        return t('bookTools.formatPruning.taskCancelled', { checked: current.checked });
    }
    if (current.task && current.task.status === 'failed') {
        return t('bookTools.formatPruning.taskFailed', { error: current.task.error_message || '' });
    }
    if (!current.cleaned && !current.protected && !current.failed && !current.skipped) return current.last_message;
    if (current.dry_run) {
        return t('bookTools.formatPruning.resultCheck', {
            cleaned: current.cleaned,
            deleted: current.deleted_formats,
            protected: current.protected,
        });
    }
    return t('bookTools.formatPruning.resultClean', {
        cleaned: current.cleaned,
        deleted: current.deleted_formats,
        protected: current.protected,
    });
});

function applyStatus(next) {
    if (!next) return;
    status.value = { ...status.value, ...next };
    const known = new Set(groups.value.map(group => group.key));
    selected.value = selected.value.filter(key => known.has(key));
}

async function loadStatus() {
    loading.value = true;
    try {
        const rsp = await $backend(API_URL);
        if (rsp.err === 'ok') {
            if (Array.isArray(rsp.groups)) groups.value = rsp.groups;
            applyStatus(rsp.status);
        } else {
            error.value = rsp.msg || rsp.err;
        }
    } catch (err) {
        error.value = String(err);
    } finally {
        loading.value = false;
    }
}

function schedulePoll() {
    if (disposed) return;
    if (timer) clearTimeout(timer);
    if (running.value) timer = setTimeout(poll, 1500);
}

async function poll() {
    await loadStatus();
    schedulePoll();
}

async function startTask(dryRun) {
    if (!canSubmit.value) return;
    const confirmText = dryRun
        ? t('bookTools.formatPruning.checkConfirm')
        : t('bookTools.formatPruning.cleanConfirm');
    if (!window.confirm(confirmText)) return;
    error.value = '';
    success.value = '';
    submitting.value = dryRun ? 'check' : 'clean';
    try {
        const rsp = await $backend(API_URL, {
            method: 'POST',
            body: JSON.stringify({ groups: selected.value, dry_run: dryRun }),
        });
        if (rsp.err === 'ok') {
            success.value = t(dryRun
                ? 'bookTools.formatPruning.startCheckSuccess'
                : 'bookTools.formatPruning.startCleanSuccess');
            applyStatus(rsp.status);
            schedulePoll();
        } else {
            error.value = rsp.msg || rsp.err;
        }
    } catch (err) {
        error.value = String(err);
    } finally {
        submitting.value = '';
    }
}

async function cancelTask() {
    cancelling.value = true;
    error.value = '';
    try {
        const body = status.value.task_id ? { task_id: status.value.task_id } : {};
        const rsp = await $backend(CANCEL_URL, { method: 'POST', body: JSON.stringify(body) });
        if (rsp.err === 'ok') {
            success.value = t('bookTools.formatPruning.cancelRequested');
            await loadStatus();
        } else {
            error.value = rsp.msg || rsp.err;
        }
    } catch (err) {
        error.value = String(err);
    } finally {
        cancelling.value = false;
    }
}

onMounted(async () => {
    if (!isAdmin.value) return;
    await loadStatus();
    schedulePoll();
});

watch(isAdmin, async value => {
    if (!value) return;
    await loadStatus();
    schedulePoll();
});

onUnmounted(() => {
    disposed = true;
    if (timer) clearTimeout(timer);
});

useHead(() => ({ title: t('bookTools.formatPruning.title') }));
</script>
