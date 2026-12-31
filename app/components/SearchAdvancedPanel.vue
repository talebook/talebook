<template>
    <div
        class="search-advanced-panel"
        data-testid="search-advanced-panel"
    >
        <div
            v-if="clauses.length"
            class="search-advanced-panel__chips"
            role="list"
            :aria-label="t('searchAdvanced.activeConditions')"
        >
            <v-chip
                v-for="(clause, index) in clauses"
                :key="`${clause.kind}-${clause.index ?? index}-${index}`"
                :data-testid="`search-chip-${index}`"
                closable
                density="compact"
                size="small"
                @click:close="$emit('remove-clause', clause)"
            >
                <span :title="clause.canonical">{{ clause.text }}</span>
            </v-chip>
        </div>

        <div class="search-advanced-panel__controls">
            <v-btn
                :prepend-icon="'mdi-filter-variant'"
                :variant="hasFilters ? 'tonal' : 'outlined'"
                color="primary"
                density="comfortable"
                data-testid="advanced-open"
                @click="open = true"
            >
                {{ t('searchAdvanced.open') }}
            </v-btn>

            <v-select
                :items="sortItems"
                :model-value="sortValue"
                :label="t('searchAdvanced.sortLabel')"
                class="search-advanced-panel__sort"
                data-testid="advanced-sort"
                density="compact"
                hide-details
                variant="outlined"
                @update:model-value="onSortChange"
            />

            <v-btn
                v-if="sortValue !== 'relevance'"
                :aria-label="orderValue === 'asc' ? t('searchAdvanced.orderAsc') : t('searchAdvanced.orderDesc')"
                :icon="orderValue === 'asc' ? 'mdi-sort-ascending' : 'mdi-sort-descending'"
                :title="orderValue === 'asc' ? t('searchAdvanced.orderAsc') : t('searchAdvanced.orderDesc')"
                data-testid="advanced-order"
                density="comfortable"
                variant="text"
                @click="toggleOrder"
            />

            <v-btn
                :aria-label="copied ? t('searchAdvanced.copied') : t('searchAdvanced.copyLink')"
                :prepend-icon="copied ? 'mdi-check' : 'mdi-link-variant'"
                :title="t('searchAdvanced.copyLink')"
                data-testid="advanced-copy-link"
                density="comfortable"
                variant="text"
                @click="copyLink"
            >
                {{ copied ? t('searchAdvanced.copied') : t('searchAdvanced.copyLink') }}
            </v-btn>
        </div>

        <v-navigation-drawer
            v-model="open"
            class="search-advanced-drawer"
            data-testid="advanced-drawer"
            location="end"
            temporary
            width="460"
        >
            <div class="search-advanced-drawer__inner">
                <header class="search-advanced-drawer__header">
                    <div>
                        <h2>{{ t('searchAdvanced.title') }}</h2>
                        <p>{{ t('searchAdvanced.subtitle') }}</p>
                    </div>
                    <v-btn
                        :aria-label="t('searchAdvanced.close')"
                        data-testid="advanced-close"
                        icon="mdi-close"
                        variant="text"
                        @click="open = false"
                    />
                </header>

                <v-divider />

                <div class="search-advanced-drawer__body">
                    <v-alert
                        v-if="visibleErrors.length"
                        class="mb-4"
                        data-testid="advanced-errors"
                        role="alert"
                        type="error"
                        variant="tonal"
                    >
                        <strong>{{ t('searchAdvanced.errorsTitle') }}</strong>
                        <ul>
                            <li
                                v-for="(error, index) in visibleErrors"
                                :key="`${error.path || error.code}-${index}`"
                            >
                                {{ error.message }}
                            </li>
                        </ul>
                    </v-alert>

                    <v-select
                        v-model="draft.match"
                        :items="matchItems"
                        :label="t('searchAdvanced.matchLabel')"
                        data-testid="advanced-match"
                        density="compact"
                        hide-details
                        variant="outlined"
                    />

                    <div class="search-advanced-drawer__clauses">
                        <v-card
                            v-for="(clause, index) in draft.clauses"
                            :key="index"
                            :data-testid="`advanced-clause-${index}`"
                            class="search-advanced-clause"
                            variant="outlined"
                        >
                            <div class="search-advanced-clause__row">
                                <v-select
                                    v-model="clause.field"
                                    :data-testid="`advanced-field-${index}`"
                                    :items="fieldOptions"
                                    :label="t('searchAdvanced.field')"
                                    density="compact"
                                    hide-details
                                    variant="outlined"
                                    @update:model-value="onFieldChange(clause)"
                                />
                                <v-select
                                    v-if="fieldDefinition(clause.field)?.type === 'text'"
                                    v-model="clause.op"
                                    :data-testid="`advanced-op-${index}`"
                                    :items="opOptionsFor(clause)"
                                    :label="t('searchAdvanced.operator')"
                                    density="compact"
                                    hide-details
                                    variant="outlined"
                                />
                            </div>

                            <v-text-field
                                v-if="fieldDefinition(clause.field)?.type === 'text'"
                                v-model="clause.value"
                                :data-testid="`advanced-value-${index}`"
                                :label="t('searchAdvanced.value')"
                                density="compact"
                                hide-details
                                variant="outlined"
                            />

                            <div
                                v-else-if="fieldDefinition(clause.field)?.type === 'rating'"
                                class="search-advanced-clause__range"
                            >
                                <v-text-field
                                    v-model="clause.min"
                                    :data-testid="`advanced-min-${index}`"
                                    :label="t('searchAdvanced.min')"
                                    density="compact"
                                    hide-details
                                    :max="fieldDefinition('rating')?.max ?? 5"
                                    :min="fieldDefinition('rating')?.min ?? 0"
                                    type="number"
                                    variant="outlined"
                                />
                                <v-text-field
                                    v-model="clause.max"
                                    :data-testid="`advanced-max-${index}`"
                                    :label="t('searchAdvanced.max')"
                                    density="compact"
                                    hide-details
                                    :max="fieldDefinition('rating')?.max ?? 5"
                                    :min="fieldDefinition('rating')?.min ?? 0"
                                    type="number"
                                    variant="outlined"
                                />
                            </div>

                            <div
                                v-else
                                class="search-advanced-clause__range"
                            >
                                <v-text-field
                                    v-model="clause.min"
                                    :data-testid="`advanced-min-${index}`"
                                    :label="t('searchAdvanced.dateFrom')"
                                    density="compact"
                                    hide-details
                                    type="date"
                                    variant="outlined"
                                />
                                <v-text-field
                                    v-model="clause.max"
                                    :data-testid="`advanced-max-${index}`"
                                    :label="t('searchAdvanced.dateTo')"
                                    density="compact"
                                    hide-details
                                    type="date"
                                    variant="outlined"
                                />
                            </div>

                            <div
                                v-if="rowErrors(index).length"
                                class="search-advanced-clause__error text-error"
                                :data-testid="`advanced-clause-error-${index}`"
                            >
                                {{ rowErrors(index).join('；') }}
                            </div>

                            <div class="search-advanced-clause__footer">
                                <v-switch
                                    v-model="clause.negate"
                                    :data-testid="`advanced-negate-${index}`"
                                    :label="t('searchAdvanced.exclude')"
                                    color="primary"
                                    density="compact"
                                    hide-details
                                />
                                <v-btn
                                    :aria-label="t('searchAdvanced.removeCondition')"
                                    :data-testid="`advanced-remove-${index}`"
                                    density="compact"
                                    icon="mdi-delete-outline"
                                    variant="text"
                                    @click="removeDraftClause(index)"
                                />
                            </div>
                        </v-card>
                    </div>

                    <v-btn
                        :disabled="draft.clauses.length >= maxClauses"
                        :prepend-icon="'mdi-plus'"
                        data-testid="advanced-add"
                        variant="tonal"
                        @click="addDraftClause"
                    >
                        {{ t('searchAdvanced.addCondition') }}
                    </v-btn>
                </div>

                <v-divider />

                <footer class="search-advanced-drawer__footer">
                    <v-btn
                        data-testid="advanced-reset"
                        variant="text"
                        @click="resetConditions"
                    >
                        {{ t('searchAdvanced.reset') }}
                    </v-btn>
                    <v-spacer />
                    <v-btn
                        data-testid="advanced-cancel"
                        variant="text"
                        @click="open = false"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        :loading="loading"
                        data-testid="advanced-apply"
                        variant="flat"
                        color="primary"
                        @click="applyConditions"
                    >
                        {{ t('searchAdvanced.apply') }}
                    </v-btn>
                </footer>
            </div>
        </v-navigation-drawer>
    </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useNuxtApp } from 'nuxt/app';

const props = defineProps({
    filters: { type: Object, default: null },
    clauses: { type: Array, default: () => [] },
    serverErrors: { type: Array, default: () => [] },
    sort: { type: String, default: '' },
    order: { type: String, default: '' },
    loading: { type: Boolean, default: false },
});
const emit = defineEmits(['apply', 'remove-clause', 'update-sort']);
const open = defineModel('open', { type: Boolean, default: false });
const { t } = useI18n();
const { $backend } = useNuxtApp();

const FALLBACK_FIELDS = [
    { name: 'title', type: 'text', ops: ['contains', 'exact'], negate: true },
    { name: 'author', type: 'text', ops: ['contains', 'exact'], negate: true },
    { name: 'tag', type: 'text', ops: ['contains', 'exact'], negate: true },
    { name: 'publisher', type: 'text', ops: ['contains', 'exact'], negate: true },
    { name: 'series', type: 'text', ops: ['contains', 'exact'], negate: true },
    { name: 'format', type: 'text', ops: ['contains', 'exact'], negate: true },
    { name: 'rating', type: 'rating', ops: ['range'], min: 0, max: 5, negate: true },
    { name: 'pubdate', type: 'date', ops: ['range'], negate: true },
];
const FALLBACK_SORT_FIELDS = [
    { name: 'title', labelKey: 'searchAdvanced.sortTitle' },
    { name: 'author', labelKey: 'searchAdvanced.sortAuthor' },
    { name: 'tag', labelKey: 'searchAdvanced.sortTag' },
    { name: 'publisher', labelKey: 'searchAdvanced.sortPublisher' },
    { name: 'series', labelKey: 'searchAdvanced.sortSeries' },
    { name: 'format', labelKey: 'searchAdvanced.sortFormat' },
    { name: 'rating', labelKey: 'searchAdvanced.sortRating' },
    { name: 'pubdate', labelKey: 'searchAdvanced.sortPubdate' },
    { name: 'timestamp', labelKey: 'searchAdvanced.sortTimestamp' },
    { name: 'id', labelKey: 'searchAdvanced.sortId' },
];
const FALLBACK_TEXT_OPS = ['contains', 'exact'];
const fields = ref(FALLBACK_FIELDS);
const textOps = ref(FALLBACK_TEXT_OPS);
const loadedSortFields = ref(null);
const maxClauses = ref(20);
const localErrors = ref([]);
const copied = ref(false);
let copiedTimer = null;
const draft = reactive({ match: 'all', clauses: [] });

const fieldMap = computed(() => Object.fromEntries(fields.value.map(field => [field.name, field])));
const fieldOptions = computed(() => fields.value.map(field => ({
    value: field.name,
    title: t(`searchAdvanced.fields.${field.name}`),
})));
function opLabel(op) {
    if (op === 'contains') return t('searchAdvanced.textContains');
    if (op === 'exact') return t('searchAdvanced.textExact');
    return op;
}
function opOptionsFor(clause) {
    const definition = fieldDefinition(clause.field);
    const ops = Array.isArray(definition?.ops) && definition.ops.length ? definition.ops : textOps.value;
    return ops.map(op => ({ value: op, title: opLabel(op) }));
}
const matchItems = computed(() => [
    { value: 'all', title: t('searchAdvanced.matchAll') },
    { value: 'any', title: t('searchAdvanced.matchAny') },
]);
const fallbackSortFields = computed(() => FALLBACK_SORT_FIELDS.map(field => ({
    name: field.name,
    label: t(field.labelKey),
})));
const sortItems = computed(() => [
    { value: 'relevance', title: t('searchAdvanced.sortRelevance') },
    ...(loadedSortFields.value || fallbackSortFields.value).map(field => ({
        value: field.name,
        title: field.label || field.name,
    })),
]);
const hasFilters = computed(() => Boolean(props.filters?.clauses?.length));
const sortValue = computed(() => props.sort || 'relevance');
const orderValue = computed(() => props.order || defaultOrder(props.sort));
const visibleErrors = computed(() => [...props.serverErrors, ...localErrors.value]);

function defaultOrder(sort) {
    return ['rating', 'pubdate', 'timestamp'].includes(sort) ? 'desc' : 'asc';
}

function fieldDefinition(name) {
    return fieldMap.value[name];
}

function emptyClause(field = 'title') {
    const definition = fieldMap.value[field] || FALLBACK_FIELDS[0];
    return {
        field: field,
        op: definition.type === 'text' ? 'contains' : 'range',
        value: '',
        min: '',
        max: '',
        negate: false,
    };
}

function toDraftClause(clause) {
    const field = fieldMap.value[clause.field] ? clause.field : 'title';
    const definition = fieldMap.value[field];
    return {
        field: field,
        op: definition?.type === 'text' ? (clause.op || 'contains') : 'range',
        value: definition?.type === 'text' ? String(clause.value ?? '') : '',
        min: definition?.type === 'text' ? '' : (clause.min ?? ''),
        max: definition?.type === 'text' ? '' : (clause.max ?? ''),
        negate: Boolean(clause.negate),
    };
}

function syncDraft() {
    draft.match = props.filters?.match === 'any' ? 'any' : 'all';
    const clauses = Array.isArray(props.filters?.clauses) ? props.filters.clauses : [];
    draft.clauses = clauses.length ? clauses.map(toDraftClause) : [emptyClause()];
    localErrors.value = [];
}

function onFieldChange(clause) {
    const definition = fieldDefinition(clause.field);
    if (definition?.type === 'text') {
        clause.op = 'contains';
        clause.min = '';
        clause.max = '';
    } else {
        clause.op = 'range';
        clause.value = '';
        clause.min = '';
        clause.max = '';
    }
}

function addDraftClause() {
    if (draft.clauses.length < maxClauses.value) {
        draft.clauses.push(emptyClause());
    }
}

function removeDraftClause(index) {
    draft.clauses.splice(index, 1);
    if (!draft.clauses.length) {
        draft.clauses.push(emptyClause());
    }
}

function rowErrors(index) {
    const prefix = `filters.clauses[${index}]`;
    const errors = [];
    for (const error of props.serverErrors) {
        if (error.path === prefix || (error.path || '').startsWith(prefix + '.')) {
            errors.push(error.message);
        }
    }
    for (const error of localErrors.value) {
        if (error.index === index) {
            errors.push(error.message);
        }
    }
    return errors;
}

function clampNumber(value) {
    if (value === '' || value === null || value === undefined) return null;
    return Number(value);
}

function validateAndBuild() {
    localErrors.value = [];
    const clauses = [];
    draft.clauses.forEach((clause, index) => {
        const definition = fieldDefinition(clause.field);
        if (!definition) {
            localErrors.value.push({ index, message: t('searchAdvanced.errorInvalid') });
            return;
        }
        if (definition.type === 'text') {
            const value = String(clause.value ?? '').trim();
            if (!value) {
                localErrors.value.push({ index, message: t('searchAdvanced.errorValueRequired') });
                return;
            }
            clauses.push({
                field: clause.field,
                op: clause.op || 'contains',
                value,
                negate: Boolean(clause.negate),
            });
            return;
        }
        const minRaw = String(clause.min ?? '').trim();
        const maxRaw = String(clause.max ?? '').trim();
        if (!minRaw && !maxRaw) {
            localErrors.value.push({ index, message: t('searchAdvanced.errorRangeRequired') });
            return;
        }
        if (definition.type === 'rating') {
            const minimum = clampNumber(minRaw);
            const maximum = clampNumber(maxRaw);
            const minRating = Number.isInteger(definition.min) ? definition.min : 0;
            const maxRating = Number.isInteger(definition.max) ? definition.max : 5;
            const outOfRange = value => value !== null && (!Number.isInteger(value) || value < minRating || value > maxRating);
            if (outOfRange(minimum) || outOfRange(maximum)) {
                localErrors.value.push({ index, message: t('searchAdvanced.errorRatingRange') });
                return;
            }
            if (minimum !== null && maximum !== null && minimum > maximum) {
                localErrors.value.push({ index, message: t('searchAdvanced.errorRangeOrder') });
                return;
            }
            clauses.push({
                field: clause.field,
                op: 'range',
                min: minimum,
                max: maximum,
                negate: Boolean(clause.negate),
            });
            return;
        }
        const datePattern = /^\d{4}(-\d{2}(-\d{2})?)?$/;
        if ((minRaw && !datePattern.test(minRaw)) || (maxRaw && !datePattern.test(maxRaw))) {
            localErrors.value.push({ index, message: t('searchAdvanced.errorDateRange') });
            return;
        }
        clauses.push({
            field: clause.field,
            op: 'range',
            min: minRaw || null,
            max: maxRaw || null,
            negate: Boolean(clause.negate),
        });
    });
    if (localErrors.value.length) return null;
    if (!clauses.length) return { filters: null };
    return {
        filters: {
            schema_version: 1,
            match: draft.match === 'any' ? 'any' : 'all',
            clauses,
        },
    };
}

function applyConditions() {
    const payload = validateAndBuild();
    if (!payload) return;
    emit('apply', payload);
}

function resetConditions() {
    draft.match = 'all';
    draft.clauses = [emptyClause()];
    localErrors.value = [];
    emit('apply', { filters: null });
}

function onSortChange(value) {
    if (!value || value === 'relevance') {
        emit('update-sort', { sort: '', order: '' });
        return;
    }
    emit('update-sort', { sort: value, order: defaultOrder(value) });
}

function toggleOrder() {
    if (!props.sort) return;
    emit('update-sort', { sort: props.sort, order: orderValue.value === 'asc' ? 'desc' : 'asc' });
}

async function copyLink() {
    if (typeof window === 'undefined' || !navigator.clipboard) return;
    try {
        await navigator.clipboard.writeText(window.location.href);
        copied.value = true;
        clearTimeout(copiedTimer);
        copiedTimer = setTimeout(() => { copied.value = false; }, 1800);
    } catch {
        copied.value = false;
    }
}

async function loadFields() {
    try {
        const response = await $backend('/search/fields', { silent: true });
        if (response?.err === 'ok' && Array.isArray(response.fields) && response.fields.length) {
            fields.value = response.fields;
            if (Number.isInteger(response.limits?.max_clauses)) {
                maxClauses.value = response.limits.max_clauses;
            }
        }
        if (response?.err === 'ok' && Array.isArray(response.text_ops) && response.text_ops.length) {
            textOps.value = response.text_ops.filter(op => typeof op === 'string');
        }
        if (response?.err === 'ok' && Array.isArray(response.sort?.fields) && response.sort.fields.length) {
            loadedSortFields.value = response.sort.fields
                .map(field => (typeof field === 'string'
                    ? { name: field, label: '' }
                    : { name: field?.name, label: typeof field?.label === 'string' ? field.label : '' }))
                .filter(field => typeof field.name === 'string' && field.name);
        }
    } catch {
        // Keep the built-in field list when capabilities cannot be loaded.
    }
}

watch(open, value => {
    if (value) {
        syncDraft();
    }
});
watch(() => props.filters, () => {
    if (!open.value) syncDraft();
}, { deep: true });

onMounted(() => {
    syncDraft();
    loadFields();
});
</script>

<style scoped>
.search-advanced-panel {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-bottom: 12px;
}
.search-advanced-panel__chips {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
}
.search-advanced-panel__controls {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
}
.search-advanced-panel__sort {
    max-width: 220px;
    min-width: 160px;
}
.search-advanced-drawer__inner {
    display: flex;
    flex-direction: column;
    height: 100%;
}
.search-advanced-drawer__header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    padding: 18px 20px 14px;
}
.search-advanced-drawer__header h2 {
    margin: 0 0 4px;
    font-size: 18px;
}
.search-advanced-drawer__header p {
    margin: 0;
    color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity));
    font-size: 12px;
    line-height: 1.45;
}
.search-advanced-drawer__body {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 14px;
    padding: 16px 20px;
    overflow-y: auto;
}
.search-advanced-drawer__clauses {
    display: flex;
    flex-direction: column;
    gap: 12px;
}
.search-advanced-clause {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px;
}
.search-advanced-clause__row,
.search-advanced-clause__range {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
}
.search-advanced-clause__error {
    font-size: 12px;
    line-height: 1.4;
}
.search-advanced-clause__footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
}
.search-advanced-drawer__footer {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 12px 20px;
}
</style>
