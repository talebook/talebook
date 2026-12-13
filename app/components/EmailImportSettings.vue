<template>
    <v-dialog
        v-model="visible"
        :persistent="saving || pulling"
        aria-labelledby="email-import-title"
        max-width="540"
        scrollable
    >
        <template #activator="{ props }">
            <v-btn
                v-bind="props"
                prepend-icon="mdi-email-outline"
                variant="outlined"
                :color="saved.error ? 'error' : 'primary'"
            >
                {{ t(saved.error ? 'admin.imports.email.pullFailed' : 'admin.imports.email.title') }}
            </v-btn>
        </template>
        <v-card>
            <v-card-title id="email-import-title">
                {{ t('admin.imports.email.title') }}
            </v-card-title>
            <v-card-text>
                <v-progress-linear
                    v-if="loading"
                    indeterminate
                />
                <v-alert
                    v-if="error || saved.error"
                    class="mb-4"
                    type="error"
                    variant="tonal"
                >
                    {{ error || errorMessage(saved.error) }}
                </v-alert>
                <v-form
                    v-if="!loading && ready"
                    id="email-import-settings"
                    @submit.prevent="save"
                >
                    <p class="mb-4">
                        {{ t('admin.imports.email.help') }}
                    </p>
                    <v-text-field
                        v-model.trim="draft.host"
                        :label="t('admin.imports.email.host')"
                        autocomplete="off"
                        required
                    />
                    <v-text-field
                        v-model.number="draft.port"
                        :label="t('admin.imports.email.port')"
                        type="number"
                        min="1"
                        max="65535"
                        required
                    />
                    <v-text-field
                        v-model.trim="draft.username"
                        :label="t('admin.imports.email.username')"
                        autocomplete="off"
                        required
                    />
                    <v-text-field
                        v-model="draft.password"
                        :label="t('admin.imports.email.password')"
                        :hint="saved.has_password ? t('admin.imports.email.passwordSaved') : undefined"
                        :persistent-hint="saved.has_password"
                        autocomplete="new-password"
                        type="password"
                    />
                    <v-switch
                        v-model="draft.enabled"
                        :label="t('admin.imports.email.enabled')"
                        color="primary"
                        hide-details
                    />
                    <p
                        v-if="saved.last_pull_at"
                        class="mt-3"
                    >
                        {{ t('admin.imports.email.lastPull', [new Date(saved.last_pull_at).toLocaleString()]) }}
                    </p>
                </v-form>
            </v-card-text>
            <v-card-actions class="flex-wrap">
                <v-btn
                    v-if="saved.enabled && ready"
                    :disabled="loading || saving || saved.pulling || changed"
                    :loading="pulling"
                    @click="pull"
                >
                    {{ t(saved.error ? 'admin.imports.email.retryPull' : 'admin.imports.email.pull') }}
                </v-btn>
                <v-spacer />
                <v-btn
                    :disabled="saving || pulling"
                    @click="visible = false"
                >
                    {{ t('admin.imports.settings.close') }}
                </v-btn>
                <v-btn
                    :disabled="loading || !ready || pulling || saved.pulling || !changed"
                    :loading="saving"
                    color="primary"
                    variant="elevated"
                    type="submit"
                    form="email-import-settings"
                >
                    {{ t('admin.imports.button.saveSettings') }}
                </v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';

const emit = defineEmits(['pulled']);
const { $backend } = useNuxtApp();
const { t, te } = useI18n();
const settingsPath = '/admin/import/email/settings';
const visible = ref(false);
const loading = ref(false);
const saving = ref(false);
const pulling = ref(false);
const ready = ref(false);
const error = ref('');
const saved = ref({});
const draft = ref({});
let refreshTimer;
let revision = 0;

const changed = computed(() => Boolean(draft.value.password)
    || ['host', 'port', 'username', 'enabled'].some(key => draft.value[key] !== saved.value[key]));

const errorMessage = (code) => {
    const value = String(code).replace(/^email_import\./, '');
    const key = `admin.imports.email.errors.${value}`;
    return te(key) ? t(key) : t('admin.imports.email.errors.storage');
};

const updateStatus = (settings, refreshList = false) => {
    const previousRevision = saved.value.queue_revision ?? 0;
    saved.value = settings;
    if (refreshList || (settings.queue_revision ?? 0) > previousRevision) emit('pulled');
};

const applySettings = (settings, refreshList = false) => {
    updateStatus(settings, refreshList);
    const { host, port, username, enabled } = settings;
    draft.value = { host, port, username, enabled, password: '' };
    ready.value = true;
};

const open = async () => {
    revision++;
    ready.value = false;
    loading.value = true;
    error.value = '';
    try {
        const response = await $backend(settingsPath);
        if (response.err === 'ok') applySettings(response.settings);
        else error.value = errorMessage(response.err);
    } catch {
        error.value = errorMessage();
    } finally {
        loading.value = false;
    }
};

const save = async () => {
    revision++;
    saving.value = true;
    error.value = '';
    try {
        const response = await $backend(settingsPath, { method: 'POST', body: JSON.stringify(draft.value) });
        if (response.err === 'ok') applySettings(response.settings);
        else error.value = errorMessage(response.err);
    } catch {
        error.value = errorMessage();
    } finally {
        saving.value = false;
    }
};

const pull = async () => {
    revision++;
    pulling.value = true;
    error.value = '';
    try {
        const response = await $backend('/admin/import/email/pull', { method: 'POST' });
        if (response.err === 'ok') {
            applySettings(response.settings, true);
            if (!response.settings.error && !response.settings.pulling) visible.value = false;
        } else {
            error.value = errorMessage(response.err);
        }
    } catch {
        error.value = errorMessage();
    } finally {
        pulling.value = false;
    }
};

const refresh = async () => {
    if (loading.value || saving.value || pulling.value) return;
    const current = ++revision;
    try {
        const response = await $backend(settingsPath);
        if (current !== revision || saving.value || pulling.value || response.err !== 'ok') return;
        updateStatus(response.settings);
    } catch {
        // The dialog surfaces network errors on explicit actions.
    }
};

onMounted(() => {
    refresh();
    refreshTimer = setInterval(refresh, 15_000);
});

watch(visible, (isOpen) => {
    if (isOpen) open();
    else draft.value.password = '';
});

onUnmounted(() => clearInterval(refreshTimer));
</script>
