<template>
    <v-card
        flat
        class="kobo-card px-2 pb-2 pt-6"
        data-testid="kobo-setup-card"
    >
        <div class="kobo-card__header">
            <div>
                <h2 class="text-h6">
                    {{ t('kobo.title') }}
                </h2>
                <p class="text-body-2 text-medium-emphasis mb-0">
                    {{ t('kobo.description') }}
                </p>
            </div>
            <v-chip
                v-if="token"
                color="success"
                size="small"
                variant="tonal"
            >
                {{ t('kobo.active') }}
            </v-chip>
        </div>

        <v-alert
            v-if="!enabled"
            type="info"
            variant="tonal"
            density="compact"
            class="mt-4"
        >
            {{ t('kobo.disabled') }}
        </v-alert>
        <v-alert
            v-else-if="loadError"
            type="error"
            variant="tonal"
            density="compact"
            class="mt-4"
            data-testid="kobo-load-error"
        >
            <div class="d-flex flex-wrap align-center ga-3">
                <span>{{ loadError }}</span>
                <v-btn
                    size="small"
                    variant="tonal"
                    data-testid="kobo-retry"
                    @click="loadEndpoint"
                >
                    {{ t('kobo.retry') }}
                </v-btn>
            </div>
        </v-alert>
        <v-progress-linear
            v-else-if="loading"
            indeterminate
            class="mt-4"
        />
        <template v-else>
            <p
                v-if="!token"
                class="text-body-2 text-medium-emphasis mt-4"
            >
                {{ t('kobo.intro') }}
            </p>
            <v-btn
                v-if="!token"
                color="primary"
                :loading="working"
                data-testid="kobo-generate"
                @click="generateEndpoint"
            >
                {{ t('kobo.generate') }}
            </v-btn>
            <template v-else>
                <div class="kobo-url mt-4">
                    <code data-testid="kobo-endpoint">{{ endpointUrl }}</code>
                    <v-btn
                        icon
                        size="small"
                        :aria-label="t('kobo.copy')"
                        data-testid="kobo-copy-icon"
                        @click="copyEndpoint"
                    >
                        <v-icon>mdi-content-copy</v-icon>
                    </v-btn>
                </div>
                <p class="text-body-2 mt-3 mb-1">
                    {{ t('kobo.setupHint') }}
                </p>
                <ol class="kobo-steps text-body-2">
                    <li>{{ t('kobo.steps.findConfig') }}</li>
                    <li>{{ t('kobo.steps.addEndpoint') }}</li>
                    <li>{{ t('kobo.steps.reconnect') }}</li>
                </ol>
                <pre class="kobo-config">[ApplicationPreferences]
api_endpoint={{ endpointUrl }}</pre>
                <p class="text-caption text-medium-emphasis">
                    {{ t('kobo.notesHint') }}
                </p>
                <div class="d-flex flex-wrap ga-2">
                    <v-btn
                        variant="tonal"
                        prepend-icon="mdi-content-copy"
                        data-testid="kobo-copy"
                        @click="copyEndpoint"
                    >
                        {{ t('kobo.copy') }}
                    </v-btn>
                    <v-btn
                        variant="tonal"
                        color="warning"
                        prepend-icon="mdi-refresh"
                        data-testid="kobo-reset"
                        @click="resetDialog = true"
                    >
                        {{ t('kobo.reset') }}
                    </v-btn>
                </div>
                <p
                    v-if="deviceCount"
                    class="text-caption text-medium-emphasis mt-2 mb-0"
                >
                    {{ t('kobo.deviceCount', { count: deviceCount }) }}
                </p>
            </template>
        </template>

        <v-dialog
            v-model="resetDialog"
            max-width="440"
        >
            <v-card :title="t('kobo.resetTitle')">
                <v-card-text>{{ t('kobo.resetConfirm') }}</v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn @click="resetDialog = false">
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        color="warning"
                        :loading="working"
                        data-testid="kobo-reset-confirm"
                        @click="resetEndpoint"
                    >
                        {{ t('kobo.reset') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </v-card>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useNuxtApp } from 'nuxt/app';
import { useI18n } from 'vue-i18n';

const { $backend, $alert } = useNuxtApp();
const { t } = useI18n();

const enabled = ref(true);
const token = ref(null);
const endpointPath = ref(null);
const deviceCount = ref(0);
const loading = ref(true);
const loadError = ref('');
const working = ref(false);
const resetDialog = ref(false);
const origin = ref('');

const endpointUrl = computed(() => {
    if (!endpointPath.value) return '';
    if (!origin.value) return endpointPath.value;
    try {
        return new URL(endpointPath.value, origin.value).href;
    } catch {
        return endpointPath.value;
    }
});

function applyPayload(data) {
    enabled.value = data.enabled !== false;
    token.value = data.token || null;
    endpointPath.value = data.endpoint_path || null;
    deviceCount.value = data.device_count || 0;
}

async function loadEndpoint() {
    loading.value = true;
    loadError.value = '';
    try {
        const data = await $backend('/user/kobo');
        if (data.err === 'ok') applyPayload(data);
        else loadError.value = data.msg || t('kobo.loadFailed');
    } catch (error) {
        console.error(error);
        loadError.value = t('kobo.loadFailed');
    } finally {
        loading.value = false;
    }
}

async function generateEndpoint() {
    working.value = true;
    try {
        const data = await $backend('/user/kobo', { method: 'POST', body: '{}' });
        if (data.err === 'ok') {
            applyPayload(data);
            $alert?.('success', t('kobo.generated'));
        } else {
            $alert?.('error', data.msg || t('kobo.generateFailed'));
        }
    } catch (error) {
        console.error(error);
        $alert?.('error', t('kobo.generateFailed'));
    } finally {
        working.value = false;
    }
}

async function resetEndpoint() {
    working.value = true;
    try {
        const data = await $backend('/user/kobo', { method: 'DELETE' });
        if (data.err === 'ok') {
            applyPayload({ enabled: enabled.value, token: null, endpoint_path: null, device_count: 0 });
            resetDialog.value = false;
            $alert?.('success', t('kobo.resetDone'));
        } else {
            $alert?.('error', data.msg || t('kobo.resetFailed'));
        }
    } catch (error) {
        console.error(error);
        $alert?.('error', t('kobo.resetFailed'));
    } finally {
        working.value = false;
    }
}

async function copyEndpoint() {
    if (!endpointUrl.value || !import.meta.client) return;
    try {
        await navigator.clipboard.writeText(endpointUrl.value);
        $alert?.('success', t('kobo.copied'));
    } catch (error) {
        console.error(error);
        $alert?.('error', t('kobo.copyFailed'));
    }
}

onMounted(() => {
    origin.value = window.location.origin;
    loadEndpoint();
});
</script>

<style scoped>
.kobo-card__header {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
}

.kobo-url {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 12px;
    border: 1px solid rgba(var(--v-border-color), 0.16);
    border-radius: 10px;
    background: rgba(var(--v-theme-on-surface), 0.03);
}

.kobo-url code {
    min-width: 0;
    overflow-wrap: anywhere;
    font-size: 0.84rem;
}

.kobo-steps {
    padding-inline-start: 20px;
    line-height: 1.7;
}

.kobo-config {
    padding: 10px 12px;
    overflow-x: auto;
    border-radius: 10px;
    background: rgba(var(--v-theme-on-surface), 0.06);
    font-size: 0.8rem;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
</style>
