<template>
    <v-dialog
        :model-value="modelValue"
        max-width="760"
        scrollable
        persistent
        @update:model-value="emit('update:modelValue', $event)"
    >
        <v-card class="assistant-card">
            <v-card-title class="d-flex align-center px-5 pt-4 pb-2">
                <v-avatar
                    color="primary"
                    size="38"
                    variant="tonal"
                    class="mr-3"
                >
                    <v-icon>mdi-robot-outline</v-icon>
                </v-avatar>
                <div class="flex-grow-1">
                    <div class="text-subtitle-1 font-weight-bold">
                        {{ t('aiAssistant.title') }}
                    </div>
                    <div class="text-caption text-medium-emphasis">
                        {{ t('aiAssistant.subtitle') }}
                    </div>
                </div>
                <v-btn
                    icon
                    variant="text"
                    :aria-label="t('common.close')"
                    data-testid="assistant-close"
                    @click="closeDialog"
                >
                    <v-icon>mdi-close</v-icon>
                </v-btn>
            </v-card-title>

            <v-divider />

            <v-card-text
                ref="scrollContainer"
                class="assistant-messages px-5 py-4"
                role="log"
                aria-live="polite"
            >
                <v-alert
                    v-if="showUnconfiguredBanner"
                    type="info"
                    density="compact"
                    variant="tonal"
                    class="mb-3"
                    data-testid="assistant-unconfigured-banner"
                >
                    {{ t('aiAssistant.unconfiguredHint') }}
                </v-alert>

                <div
                    v-if="messages.length === 0"
                    class="assistant-empty text-center py-10"
                >
                    <v-icon
                        size="56"
                        color="primary"
                        class="mb-3"
                    >
                        mdi-chat-processing-outline
                    </v-icon>
                    <div class="text-subtitle-1 mb-1">
                        {{ t('aiAssistant.emptyTitle') }}
                    </div>
                    <div class="text-body-2 text-medium-emphasis">
                        {{ t('aiAssistant.emptyHint') }}
                    </div>
                </div>

                <div
                    v-for="message in messages"
                    :key="message.id"
                    class="assistant-message mb-4"
                    :class="'assistant-message--' + message.role"
                    :data-role="message.role"
                >
                    <div class="text-caption text-medium-emphasis mb-1">
                        {{ message.role === 'user' ? t('aiAssistant.you') : t('aiAssistant.assistant') }}
                    </div>

                    <div
                        v-if="message.toolCalls && message.toolCalls.length > 0"
                        class="d-flex flex-wrap ga-2 mb-2"
                    >
                        <v-chip
                            v-for="call in message.toolCalls"
                            :key="call.callId || call.tool"
                            size="small"
                            :color="toolColor(call.status)"
                            :variant="call.status === 'error' ? 'flat' : 'tonal'"
                            :prepend-icon="toolIcon(call.status)"
                            :title="call.message || call.summary || ''"
                        >
                            {{ toolStatusLabel(call) }}
                        </v-chip>
                    </div>

                    <v-sheet
                        v-if="message.content"
                        class="assistant-bubble pa-3"
                        :color="message.role === 'user' ? 'primary' : undefined"
                        :theme="message.role === 'user' ? 'dark' : undefined"
                        rounded="lg"
                    >
                        <span class="assistant-content">{{ message.content }}</span>
                        <span
                            v-if="message.streaming"
                            class="assistant-cursor"
                            aria-hidden="true"
                        />
                    </v-sheet>
                    <div
                        v-else-if="message.streaming"
                        class="text-body-2 text-medium-emphasis assistant-pending"
                    >
                        <v-progress-circular
                            indeterminate
                            size="16"
                            width="2"
                            class="mr-2"
                        />
                        {{ t('aiAssistant.thinking') }}
                    </div>

                    <v-alert
                        v-if="message.confirmation"
                        type="warning"
                        variant="tonal"
                        density="comfortable"
                        class="mt-2"
                        data-testid="assistant-confirmation"
                    >
                        <div class="font-weight-medium mb-1">
                            {{ t('aiAssistant.confirmationTitle') }}
                        </div>
                        <div class="text-body-2 mb-3">
                            {{ message.confirmation.impact }}
                        </div>
                        <div class="d-flex ga-2">
                            <v-btn
                                size="small"
                                color="warning"
                                variant="flat"
                                :disabled="message.confirmation.resolved"
                                data-testid="assistant-confirm-approve"
                                @click="answerConfirmation(message, true)"
                            >
                                {{ t('aiAssistant.confirmApprove') }}
                            </v-btn>
                            <v-btn
                                size="small"
                                variant="text"
                                :disabled="message.confirmation.resolved"
                                data-testid="assistant-confirm-cancel"
                                @click="answerConfirmation(message, false)"
                            >
                                {{ t('aiAssistant.confirmCancel') }}
                            </v-btn>
                        </div>
                    </v-alert>

                    <v-alert
                        v-if="message.hint"
                        type="info"
                        variant="tonal"
                        density="compact"
                        class="mt-2"
                        data-testid="assistant-hint"
                    >
                        {{ message.hint }}
                    </v-alert>

                    <v-alert
                        v-if="message.error"
                        type="error"
                        variant="tonal"
                        density="compact"
                        class="mt-2"
                        data-testid="assistant-error"
                    >
                        <div>{{ message.error }}</div>
                        <v-btn
                            v-if="message.errorCode === 'assistant.unconfigured'"
                            size="small"
                            variant="text"
                            class="mt-1"
                            @click="closeDialog"
                        >
                            {{ t('common.close') }}
                        </v-btn>
                    </v-alert>

                    <div
                        v-if="message.role === 'assistant' && message.content && !message.streaming"
                        class="d-flex align-center ga-1 mt-1"
                    >
                        <v-btn
                            size="x-small"
                            variant="text"
                            :prepend-icon="copiedId === message.id ? 'mdi-check' : 'mdi-content-copy'"
                            data-testid="assistant-copy"
                            @click="copyMessage(message)"
                        >
                            {{ copiedId === message.id ? t('aiAssistant.copied') : t('aiAssistant.copy') }}
                        </v-btn>
                    </div>
                </div>
            </v-card-text>

            <v-divider />

            <v-card-actions class="px-5 py-3 flex-wrap ga-2">
                <v-btn
                    v-if="lastUserText && !streaming"
                    size="small"
                    variant="text"
                    prepend-icon="mdi-refresh"
                    data-testid="assistant-retry"
                    @click="retryLast"
                >
                    {{ t('aiAssistant.retry') }}
                </v-btn>
                <v-spacer />
                <v-textarea
                    v-model="draft"
                    class="assistant-input flex-grow-1"
                    density="compact"
                    hide-details
                    rows="1"
                    auto-grow
                    max-rows="4"
                    :disabled="streaming"
                    :placeholder="t('aiAssistant.inputPlaceholder')"
                    :aria-label="t('aiAssistant.inputPlaceholder')"
                    data-testid="assistant-input"
                    @keydown.enter.exact.prevent="sendMessage"
                />
                <v-btn
                    color="primary"
                    variant="flat"
                    :loading="streaming"
                    :disabled="!canSend"
                    data-testid="assistant-send"
                    @click="sendMessage"
                >
                    {{ t('aiAssistant.send') }}
                </v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from '#i18n';
import { useMainStore } from '@/stores/main';
import { withBasePath } from '@/utils/base-path';

const props = defineProps({
    modelValue: { type: Boolean, default: false },
});
const emit = defineEmits(['update:modelValue']);

const { t } = useI18n();
const store = useMainStore();

const draft = ref('');
const messages = ref([]);
const streaming = ref(false);
const copiedId = ref('');
const scrollContainer = ref(null);
const lastUserText = ref('');
let socket = null;
let socketContextReady = false;
let openPromise = null;
let nextMessageId = 1;
let pingTimer = null;
const PING_INTERVAL_MS = 30000;

function startPing() {
    if (pingTimer || !socket || socket.readyState !== 1) {
        return;
    }
    pingTimer = setInterval(() => {
        if (socket && socket.readyState === 1) {
            socket.send(JSON.stringify({ type: 'ping' }));
        }
    }, PING_INTERVAL_MS);
}

function stopPing() {
    if (pingTimer) {
        clearInterval(pingTimer);
        pingTimer = null;
    }
}

const canSend = computed(() => draft.value.trim().length > 0 && !streaming.value);
const showUnconfiguredBanner = computed(() => store.sys.ai_assistant_configured === false);

function newId() {
    nextMessageId += 1;
    return 'msg-' + nextMessageId;
}

function scrollToBottom() {
    nextTick(() => {
        const el = scrollContainer.value?.$el || scrollContainer.value;
        const reducedMotion = typeof window.matchMedia === 'function'
            && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        if (el && typeof el.scrollTo === 'function') {
            el.scrollTo({ top: el.scrollHeight, behavior: reducedMotion ? 'auto' : 'smooth' });
        } else if (el) {
            el.scrollTop = el.scrollHeight;
        }
    });
}

function socketUrl() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return protocol + '//' + window.location.host + withBasePath('/api/assistant/ws');
}

function closeSocket() {
    stopPing();
    socketContextReady = false;
    openPromise = null;
    if (socket) {
        const current = socket;
        socket = null;
        current.onopen = null;
        current.onmessage = null;
        current.onerror = null;
        current.onclose = null;
        try {
            current.close();
        } catch (err) {
            // 忽略关闭已断开连接时的异常
        }
    }
}

function ensureSocket() {
    if (socket && socket.readyState === 1) {
        return Promise.resolve(socket);
    }
    if (openPromise) {
        return openPromise;
    }
    openPromise = new Promise((resolve, reject) => {
        let ws;
        try {
            ws = new WebSocket(socketUrl());
        } catch (err) {
            openPromise = null;
            reject(err);
            return;
        }
        socket = ws;
        let settled = false;
        ws.onopen = () => {
            settled = true;
            resolve(ws);
            startPing();
        };
        ws.onmessage = (event) => {
            let data;
            try {
                data = JSON.parse(event.data);
            } catch (err) {
                return;
            }
            handleEvent(data);
        };
        ws.onerror = () => {
            if (!settled) {
                settled = true;
                openPromise = null;
                reject(new Error('socket error'));
            }
        };
        ws.onclose = (event) => {
            if (socket === ws) {
                socket = null;
            }
            stopPing();
            openPromise = null;
            socketContextReady = false;
            if (!settled) {
                settled = true;
                reject(new Error('socket closed: ' + event.code));
                return;
            }
            handleDisconnect(event);
        };
    });
    return openPromise;
}

function handleDisconnect(event) {
    if (event?.code === 4403 || event?.code === 4401) {
        emit('update:modelValue', false);
        if (typeof store.loadUserInfo === 'function') {
            store.loadUserInfo();
        }
    }
    if (!streaming.value) {
        return;
    }
    const current = currentAssistantMessage();
    if (current) {
        current.streaming = false;
        current.confirmation = null;
        let message = t('aiAssistant.errors.network');
        let code = 'assistant.network';
        if (event?.code === 4401) {
            message = t('aiAssistant.errors.loginRequired');
            code = 'assistant.unauthorized';
        } else if (event?.code === 4403) {
            message = t('aiAssistant.errors.disabled');
            code = 'assistant.disabled';
        }
        if (!current.content) {
            current.error = message;
            current.errorCode = code;
        } else {
            current.hint = message;
        }
    }
    streaming.value = false;
}

function currentAssistantMessage() {
    for (let i = messages.value.length - 1; i >= 0; i -= 1) {
        if (messages.value[i].role === 'assistant') {
            return messages.value[i];
        }
    }
    return null;
}

function handleEvent(event) {
    if (!event || typeof event !== 'object') {
        return;
    }
    const current = currentAssistantMessage();
    if (event.type === 'start') {
        return;
    }
    if (event.type === 'pong') {
        // 服务端 ping 应答；对话本身不受影响。
        return;
    }
    if (event.type === 'delta') {
        if (!current) {
            return;
        }
        if (event.channel === 'thinking') {
            return;
        }
        current.content = (current.content || '') + (event.content || '');
        scrollToBottom();
        return;
    }
    if (event.type === 'tool_status') {
        if (!current) {
            return;
        }
        const tool = current.toolCalls.find((call) => call.callId === event.call_id)
            || current.toolCalls.find((call) => call.tool === event.tool && call.status === 'running');
        if (tool) {
            tool.status = event.status;
            tool.message = event.message || tool.message || '';
            tool.summary = event.summary || tool.summary || '';
        } else {
            current.toolCalls.push({
                callId: event.call_id,
                tool: event.tool,
                status: event.status,
                message: event.message || '',
                summary: event.summary || '',
            });
        }
        return;
    }
    if (event.type === 'confirmation_required') {
        if (!current) {
            return;
        }
        current.confirmation = {
            requestId: event.request_id,
            tool: event.tool,
            impact: event.impact || '',
            resolved: false,
        };
        scrollToBottom();
        return;
    }
    if (event.type === 'done') {
        if (!current) {
            return;
        }
        if (event.content) {
            current.content = event.content;
        }
        current.streaming = false;
        current.truncated = Boolean(event.truncated);
        current.hint = event.hint || null;
        current.confirmation = null;
        if (event.error && !current.content) {
            current.error = t('aiAssistant.errors.toolFailed');
        }
        streaming.value = false;
        scrollToBottom();
        return;
    }
    if (event.type === 'error') {
        if (!current) {
            return;
        }
        current.streaming = false;
        current.confirmation = null;
        current.errorCode = event.code || 'assistant.error';
        current.error = event.message || t('aiAssistant.errors.generic');
        if (event.code === 'assistant.disabled') {
            closeSocket();
            emit('update:modelValue', false);
        }
        streaming.value = false;
        scrollToBottom();
    }
}

async function sendPayload(payload) {
    try {
        const ws = await ensureSocket();
        if (ws.readyState !== 1) {
            throw new Error('socket not open');
        }
        ws.send(JSON.stringify(payload));
        socketContextReady = true;
    } catch (err) {
        const current = currentAssistantMessage();
        if (current) {
            current.streaming = false;
            current.error = t('aiAssistant.errors.network');
            current.errorCode = 'assistant.network';
        }
        streaming.value = false;
    }
}

function sendMessage() {
    const text = draft.value.trim();
    if (!text || streaming.value) {
        return;
    }
    draft.value = '';
    lastUserText.value = text;
    messages.value.push({ id: newId(), role: 'user', content: text, toolCalls: [] });
    const assistant = {
        id: newId(),
        role: 'assistant',
        content: '',
        toolCalls: [],
        streaming: true,
        hint: null,
        error: null,
        errorCode: null,
        confirmation: null,
    };
    messages.value.push(assistant);
    streaming.value = true;
    scrollToBottom();
    sendPayload({ type: 'chat', message: text });
}

function retryLast() {
    if (!lastUserText.value || streaming.value) {
        return;
    }
    let lastUserIndex = -1;
    for (let index = messages.value.length - 1; index >= 0; index -= 1) {
        if (messages.value[index].role === 'user') {
            lastUserIndex = index;
            break;
        }
    }
    if (lastUserIndex < 0) {
        return;
    }
    messages.value = messages.value.slice(0, lastUserIndex + 1);
    messages.value.push({
        id: newId(),
        role: 'assistant',
        content: '',
        toolCalls: [],
        streaming: true,
        hint: null,
        error: null,
        errorCode: null,
        confirmation: null,
    });
    streaming.value = true;
    const payload = socketContextReady
        ? { type: 'retry' }
        : { type: 'chat', message: lastUserText.value };
    sendPayload(payload);
}

function answerConfirmation(message, approved) {
    if (!message.confirmation || message.confirmation.resolved) {
        return;
    }
    const requestId = message.confirmation.requestId;
    message.confirmation.resolved = true;
    if (socket && socket.readyState === 1) {
        socket.send(JSON.stringify({ type: 'confirm', request_id: requestId, approved }));
    }
}

async function copyMessage(message) {
    if (!message.content) {
        return;
    }
    try {
        await navigator.clipboard.writeText(message.content);
        copiedId.value = message.id;
        setTimeout(() => {
            if (copiedId.value === message.id) {
                copiedId.value = '';
            }
        }, 1500);
    } catch (err) {
        // 剪贴板不可用时保持静默，不影响对话
    }
}

function toolIcon(status) {
    if (status === 'done') return 'mdi-check-circle';
    if (status === 'error') return 'mdi-alert-circle';
    if (status === 'cancelled') return 'mdi-cancel';
    if (status === 'pending_confirmation') return 'mdi-help-circle';
    return 'mdi-progress-clock';
}

function toolColor(status) {
    if (status === 'done') return 'success';
    if (status === 'error') return 'error';
    if (status === 'cancelled') return 'grey';
    if (status === 'pending_confirmation') return 'warning';
    return 'primary';
}

function toolStatusLabel(call) {
    if (call.status === 'error' && call.message) {
        return call.message;
    }
    const labels = {
        running: t('aiAssistant.toolRunning'),
        done: t('aiAssistant.toolDone'),
        error: t('aiAssistant.toolError'),
        cancelled: t('aiAssistant.toolCancelled'),
        pending_confirmation: t('aiAssistant.toolPending'),
    };
    const status = labels[call.status] || call.status;
    return call.tool + ' · ' + status;
}

function closeDialog() {
    closeSocket();
    emit('update:modelValue', false);
}

watch(() => props.modelValue, (open) => {
    if (!open) {
        streaming.value = false;
        closeSocket();
    }
});

watch(
    () => [store.user.is_login, store.sys.ai_assistant_enabled],
    ([loggedIn, enabled]) => {
        if (!loggedIn || !enabled) {
            closeSocket();
            if (props.modelValue) {
                emit('update:modelValue', false);
            }
        }
    },
);

onBeforeUnmount(() => {
    closeSocket();
    stopPing();
});

defineExpose({ closeSocket });
</script>

<style scoped>
.assistant-card {
    display: flex;
    flex-direction: column;
    max-height: 86vh;
}

.assistant-messages {
    height: 56vh;
    overflow-y: auto;
}

.assistant-bubble {
    white-space: pre-wrap;
    word-break: break-word;
    line-height: 1.55;
}

.assistant-message--user .assistant-bubble {
    max-width: 88%;
}

.assistant-content {
    white-space: pre-wrap;
}

.assistant-cursor {
    display: inline-block;
    width: 7px;
    height: 1em;
    margin-left: 2px;
    vertical-align: text-bottom;
    background: currentColor;
}

@media (prefers-reduced-motion: no-preference) {
    .assistant-cursor {
        animation: assistant-blink 1s steps(2, start) infinite;
    }

    @keyframes assistant-blink {
        to {
            visibility: hidden;
        }
    }
}

.assistant-input {
    min-width: 180px;
    max-width: 520px;
}
</style>
