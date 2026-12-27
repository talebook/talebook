<template>
    <v-card class="legado-workbench">
        <v-card-title class="d-flex align-center flex-wrap ga-2 px-4 pt-4">
            <v-btn
                icon="mdi-arrow-left"
                variant="text"
                :aria-label="t('common.back')"
                to="/admin/plugins?tab=sources"
            />
            <div>
                <h1 class="text-h6">
                    {{ t('booksource.workbenchTitle') }}
                </h1>
                <div class="text-body-2 text-medium-emphasis font-weight-regular">
                    {{ t('booksource.workbenchDescription') }}
                </div>
            </div>
        </v-card-title>
        <v-divider class="mt-3 mb-2" />
        <v-alert
            type="info"
            variant="tonal"
            density="comfortable"
            class="mx-4 mb-2"
        >
            <div class="text-body-2">
                {{ $t('booksource.aboutIntro') }}
            </div>
            <div class="text-body-2 mt-1">
                {{ $t('booksource.aboutFormats') }}
            </div>
            <div class="text-caption text-medium-emphasis mt-1">
                {{ $t('booksource.aboutJsNote') }}
            </div>
            <div class="mt-2 d-flex flex-wrap ga-4">
                <a
                    href="https://github.com/gedoor/legado"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="text-primary text-decoration-none d-inline-flex align-center"
                >
                    <v-icon
                        size="small"
                        icon="mdi-github"
                        class="me-1"
                    />{{ $t('booksource.refLegado') }}
                </a>
                <a
                    href="https://github.com/gedoor/legado/wiki"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="text-primary text-decoration-none d-inline-flex align-center"
                >
                    <v-icon
                        size="small"
                        icon="mdi-book-open-variant"
                        class="me-1"
                    />{{ $t('booksource.refRules') }}
                </a>
            </div>
        </v-alert>

        <v-expansion-panels
            v-if="configFields.length || configurationLoading || configurationError"
            class="global-configuration mx-4 mb-2"
            variant="accordion"
        >
            <v-expansion-panel>
                <v-expansion-panel-title>
                    <div>
                        <div class="font-weight-medium">
                            {{ t('booksource.globalConfiguration') }}
                        </div>
                        <div class="text-caption text-medium-emphasis">
                            {{ t('booksource.globalConfigurationDescription') }}
                        </div>
                    </div>
                </v-expansion-panel-title>
                <v-expansion-panel-text>
                    <v-skeleton-loader
                        v-if="configurationLoading"
                        type="paragraph, actions"
                    />
                    <v-alert
                        v-else-if="configurationError"
                        type="error"
                        variant="tonal"
                        density="compact"
                    >
                        {{ t('booksource.globalConfigurationLoadError') }}
                    </v-alert>
                    <v-form
                        v-else
                        ref="configurationForm"
                        @submit.prevent="saveConfiguration"
                    >
                        <div class="global-configuration__grid">
                            <div
                                v-for="field in configFields"
                                :key="field.key"
                                class="global-configuration__field"
                            >
                                <v-checkbox
                                    v-if="field.schema.type === 'boolean'"
                                    v-model="configurationValues[field.key]"
                                    :label="configurationLabel(field.key)"
                                    hide-details
                                    density="compact"
                                />
                                <v-text-field
                                    v-else
                                    v-model.number="configurationValues[field.key]"
                                    :label="configurationLabel(field.key)"
                                    :min="field.schema.minimum"
                                    :max="field.schema.maximum"
                                    :rules="[value => configurationValueIsValid(field, value)
                                        || t('booksource.globalConfigurationRangeError', {
                                            min: field.schema.minimum,
                                            max: field.schema.maximum,
                                        })]"
                                    type="number"
                                    hide-details="auto"
                                    density="compact"
                                    variant="outlined"
                                />
                                <div class="global-configuration__hint text-caption text-medium-emphasis">
                                    {{ configurationHint(field.key) }}
                                </div>
                            </div>
                        </div>
                        <v-alert
                            v-if="configurationValues.private_network_protection === false"
                            type="warning"
                            variant="tonal"
                            density="compact"
                            class="private-network-warning mb-3"
                        >
                            {{ t('booksource.privateNetworkProtectionWarning') }}
                        </v-alert>
                        <v-btn
                            color="primary"
                            type="submit"
                            :loading="configurationSaving"
                            :disabled="configurationSaving"
                        >
                            {{ t('common.save') }}
                        </v-btn>
                    </v-form>
                </v-expansion-panel-text>
            </v-expansion-panel>
        </v-expansion-panels>

        <v-card-actions class="flex-wrap">
            <v-btn
                variant="outlined"
                color="primary"
                @click="load"
            >
                <v-icon start>
                    mdi-reload
                </v-icon>{{ $t('common.refresh') }}
            </v-btn>
            <v-btn
                variant="elevated"
                color="primary"
                @click="importDialog?.open()"
            >
                <v-icon start>
                    mdi-import
                </v-icon>{{ $t('booksource.import') }}
            </v-btn>
            <v-btn
                variant="outlined"
                color="primary"
                :disabled="exporting"
                @click="exportSources"
            >
                <v-progress-circular
                    v-if="exporting"
                    indeterminate
                    size="16"
                    width="2"
                    class="me-2"
                />
                <v-icon
                    v-else
                    start
                >
                    mdi-download
                </v-icon>{{ $t('booksource.export') }}
            </v-btn>
            <v-btn
                variant="outlined"
                color="warning"
                :disabled="checkingSources"
                @click="checkSourceValidity"
            >
                <v-progress-circular
                    v-if="checkingSources"
                    indeterminate
                    size="16"
                    width="2"
                    class="me-2"
                />
                <v-icon
                    v-else
                    start
                >
                    mdi-shield-check
                </v-icon>{{ $t('booksource.checkValidity') }}
            </v-btn>
            <v-spacer />
            <template v-if="items.length > 0">
                <span
                    class="text-caption text-medium-emphasis me-2"
                    aria-live="polite"
                >
                    {{ $t('booksource.selectedCount', { n: selected.length }) }}
                </span>
                <v-btn
                    ref="pageSelectButton"
                    size="small"
                    variant="text"
                    :disabled="!canChangeSelection"
                    @click="toggleSelectAll"
                >
                    {{ allSelected ? $t('booksource.clearPageSelection') : $t('booksource.selectPage') }}
                </v-btn>
                <v-btn
                    size="small"
                    variant="text"
                    color="primary"
                    :disabled="!canChangeSelection || selected.length === 0"
                    @click="batchEnable(true)"
                >
                    {{ $t('booksource.enable') }}
                </v-btn>
                <v-btn
                    size="small"
                    variant="text"
                    :disabled="!canChangeSelection || selected.length === 0"
                    @click="batchEnable(false)"
                >
                    {{ $t('booksource.disable') }}
                </v-btn>
                <v-btn
                    size="small"
                    variant="text"
                    color="error"
                    :disabled="!canChangeSelection || selected.length === 0"
                    @click="batchRemove"
                >
                    {{ $t('booksource.delete') }}
                </v-btn>
            </template>
        </v-card-actions>

        <v-card-text>
            <v-tabs
                v-model="sourceTab"
                density="compact"
                class="mb-3"
            >
                <v-tab value="available">
                    {{ $t('booksource.availableSources') }}
                </v-tab>
                <v-tab value="invalid">
                    {{ $t('booksource.invalidSources') }}
                </v-tab>
            </v-tabs>

            <v-text-field
                v-model="q"
                :placeholder="$t('booksource.searchPlaceholder')"
                prepend-inner-icon="mdi-magnify"
                density="compact"
                variant="outlined"
                hide-details
                clearable
                class="mb-3"
                style="max-width: 360px"
                @keyup.enter="doSearch"
                @click:clear="doSearch"
            />
            <div
                v-if="selectionScope || (allSelected && total > items.length)"
                class="d-flex flex-wrap align-center ga-2 mb-3"
            >
                <span
                    v-if="selectionScope"
                    class="text-body-2"
                >
                    {{ $t('booksource.crossPageSelected', { n: selected.length }) }}
                </span>
                <v-btn
                    size="small"
                    :variant="selectionScope ? 'text' : 'tonal'"
                    :color="selectionScope ? undefined : 'primary'"
                    :loading="selectingAll"
                    :disabled="selectionScope ? operationPending : !canChangeSelection"
                    class="selection-scope-button"
                    @click="selectionScope ? clearCrossPageSelection() : selectMatchingSources()"
                >
                    {{ selectionScope ? $t('booksource.selectNone') : $t('booksource.selectMatching', { n: total }) }}
                </v-btn>
            </div>
            <v-data-table
                v-model="tableSelection"
                select-strategy="page"
                :item-selectable="isSourceSelectable"
                :headers="headers"
                :items="items"
                :loading="loading"
                :items-per-page="-1"
                show-select
                item-value="id"
                density="compact"
                class="elevation-1 text-body-2"
            >
                <!-- 名称列 -->
                <template #item.name="{ item }">
                    {{ item.name }}
                    <div class="text-caption text-grey">
                        {{ item.url }}
                    </div>
                </template>

                <!-- 检测状态列 -->
                <template #item.check="{ item }">
                    <div class="check-cell">
                        <v-chip
                            size="x-small"
                            :color="checkColor(item)"
                            variant="tonal"
                        >
                            {{ checkText(item) }}
                        </v-chip>
                        <div
                            v-if="item.check_message"
                            class="text-caption text-medium-emphasis mt-1 check-message"
                        >
                            {{ item.check_message }}
                        </div>
                        <div
                            v-if="item.check_tags?.length"
                            class="check-tags mt-1"
                        >
                            <v-chip
                                v-for="tag in item.check_tags.slice(0, 4)"
                                :key="tag"
                                size="x-small"
                                variant="outlined"
                                class="me-1 mb-1"
                            >
                                {{ tag }}
                            </v-chip>
                        </div>
                    </div>
                </template>

                <!-- 启用状态列 -->
                <template #item.enabled="{ item }">
                    <v-switch
                        :model-value="item.enabled"
                        color="primary"
                        hide-details
                        density="compact"
                        @update:model-value="toggle(item)"
                    />
                </template>

                <!-- 操作列 -->
                <template #item.actions="{ item }">
                    <v-btn
                        size="small"
                        variant="text"
                        color="primary"
                        @click="testSource(item)"
                    >
                        {{ $t('booksource.test') }}
                    </v-btn>
                    <v-btn
                        size="small"
                        variant="text"
                        color="error"
                        @click="remove(item)"
                    >
                        {{ $t('booksource.delete') }}
                    </v-btn>
                </template>

                <!-- 空数据 -->
                <template #no-data>
                    <v-alert
                        type="info"
                        variant="tonal"
                        class="my-2"
                    >
                        {{ emptyText }}
                    </v-alert>
                </template>

                <!-- 关闭自带分页（改用服务端分页 + 下方 v-pagination） -->
                <template #bottom />
            </v-data-table>

            <!-- 分页 -->
            <div
                v-if="total > 0"
                class="d-flex align-center flex-wrap ga-2 mt-3"
            >
                <span class="text-caption text-medium-emphasis">
                    {{ $t('booksource.totalCount', { n: total }) }}
                </span>
                <v-spacer />
                <v-pagination
                    v-model="page"
                    :length="pageCount"
                    :total-visible="7"
                    density="compact"
                    @update:model-value="changePage"
                />
            </div>
        </v-card-text>

        <BookSourceImportDialog
            ref="importDialog"
            @imported="load"
        />

        <v-dialog
            v-model="testDialog"
            max-width="640"
        >
            <v-card>
                <v-card-title>{{ $t('booksource.testResult') }}</v-card-title>
                <v-card-text>
                    <div
                        v-if="testing"
                        class="d-flex align-center"
                    >
                        <v-progress-circular
                            indeterminate
                            size="22"
                            class="me-2"
                        />
                        {{ $t('network.searching') }}
                    </div>
                    <div v-else>
                        <v-alert
                            v-if="testRsp.js_skipped"
                            type="warning"
                            variant="tonal"
                        >
                            {{ $t('booksource.jsSkipped') }}
                        </v-alert>
                        <template v-else>
                            <p>{{ $t('booksource.testKey') }}: {{ testKey }} ({{ testRsp.elapsed_ms }}ms)</p>
                            <p
                                v-for="(b, i) in testRsp.search || []"
                                :key="i"
                            >
                                {{ b.name }} - {{ b.author }}
                            </p>
                            <v-divider class="my-2" />
                            <pre class="sample">{{ testRsp.sample_content }}</pre>
                        </template>
                    </div>
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn
                        variant="text"
                        @click="testDialog = false"
                    >
                        {{ $t('common.close') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </v-card>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import BookSourceImportDialog from '~/components/BookSourceImportDialog.vue';
import { useMainStore } from '@/stores/main';

const { t } = useI18n();
const store = useMainStore();
const { $backend, $alert } = useNuxtApp();

store.setNavbar(true);

// 表格列定义
const headers = [
    { title: t('booksource.name'), key: 'name', sortable: false },
    { title: t('booksource.group'), key: 'group', sortable: false, width: '180px' },
    { title: t('booksource.weight'), key: 'weight', sortable: false, width: '80px' },
    { title: t('booksource.check'), key: 'check', sortable: false, width: '220px' },
    { title: t('booksource.enabled'), key: 'enabled', sortable: false, width: '100px' },
    { title: t('booksource.actions'), key: 'actions', sortable: false, width: '150px' },
];

const items = ref([]);
const selected = ref([]);
const pageSelectButton = ref(null);
const selectionScope = ref(null);
const eligibleCrossPageIds = shallowRef(null);
const loadedFilter = ref(null);
const selectingAll = ref(false);
const operationPending = ref(false);
let listRequest = 0;
let selectionRequest = 0;
const q = ref('');
const sourceTab = ref('available');
const page = ref(1);
const pageSize = 50;
const total = ref(0);
const loading = ref(false);
const exporting = ref(false);
const checkingSources = ref(false);
const checkPollTimer = ref(null);
const configurationLoading = ref(true);
const configurationSaving = ref(false);
const configurationError = ref(false);
const configurationDefinition = ref(null);
const configurationInstallation = ref(null);
const configurationConnection = ref(null);
const configurationValues = ref({});
const configurationForm = ref(null);
const selectedIds = computed(() => new Set(selected.value));
const isSourceSelectable = item => !eligibleCrossPageIds.value || eligibleCrossPageIds.value.has(item.id);
const pageSelectionIds = computed(() => items.value.filter(isSourceSelectable).map(i => i.id));
const allSelected = computed(() => (
    pageSelectionIds.value.length > 0 && pageSelectionIds.value.every(id => selectedIds.value.has(id))
));
const pageCount = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));
const enabledFilter = computed(() => (sourceTab.value === 'invalid' ? 'false' : 'true'));
const listFilter = computed(() => ({ enabled: enabledFilter.value, q: q.value?.trim() || '' }));
const filterKey = computed(() => JSON.stringify(listFilter.value));
const canChangeSelection = computed(() => (
    !loading.value && !selectingAll.value && !operationPending.value && loadedFilter.value === filterKey.value
));
const tableSelection = computed({
    get: () => selected.value,
    set: (ids) => {
        if (canChangeSelection.value) {
            selected.value = eligibleCrossPageIds.value ? ids.filter(id => eligibleCrossPageIds.value.has(id)) : ids;
        }
    },
});
const clearSelection = () => {
    selectionRequest += 1;
    selectingAll.value = false;
    selected.value = [];
    selectionScope.value = null;
    eligibleCrossPageIds.value = null;
};
const clearCrossPageSelection = async () => {
    clearSelection();
    await nextTick();
    pageSelectButton.value?.$el?.focus();
};
const emptyText = computed(() => (
    sourceTab.value === 'invalid' ? t('booksource.emptyInvalid') : t('booksource.emptyAvailable')
));
const importDialog = ref(null);
const testDialog = ref(false);
const testing = ref(false);
const testRsp = ref({});
const testKey = ref('剑来');
const configFields = computed(() => Object.entries(configurationDefinition.value?.config_schema?.properties || {})
    .map(([key, schema]) => ({ key, schema })));

const configurationLabel = key => t(`booksource.config_${key}`);
const configurationHint = key => t(`booksource.config_${key}_hint`);
const configurationValueIsValid = (field, value) => {
    if (field.schema.type !== 'integer' && field.schema.type !== 'number') return true;
    const number = Number(value);
    if (!Number.isFinite(number)) return false;
    if (field.schema.type === 'integer' && !Number.isInteger(number)) return false;
    return number >= Number(field.schema.minimum) && number <= Number(field.schema.maximum);
};

const loadConfiguration = async () => {
    configurationLoading.value = true;
    configurationError.value = false;
    try {
        const [pluginRsp, connectionRsp] = await Promise.all([
            $backend('/admin/plugins'),
            $backend('/admin/plugins/connections'),
        ]);
        if (pluginRsp.err !== 'ok' || connectionRsp.err !== 'ok') throw new Error('configuration load failed');
        configurationDefinition.value = (pluginRsp.definitions || [])
            .find(item => item.plugin_key === 'talebook.source.legado') || null;
        configurationInstallation.value = (pluginRsp.installations || [])
            .find(item => item.plugin_key === 'talebook.source.legado') || null;
        configurationConnection.value = (connectionRsp.connections || [])
            .find(item => item.installation_id === configurationInstallation.value?.id) || null;
        configurationValues.value = Object.fromEntries(configFields.value.map(field => [
            field.key,
            configurationConnection.value?.config?.[field.key] ?? field.schema.default
                ?? (field.schema.type === 'boolean' ? false : ''),
        ]));
    } catch {
        configurationError.value = true;
    } finally {
        configurationLoading.value = false;
    }
};

const saveConfiguration = async () => {
    if (!configurationInstallation.value) return;
    const validation = await configurationForm.value?.validate();
    if (validation && !validation.valid) return;
    configurationSaving.value = true;
    try {
        const config = { ...(configurationConnection.value?.config || {}) };
        for (const field of configFields.value) {
            config[field.key] = field.schema.type === 'integer' || field.schema.type === 'number'
                ? Number(configurationValues.value[field.key])
                : configurationValues.value[field.key];
        }
        const rsp = await $backend('/admin/plugins/connections', {
            method: 'POST',
            body: JSON.stringify({
                installation_id: configurationInstallation.value.id,
                name: configurationConnection.value?.name || configurationDefinition.value?.name || 'Legado',
                role: configurationConnection.value?.role || 'builtin',
                config,
            }),
        });
        if (rsp.err !== 'ok') {
            if ($alert) $alert('error', rsp.msg || rsp.err);
            return;
        }
        configurationConnection.value = rsp.connection;
        if ($alert) $alert('success', t('booksource.globalConfigurationSaved'));
    } catch {
        if ($alert) $alert('error', t('booksource.globalConfigurationSaveError'));
    } finally {
        configurationSaving.value = false;
    }
};

const clearCheckPoll = () => {
    if (checkPollTimer.value) {
        clearTimeout(checkPollTimer.value);
        checkPollTimer.value = null;
    }
};

const scheduleCheckPoll = () => {
    clearCheckPoll();
    if (!checkingSources.value) return;
    checkPollTimer.value = setTimeout(async () => {
        await pollCheckStatus();
    }, 3000);
};

const applyCheckTask = (task) => {
    checkingSources.value = Boolean(task?.running);
    if (checkingSources.value) scheduleCheckPoll();
    else clearCheckPoll();
};

const pollCheckStatus = async () => {
    const rsp = await $backend('/admin/booksource/check/status');
    if (rsp.err !== 'ok') return;
    const wasChecking = checkingSources.value;
    applyCheckTask(rsp);
    if (wasChecking && !rsp.running) {
        clearSelection();
        await load();
    }
};

const load = async () => {
    const request = ++listRequest;
    const key = filterKey.value;
    loading.value = true;
    loadedFilter.value = null;
    try {
        const params = new URLSearchParams({ page: page.value, size: pageSize, ...listFilter.value });
        const rsp = await $backend(`/admin/booksource/list?${params}`);
        if (request !== listRequest || key !== filterKey.value) return;
        if (rsp.err === 'ok') {
            loadedFilter.value = key;
            items.value = rsp.items || [];
            total.value = rsp.count || 0;
            applyCheckTask(rsp.check_task);
            // 批量删除后当前页可能越界，回退到最后一页
            if (items.value.length === 0 && total.value > 0 && page.value > 1) {
                page.value = pageCount.value;
                return load();
            }
        }
    } finally {
        if (request === listRequest) loading.value = false;
    }
};

const doSearch = () => {
    page.value = 1;
    clearSelection();
    load();
};

const exportSources = async () => {
    exporting.value = true;
    try {
        const rsp = await $backend('/admin/booksource/export');
        if (rsp.err !== 'ok') {
            if ($alert) $alert('error', rsp.msg || rsp.err);
            return;
        }
        const blob = new Blob([JSON.stringify(rsp.sources || [], null, 2)], { type: 'application/json;charset=utf-8' });
        const href = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = href;
        link.download = `talebook-legado-sources-${new Date().toISOString().slice(0, 10)}.json`;
        document.body.appendChild(link);
        link.click();
        link.remove();
        URL.revokeObjectURL(href);
    } finally {
        exporting.value = false;
    }
};

const changePage = (n) => {
    page.value = n;
    if (!selectionScope.value) clearSelection();
    load();
};

const toggle = async (item) => {
    const rsp = await $backend('/admin/booksource/toggle', {
        method: 'POST',
        body: JSON.stringify({ id: item.id, enabled: !item.enabled }),
    });
    if (rsp.err === 'ok') load();
    else if ($alert) $alert('error', rsp.msg || rsp.err);
};

const remove = async (item) => {
    if (!confirm(t('booksource.deleteConfirm'))) return;
    const rsp = await $backend('/admin/booksource?id=' + item.id, {
        method: 'DELETE',
    });
    if (rsp.err === 'ok') load();
    else if ($alert) $alert('error', rsp.msg || rsp.err);
};

const toggleSelectAll = () => {
    if (!canChangeSelection.value) return;
    const pageIds = new Set(pageSelectionIds.value);
    selected.value = allSelected.value
        ? selected.value.filter(id => !pageIds.has(id))
        : [...new Set([...selected.value, ...pageIds])];
};

const selectMatchingSources = async () => {
    if (!canChangeSelection.value) return;
    const request = ++selectionRequest;
    const key = filterKey.value;
    const filter = { ...listFilter.value };
    selectingAll.value = true;
    try {
        const params = new URLSearchParams({ ...filter, selection: 'ids' });
        const rsp = await $backend(`/admin/booksource/list?${params}`);
        if (request !== selectionRequest || key !== filterKey.value) return;
        if (rsp.err !== 'ok' || !Array.isArray(rsp.ids) || !rsp.selected_before) {
            $alert?.('error', t('booksource.selectMatchingError'));
            return;
        }
        selected.value = rsp.ids;
        eligibleCrossPageIds.value = rsp.ids.length ? new Set(rsp.ids) : null;
        // 批量操作沿用全选时的筛选条件、时间和 ID 上界，避免纳入后续导入的书源。
        selectionScope.value = rsp.ids.length
            ? { ...filter, before: rsp.selected_before, through_id: rsp.selected_through_id }
            : null;
    } catch {
        if (request === selectionRequest) $alert?.('error', t('booksource.selectMatchingError'));
    } finally {
        if (request === selectionRequest) selectingAll.value = false;
    }
};

const batchChange = async (enabled) => {
    if (!canChangeSelection.value || selected.value.length === 0) return;
    const deleting = enabled === undefined;
    const ids = [...selected.value];
    if (deleting && !confirm(t('booksource.deleteSelectedConfirm', { n: ids.length }))) return;

    const scope = selectionScope.value;
    const payload = { ids };
    if (scope) payload.selection_filter = scope;
    if (!deleting) payload.enabled = enabled;
    operationPending.value = true;
    try {
        const rsp = await $backend(deleting ? '/admin/booksource' : '/admin/booksource/toggle', {
            method: deleting ? 'DELETE' : 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (rsp.err !== 'ok') {
            $alert?.('error', rsp.msg || rsp.err);
            return;
        }
        clearSelection();
        const affected = deleting ? rsp.deleted : rsp.updated;
        if (scope && affected < ids.length) $alert?.('info', t('booksource.selectionChanged', { n: affected }));
        await load();
    } finally {
        operationPending.value = false;
    }
};
const batchEnable = (enabled) => batchChange(enabled);
const batchRemove = () => batchChange();

const checkSourceValidity = async () => {
    if (!confirm(t('booksource.checkValidityConfirm'))) return;
    checkingSources.value = true;
    try {
        const rsp = await $backend('/admin/booksource/check', {
            method: 'POST',
            body: JSON.stringify({}),
        });
        if (rsp.err === 'ok') {
            selected.value = [];
            applyCheckTask(rsp);
            await load();
            if ($alert) {
                $alert('success', t('booksource.checkValidityStarted', { n: rsp.checking || rsp.checked || 0 }));
            }
        } else if ($alert) {
            $alert('error', rsp.msg || rsp.err);
            checkingSources.value = false;
        }
    } finally {
        scheduleCheckPoll();
    }
};

const checkColor = (item) => {
    if (item.check_status === 'ok') return 'success';
    if (item.check_status === 'pending' || item.check_status === 'js_unsupported' || item.check_status === 'incomplete') return 'warning';
    return 'error';
};

const checkText = (item) => {
    if (item.check_status === 'ok') return t('booksource.checkOk');
    if (item.check_status === 'pending') return t('booksource.checkPending');
    if (item.check_status === 'js_unsupported') return t('booksource.checkJs');
    if (item.check_status === 'incomplete') return t('booksource.checkIncomplete');
    if (item.check_status === 'dns_failed') return t('booksource.checkDns');
    if (item.check_status === 'ssl_failed') return t('booksource.checkSsl');
    if (item.check_status === 'connect_failed') return t('booksource.checkConnect');
    return t('booksource.checkFailed');
};

const testSource = async (item) => {
    testDialog.value = true;
    testing.value = true;
    testRsp.value = {};
    try {
        const rsp = await $backend('/admin/booksource/test', {
            method: 'POST',
            body: JSON.stringify({ id: item.id, key: testKey.value }),
        });
        testRsp.value = rsp;
    } finally {
        testing.value = false;
    }
};

// 搜索输入发生变化时先撤销选择，即使新查询尚未提交。
watch(q, clearSelection, { flush: 'sync' });

// 切换 tab：回到第 1 页、清空选择与搜索词，重新加载
watch(sourceTab, () => {
    page.value = 1;
    clearSelection();
    q.value = '';
    load();
});

onMounted(() => {
    load();
    loadConfiguration();
});
onBeforeUnmount(clearCheckPoll);

useHead(() => ({ title: t('booksource.workbenchTitle') }));
</script>

<style scoped>
.legado-workbench {
    max-width: 1280px;
    margin: 0 auto;
}
.selection-scope-button {
    max-width: 100%;
    height: auto;
    min-height: 36px;
    padding-block: 5px;
    white-space: normal;
}
.selection-scope-button :deep(.v-btn__content) {
    white-space: normal;
}
@media (pointer: coarse) {
    .selection-scope-button {
        min-height: 44px;
    }
}
.sample {
    white-space: pre-wrap;
    max-height: 200px;
    overflow-y: auto;
    font-size: 12px;
}
.check-cell {
    min-width: 180px;
}
.check-message {
    max-width: 220px;
    overflow-wrap: anywhere;
    white-space: normal;
}
.check-tags {
    line-height: 1.5;
}
.global-configuration__grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
    margin-bottom: 16px;
}
.global-configuration__field {
    min-width: 0;
}
.private-network-warning :deep(.v-alert__content),
.private-network-warning :deep(.v-alert__prepend) {
    color: rgb(var(--v-theme-on-surface));
}
.global-configuration__hint {
    margin-block-start: 4px;
    padding-inline: 16px;
    line-height: 1.4;
}
@media (max-width: 600px) {
    .global-configuration__grid {
        grid-template-columns: 1fr;
    }
}
</style>
