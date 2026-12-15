<template>
    <section
        v-if="info?.versions.length || info?.can_edit || loadError"
        class="my-4"
        aria-labelledby="book-versions-heading"
        data-testid="book-versions"
    >
        <div class="d-flex align-center flex-wrap ga-2 mb-2">
            <h2
                id="book-versions-heading"
                class="text-h6"
            >
                {{ t('bookVersions.title') }}
            </h2>
            <v-chip
                v-if="info?.version_type"
                size="small"
                variant="tonal"
            >
                {{ t('bookVersions.current', { type: typeLabel(info.version_type) }) }}
            </v-chip>
            <v-btn
                v-if="info?.can_edit"
                size="small"
                variant="text"
                color="primary"
                @click="openManager"
            >
                {{ t('bookVersions.manage') }}
            </v-btn>
        </div>
        <v-alert
            v-if="loadError"
            type="error"
            variant="tonal"
            density="compact"
            role="alert"
        >
            {{ t('bookVersions.loadError') }}
            <v-btn
                size="small"
                variant="text"
                :loading="loading"
                @click="load"
            >
                {{ t('bookVersions.retry') }}
            </v-btn>
        </v-alert>
        <v-list
            v-if="info?.versions.length"
            density="compact"
            class="rounded"
        >
            <v-list-item
                v-for="version in info.versions"
                :key="version.id"
                :to="`/book/${version.id}`"
                :title="version.title"
                :subtitle="[typeLabel(version.version_type), subtitle(version)].join(' · ')"
            />
        </v-list>

        <v-dialog
            v-model="dialog"
            max-width="680"
            :persistent="saving"
            aria-labelledby="manage-editions-heading"
            @after-leave="restoreFocus"
        >
            <v-card>
                <v-card-title
                    id="manage-editions-heading"
                    class="text-wrap"
                >
                    {{ t('bookVersions.manage') }}
                </v-card-title>
                <v-card-text>
                    <v-alert
                        v-if="actionError"
                        class="mb-4"
                        type="error"
                        variant="tonal"
                        role="alert"
                    >
                        {{ actionError }}
                    </v-alert>
                    <div
                        v-for="version in editableVersions"
                        :key="version.id"
                        class="mb-4"
                    >
                        <div class="font-weight-medium text-break">
                            {{ version.title }}
                        </div>
                        <div class="text-body-2 text-medium-emphasis mb-2">
                            {{ subtitle(version) }}
                        </div>
                        <div class="d-flex align-center flex-wrap ga-2">
                            <v-select
                                v-model="draftTypes[version.id]"
                                :label="t('bookVersions.typeFor', { title: version.title })"
                                :items="types"
                                :disabled="saving"
                                density="compact"
                                hide-details
                                class="flex-grow-1"
                            />
                            <v-btn
                                variant="text"
                                :aria-label="t('bookVersions.saveTypeFor', { title: version.title })"
                                :disabled="saving || draftTypes[version.id] === version.version_type"
                                @click="changeVersion(version, 'PUT')"
                            >
                                {{ t('common.save') }}
                            </v-btn>
                            <v-btn
                                variant="text"
                                :aria-label="t('bookVersions.removeFor', { title: version.title })"
                                :disabled="saving"
                                @click="confirmRemove = version"
                            >
                                {{ t('bookVersions.remove') }}
                            </v-btn>
                        </div>
                        <v-alert
                            v-if="confirmRemove?.id === version.id"
                            class="mt-2"
                            type="warning"
                            variant="tonal"
                        >
                            {{ t('bookVersions.confirmRemove', { title: version.title }) }}
                            <div class="d-flex flex-wrap ga-2 mt-2">
                                <v-btn
                                    variant="text"
                                    :disabled="saving"
                                    @click="confirmRemove = null"
                                >
                                    {{ t('common.cancel') }}
                                </v-btn>
                                <v-btn
                                    color="error"
                                    variant="tonal"
                                    :loading="saving"
                                    @click="changeVersion(version, 'DELETE')"
                                >
                                    {{ t('bookVersions.remove') }}
                                </v-btn>
                            </div>
                        </v-alert>
                    </div>
                    <form
                        class="d-flex align-center flex-wrap ga-2 mb-3"
                        @submit.prevent="search"
                    >
                        <v-text-field
                            v-model="keyword"
                            :label="t('bookVersions.searchLabel')"
                            :disabled="searching || saving"
                            density="compact"
                            hide-details
                            class="flex-grow-1"
                        />
                        <v-btn
                            type="submit"
                            variant="tonal"
                            :loading="searching"
                            :disabled="!keyword.trim() || saving"
                        >
                            {{ t('bookVersions.search') }}
                        </v-btn>
                    </form>
                    <p
                        v-if="searched && !candidates.length"
                        class="text-body-2"
                        role="status"
                    >
                        {{ t('bookVersions.noBooks') }}
                    </p>
                    <v-radio-group
                        v-if="candidates.length"
                        v-model="targetId"
                        :label="t('bookVersions.results')"
                        :disabled="searching || saving"
                    >
                        <v-radio
                            v-for="candidate in candidates"
                            :key="candidate.id"
                            :value="candidate.id"
                        >
                            <template #label>
                                <span class="text-break">{{ candidate.title }} <small>· {{ subtitle(candidate) }}</small></span>
                            </template>
                        </v-radio>
                    </v-radio-group>
                    <v-select
                        v-if="targetId && !info?.version_type"
                        v-model="sourceType"
                        :items="types"
                        :label="t('bookVersions.currentType')"
                        :disabled="saving"
                    />
                    <v-select
                        v-if="targetId"
                        v-model="targetType"
                        :items="types"
                        :label="t('bookVersions.selectedType')"
                        :disabled="saving"
                    />
                    <v-btn
                        v-if="targetId"
                        color="primary"
                        :loading="saving"
                        :disabled="searching || !targetType || (!info?.version_type && !sourceType)"
                        @click="addVersion"
                    >
                        {{ t('bookVersions.add') }}
                    </v-btn>
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn
                        variant="text"
                        :disabled="saving"
                        @click="dialog = false"
                    >
                        {{ t('bookVersions.close') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </section>
</template>

<script setup>
const props = defineProps({ book: { type: Object, required: true } });
const { t } = useI18n();
const { $backend } = useNuxtApp();

const info = ref(null);
const loading = ref(false);
const loadError = ref(false);
const dialog = ref(false);
let manageTrigger = null;
const saving = ref(false);
const actionError = ref('');
const draftTypes = ref({});
const confirmRemove = ref(null);
const keyword = ref('');
const searching = ref(false);
const searched = ref(false);
const candidates = ref([]);
const targetId = ref(null);
const sourceType = ref(null);
const targetType = ref(null);

const endpoint = computed(() => `/book/${props.book.id}/versions`);
const typeLabel = type => t(`bookVersions.types.${type}`);
const types = computed(() => ['original', 'translation', 'reprint'].map(value => ({ value, title: typeLabel(value) })));
const editableVersions = computed(() => {
    if (!info.value?.version_type) return [];
    return [
        { ...props.book, version_type: info.value.version_type },
        ...info.value.versions.filter(version => version.can_edit),
    ];
});

function subtitle(book) {
    return [book.authors?.join(', '), book.publisher, `#${book.id}`].filter(Boolean).join(' · ');
}

async function request(path, options = {}) {
    const response = await $backend(path, { silent: true, ...options });
    if (response?.err !== 'ok') {
        const message = response?.err === 'exception' ? '' : response?.msg;
        throw new Error(message);
    }
    return response;
}

async function load() {
    loading.value = true;
    try {
        info.value = await request(endpoint.value);
        draftTypes.value = Object.fromEntries(editableVersions.value.map(version => [version.id, version.version_type]));
        loadError.value = false;
    } catch {
        info.value = null;
        dialog.value = false;
        loadError.value = true;
    } finally {
        loading.value = false;
    }
}

onMounted(load);

function clearSelection() {
    targetId.value = null;
    sourceType.value = null;
    targetType.value = null;
}

function openManager(event) {
    manageTrigger = event.currentTarget || document.activeElement;
    actionError.value = '';
    confirmRemove.value = null;
    dialog.value = true;
}

function restoreFocus() {
    manageTrigger?.focus();
}

async function search() {
    if (!keyword.value.trim() || searching.value || saving.value) return;
    actionError.value = '';
    clearSelection();
    candidates.value = [];
    searched.value = false;
    searching.value = true;
    try {
        const query = encodeURIComponent(keyword.value.trim());
        const response = await request(`${endpoint.value}/candidates?name=${query}`);
        candidates.value = response.books;
        searched.value = true;
    } catch (error) {
        actionError.value = error.message || t('bookVersions.searchError');
    } finally {
        searching.value = false;
    }
}

async function save(path, method, data) {
    if (saving.value) return false;
    saving.value = true;
    actionError.value = '';
    const options = { method };
    if (data) {
        options.headers = { 'Content-Type': 'application/json' };
        options.body = JSON.stringify(data);
    }
    try {
        await request(path, options);
        await load();
        return true;
    } catch (error) {
        actionError.value = error.message || t('bookVersions.saveError');
        return false;
    } finally {
        saving.value = false;
    }
}

async function addVersion() {
    const added = await save(endpoint.value, 'POST', {
        book_id: targetId.value, source_type: sourceType.value, version_type: targetType.value,
    });
    if (added) {
        candidates.value = candidates.value.filter(book => book.id !== targetId.value);
        clearSelection();
        searched.value = Boolean(candidates.value.length);
    }
}

async function changeVersion(version, method) {
    const data = method === 'PUT' ? { version_type: draftTypes.value[version.id] } : null;
    if (await save(`${endpoint.value}/${version.id}`, method, data)) confirmRemove.value = null;
}
</script>
