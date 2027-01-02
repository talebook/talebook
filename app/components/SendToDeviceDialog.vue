<template>
    <v-dialog
        :model-value="modelValue"
        persistent
        max-width="640"
        data-testid="send-to-device-dialog"
        @update:model-value="handleVisible"
    >
        <v-card>
            <v-card-title class="d-flex align-center pt-5 px-5">
                <v-avatar
                    color="primary"
                    variant="tonal"
                    size="40"
                    class="mr-3"
                >
                    <v-icon>mdi-devices</v-icon>
                </v-avatar>
                <div class="flex-grow-1 min-width-0">
                    <div class="text-h6">
                        {{ t('book.sendToDevice') }}
                    </div>
                    <div class="text-caption text-medium-emphasis text-truncate">
                        {{ bookTitle }}
                    </div>
                </div>
                <v-btn
                    icon="mdi-close"
                    variant="text"
                    :aria-label="t('common.close')"
                    :disabled="sending"
                    data-testid="send-device-close"
                    @click="closeDialog"
                />
            </v-card-title>
            <v-card-text class="px-5 pt-2">
                <p class="mb-4 text-body-2 text-medium-emphasis">
                    {{ t('messages.willSendFormat', { format }) }}
                </p>

                <v-progress-linear
                    v-if="devicesLoading"
                    indeterminate
                    color="primary"
                    class="mb-3"
                    data-testid="send-device-loading"
                />

                <v-alert
                    v-if="loadError"
                    type="error"
                    variant="tonal"
                    density="compact"
                    class="mb-3"
                    data-testid="send-device-load-error"
                >
                    <div class="d-flex align-center justify-space-between flex-wrap ga-2">
                        <span>{{ loadError }}</span>
                        <v-btn
                            variant="text"
                            size="small"
                            :disabled="devicesLoading"
                            data-testid="send-device-retry"
                            @click="loadDevices"
                        >
                            {{ t('book.retryLoadDevices') }}
                        </v-btn>
                    </div>
                </v-alert>

                <v-alert
                    v-else-if="!devicesLoading && deviceTypes.length === 0"
                    type="info"
                    variant="tonal"
                    density="compact"
                    data-testid="send-device-empty"
                >
                    {{ t('book.noEnabledDeviceTypes') }}
                </v-alert>

                <template v-else>
                    <v-select
                        v-model="selectedDeviceType"
                        data-testid="send-device-type"
                        :items="deviceTypes"
                        item-title="text"
                        item-value="value"
                        :label="t('book.deviceType') + ' *'"
                        variant="outlined"
                        density="compact"
                        :hint="selectedDeviceType ? '' : t('book.deviceTypeFirstHint')"
                        persistent-hint
                        :disabled="sending || devicesLoading"
                        @update:model-value="handleDeviceTypeChange"
                    />
                    <div
                        v-if="selectedDeviceType"
                        class="device-target mt-3"
                    >
                        <template v-if="isKindleDevice">
                            <v-select
                                v-if="kindleSavedDeviceItems.length > 0"
                                v-model="selectedSavedDevices"
                                data-testid="send-device-saved"
                                :items="kindleSavedDeviceItems"
                                item-title="title"
                                item-value="value"
                                multiple
                                chips
                                closable-chips
                                :label="t('book.savedDevices')"
                                variant="outlined"
                                density="compact"
                                :hint="t('book.savedDevicesHint')"
                                persistent-hint
                                :disabled="sending"
                            />
                            <v-textarea
                                v-model="kindleManualEmails"
                                data-testid="send-device-mailbox"
                                :label="t('book.kindleMailbox')"
                                variant="outlined"
                                density="compact"
                                rows="1"
                                auto-grow
                                max-rows="4"
                                placeholder="reader@kindle.com"
                                :hint="t('book.kindleMailboxesHint', { max: maxKindleTargets })"
                                persistent-hint
                                :disabled="sending"
                            />
                        </template>
                        <template v-else>
                            <v-select
                                v-if="matchingSavedDevices.length > 0"
                                v-model="selectedSavedDeviceOption"
                                data-testid="send-device-saved"
                                :items="savedDeviceItems"
                                item-title="title"
                                item-value="value"
                                :label="t('book.savedDevice')"
                                variant="outlined"
                                density="compact"
                                hide-details="auto"
                                :disabled="sending"
                                @update:model-value="handleSavedDeviceChange"
                            />
                            <div class="device-target__network">
                                <v-text-field
                                    v-model="deviceTarget.ip"
                                    data-testid="send-device-ip"
                                    :label="t('book.deviceIP') + ' *'"
                                    variant="outlined"
                                    density="compact"
                                    placeholder="192.168.1.100"
                                    hide-details="auto"
                                    :disabled="sending"
                                />
                                <v-text-field
                                    v-model="deviceTarget.port"
                                    data-testid="send-device-port"
                                    :label="t('book.devicePort') + ' *'"
                                    variant="outlined"
                                    density="compact"
                                    type="number"
                                    placeholder="8080"
                                    hide-details="auto"
                                    :disabled="sending"
                                />
                            </div>
                        </template>
                    </div>
                </template>

                <v-alert
                    v-if="sendError"
                    type="error"
                    variant="tonal"
                    density="compact"
                    class="mt-4"
                    data-testid="send-device-error"
                    role="alert"
                >
                    {{ sendError }}
                </v-alert>

                <div
                    v-if="results.length > 0"
                    class="mt-4"
                    data-testid="send-device-results"
                    aria-live="polite"
                >
                    <v-alert
                        :type="resultsAlertType"
                        variant="tonal"
                        density="compact"
                        class="mb-2"
                        data-testid="send-device-summary"
                    >
                        {{ summaryMessage }}
                    </v-alert>
                    <v-list
                        density="compact"
                        class="send-results-list rounded border"
                    >
                        <v-list-item
                            v-for="(result, index) in results"
                            :key="`${result.target || 'target'}-${index}`"
                            data-testid="send-device-result"
                            :data-status="result.status"
                        >
                            <template #prepend>
                                <v-icon
                                    :color="resultColor(result)"
                                    size="small"
                                >
                                    {{ resultIcon(result) }}
                                </v-icon>
                            </template>
                            <v-list-item-title class="text-body-2">
                                {{ result.target || t('book.kindleMailbox') }}
                            </v-list-item-title>
                            <v-list-item-subtitle class="text-caption">
                                {{ resultMessage(result) }}
                            </v-list-item-subtitle>
                            <template #append>
                                <v-chip
                                    size="x-small"
                                    :color="resultColor(result)"
                                    variant="tonal"
                                    data-testid="send-device-result-status"
                                >
                                    {{ resultStatusLabel(result) }}
                                </v-chip>
                            </template>
                        </v-list-item>
                    </v-list>
                </div>
            </v-card-text>
            <v-card-actions class="px-5 pb-4">
                <v-spacer />
                <v-btn
                    variant="text"
                    :disabled="sending"
                    @click="closeDialog"
                >
                    {{ results.length > 0 ? t('common.close') : t('common.cancel') }}
                </v-btn>
                <v-btn
                    color="primary"
                    variant="flat"
                    :loading="sending"
                    :disabled="!canSendToDevice"
                    data-testid="send-device-submit"
                    @click="sendToDevice"
                >
                    {{ t('common.send') }}
                </v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { useNuxtApp } from 'nuxt/app';
import { useI18n } from 'vue-i18n';

const MAX_KINDLE_TARGETS = 20;

const props = defineProps({
    modelValue: {
        type: Boolean,
        default: false,
    },
    bookId: {
        type: [Number, String],
        required: true,
    },
    bookTitle: {
        type: String,
        default: '',
    },
    format: {
        type: String,
        default: '',
    },
});

const emit = defineEmits(['update:modelValue']);

const { $backend, $alert } = useNuxtApp();
const { t } = useI18n();

const devices = ref([]);
const deviceTypes = ref([]);
const devicesLoading = ref(false);
const loadError = ref('');
const selectedDeviceType = ref('');
const selectedSavedDeviceOption = ref('temporary');
const selectedSavedDevices = ref([]);
const kindleManualEmails = ref('');
const deviceTarget = ref({
    ip: '',
    port: '',
    schema: 'http',
});
const sending = ref(false);
const sendError = ref('');
const results = ref([]);

const maxKindleTargets = MAX_KINDLE_TARGETS;

const isKindleDevice = computed(() => selectedDeviceType.value === 'kindle');

const matchingSavedDevices = computed(() => {
    return devices.value
        .map((device, index) => ({ device, index }))
        .filter(item => item.device.type === selectedDeviceType.value);
});

const kindleSavedDevices = computed(() => matchingSavedDevices.value.filter(item => item.device.type === 'kindle'));

const kindleSavedDeviceItems = computed(() => {
    return kindleSavedDevices.value.map(({ device, index }) => ({
        title: `${device.name || t('book.temporaryDevice')} · ${device.mailbox || ''}`,
        value: `saved-${index}`,
    }));
});

const savedDeviceItems = computed(() => {
    const items = matchingSavedDevices.value.map(({ device, index }) => {
        const target = device.type === 'kindle' ? device.mailbox : `${device.ip}:${device.port}`;
        return {
            title: `${device.name} · ${target}`,
            value: `saved-${index}`,
        };
    });
    return [...items, { title: t('book.temporaryDevice'), value: 'temporary' }];
});

const parseKindleEmails = (value) => {
    return String(value || '')
        .split(/[\s,;，；]+/)
        .map(item => item.trim())
        .filter(Boolean);
};

const kindleTargets = computed(() => {
    const saved = selectedSavedDevices.value
        .map((value) => {
            const index = Number.parseInt(String(value).replace('saved-', ''), 10);
            const device = devices.value[index];
            return device && device.type === 'kindle' ? String(device.mailbox || '').trim() : '';
        })
        .filter(Boolean);
    const manual = parseKindleEmails(kindleManualEmails.value);
    const seen = new Set();
    const targets = [];
    for (const target of [...saved, ...manual]) {
        const key = target.toLowerCase();
        if (!key || seen.has(key)) continue;
        seen.add(key);
        targets.push(target);
    }
    return targets;
});

const kindleTargetsTooMany = computed(() => kindleTargets.value.length > MAX_KINDLE_TARGETS);

const canSendToDevice = computed(() => {
    if (sending.value || !selectedDeviceType.value) return false;
    if (isKindleDevice.value) {
        return kindleTargets.value.length > 0 && !kindleTargetsTooMany.value;
    }
    return !!(deviceTarget.value.ip.trim() && String(deviceTarget.value.port).trim());
});

const failedResults = computed(() => results.value.filter(item => item.status === 'failed'));
const succeededResults = computed(() => results.value.filter(item => item.status !== 'failed'));

const resultsAlertType = computed(() => {
    if (failedResults.value.length === 0) return 'success';
    if (succeededResults.value.length > 0) return 'warning';
    return 'error';
});

const summaryMessage = computed(() => {
    if (failedResults.value.length === 0) {
        return t('book.sendToDeviceAllQueued', { count: succeededResults.value.length });
    }
    if (succeededResults.value.length === 0) {
        return t('book.sendToDeviceAllFailed', { count: failedResults.value.length });
    }
    return t('book.sendToDevicePartialSummary', {
        success: succeededResults.value.length,
        failed: failedResults.value.length,
    });
});

const resultStatusLabel = (result) => {
    if (result.status === 'queued') return t('book.resultQueued');
    if (result.status === 'converting') return t('book.resultConverting');
    return t('book.resultFailed');
};

const resultColor = (result) => {
    if (result.status === 'queued') return 'success';
    if (result.status === 'converting') return 'info';
    return 'error';
};

const resultIcon = (result) => {
    if (result.status === 'queued') return 'mdi-check-circle-outline';
    if (result.status === 'converting') return 'mdi-progress-clock';
    return 'mdi-alert-circle-outline';
};

const resultMessage = (result) => result.msg || resultStatusLabel(result);

const resetDeviceTarget = () => {
    deviceTarget.value = {
        ip: '',
        port: '',
        schema: 'http',
    };
};

const resetDialogState = () => {
    selectedDeviceType.value = '';
    selectedSavedDeviceOption.value = 'temporary';
    selectedSavedDevices.value = [];
    kindleManualEmails.value = '';
    resetDeviceTarget();
    sendError.value = '';
    results.value = [];
    loadError.value = '';
};

const handleSavedDeviceChange = (option) => {
    selectedSavedDeviceOption.value = option || 'temporary';
    resetDeviceTarget();

    if (selectedSavedDeviceOption.value === 'temporary') {
        const type = deviceTypes.value.find(item => item.value === selectedDeviceType.value);
        if (!isKindleDevice.value && type?.default_port) {
            deviceTarget.value.port = String(type.default_port);
        }
        return;
    }

    const deviceIndex = Number.parseInt(selectedSavedDeviceOption.value.replace('saved-', ''), 10);
    const device = devices.value[deviceIndex];
    if (!device || device.type !== selectedDeviceType.value) {
        selectedSavedDeviceOption.value = 'temporary';
        return;
    }
    deviceTarget.value = {
        ip: device.ip || '',
        port: device.port ? String(device.port) : '',
        schema: device.schema || 'http',
    };
};

const handleDeviceTypeChange = (deviceType) => {
    selectedDeviceType.value = deviceType || '';
    selectedSavedDevices.value = [];
    sendError.value = '';
    results.value = [];
    resetDeviceTarget();
    if (!selectedDeviceType.value) {
        selectedSavedDeviceOption.value = 'temporary';
        return;
    }
    if (isKindleDevice.value) {
        selectedSavedDeviceOption.value = 'temporary';
        return;
    }
    const firstSaved = matchingSavedDevices.value[0];
    selectedSavedDeviceOption.value = firstSaved ? `saved-${firstSaved.index}` : 'temporary';
    handleSavedDeviceChange(selectedSavedDeviceOption.value);
};

const loadDevices = async () => {
    devicesLoading.value = true;
    loadError.value = '';
    try {
        const rsp = await $backend('/user/devices');
        if (!rsp || rsp.err !== 'ok') {
            throw new Error(rsp?.msg || t('book.loadDevicesFailed'));
        }
        devices.value = Array.isArray(rsp.devices) ? rsp.devices : [];
        deviceTypes.value = Array.isArray(rsp.device_types) ? rsp.device_types : [];
        if (!deviceTypes.value.some(item => item.value === selectedDeviceType.value)) {
            selectedDeviceType.value = '';
            selectedSavedDeviceOption.value = 'temporary';
            selectedSavedDevices.value = [];
            resetDeviceTarget();
        }
    } catch (error) {
        console.error('Failed to load user devices:', error);
        loadError.value = error?.message || t('book.loadDevicesFailed');
    } finally {
        devicesLoading.value = false;
    }
};

const handleVisible = (visible) => {
    if (!visible) closeDialog();
};

const closeDialog = () => {
    if (sending.value) return;
    emit('update:modelValue', false);
    resetDialogState();
};

const sendToDevice = async () => {
    if (!canSendToDevice.value) {
        if (isKindleDevice.value && kindleTargetsTooMany.value) {
            sendError.value = t('book.kindleTargetsTooMany', { max: MAX_KINDLE_TARGETS });
        } else if (isKindleDevice.value) {
            sendError.value = t('book.kindleMailboxRequired');
        } else if ($alert) {
            $alert('error', t('book.completeDeviceInfo'));
        }
        return;
    }

    sending.value = true;
    sendError.value = '';
    results.value = [];
    try {
        const selectedType = deviceTypes.value.find(item => item.value === selectedDeviceType.value);
        let requestBody;
        if (isKindleDevice.value) {
            requestBody = {
                device_type: selectedDeviceType.value,
                mailboxes: kindleTargets.value,
            };
        } else {
            const url = `${deviceTarget.value.schema || 'http'}://${deviceTarget.value.ip.trim()}:${deviceTarget.value.port}`;
            requestBody = {
                device_type: selectedDeviceType.value,
                device_url: url,
            };
        }

        const response = await $backend(`/book/${props.bookId}/send_to_device`, {
            method: 'POST',
            body: JSON.stringify(requestBody),
        });

        const responseResults = Array.isArray(response?.results) ? response.results : [];
        if (responseResults.length > 0) {
            results.value = responseResults;
        }

        if (response.err === 'ok' && failedResults.value.length === 0) {
            if (isKindleDevice.value && results.value.length > 1) {
                return;
            }
            const deviceIndex = selectedSavedDeviceOption.value.startsWith('saved-')
                ? Number.parseInt(selectedSavedDeviceOption.value.replace('saved-', ''), 10)
                : -1;
            const savedDevice = deviceIndex >= 0 ? devices.value[deviceIndex] : null;
            const deviceName = isKindleDevice.value
                ? kindleTargets.value[0]
                : (savedDevice?.name || selectedType?.text || t('book.temporaryDevice'));
            if ($alert) $alert('success', t('book.sendToDeviceSuccess', { deviceName }));
            sending.value = false;
            closeDialog();
            return;
        }

        if (isKindleDevice.value && results.value.length > 0) {
            return;
        }

        sendError.value = response.msg || t('book.sendFailed');
        if (!isKindleDevice.value && $alert) {
            $alert('error', sendError.value);
        }
    } catch (error) {
        sendError.value = t('book.sendRetry');
        if ($alert) $alert('error', sendError.value);
    } finally {
        sending.value = false;
    }
};

watch(
    () => props.modelValue,
    async (visible) => {
        if (!visible) {
            resetDialogState();
            return;
        }
        resetDialogState();
        await loadDevices();
    },
    { immediate: true },
);
</script>

<style scoped>
.device-target {
    display: grid;
    gap: 12px;
}

.device-target__network {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(120px, .38fr);
    gap: 12px;
}

.send-results-list {
    background: transparent;
}

@media (max-width: 599px) {
    .device-target__network {
        grid-template-columns: 1fr;
    }
}
</style>
