<template>
    <div>
        <v-dialog
            :model-value="internalValue"
            persistent
            max-width="900"
            data-testid="share-dialog"
            @update:model-value="internalValue = $event"
        >
            <v-card class="share-dialog-card">
                <v-card-title class="d-flex align-center pt-5 px-6">
                    <v-avatar
                        color="primary"
                        variant="tonal"
                        size="40"
                        class="mr-3"
                    >
                        <v-icon>mdi-cloud-outline</v-icon>
                    </v-avatar>
                    <div class="flex-grow-1">
                        <div>{{ t('share.dialogTitle') }}</div>
                        <div class="text-caption text-medium-emphasis font-weight-regular">
                            {{ book.title }}
                        </div>
                    </div>
                    <v-btn
                        icon="mdi-close"
                        variant="text"
                        :aria-label="t('common.close')"
                        :disabled="submitting || cancelling"
                        @click="internalValue = false"
                    />
                </v-card-title>

                <v-card-text class="px-6 pt-4">
                    <div
                        v-if="isPrivateBook"
                        class="share-dialog-private text-caption mb-3 d-flex align-center ga-1 text-warning"
                        data-testid="share-private-hint"
                        role="status"
                    >
                        <v-icon
                            size="small"
                            color="warning"
                        >
                            mdi-alert-circle-outline
                        </v-icon>
                        <span>{{ t('share.privateBookHint') }}</span>
                    </div>
                    <v-row>
                        <v-col
                            cols="12"
                            md="5"
                        >
                            <ShareCardView
                                :image-url="cardImageUrl"
                                :generating="cardGenerating"
                                :alt="cardAlt"
                            />
                            <div
                                v-if="cardImageUrl && !cardGenerating"
                                class="text-center mt-3"
                            >
                                <v-btn
                                    variant="text"
                                    color="primary"
                                    data-testid="share-card-download"
                                    @click="downloadCard"
                                >
                                    <v-icon start>
                                        mdi-download
                                    </v-icon>
                                    {{ t('share.downloadShareCard') }}
                                </v-btn>
                            </div>
                        </v-col>

                        <v-col
                            cols="12"
                            md="7"
                        >
                            <v-progress-linear
                                v-if="loading"
                                indeterminate
                                color="primary"
                            />
                            <template v-else>
                                <div
                                    v-if="hint"
                                    class="share-dialog-hint text-caption mb-2 d-flex align-center ga-1"
                                    :class="hintType === 'error' ? 'text-error' : 'text-success'"
                                    role="status"
                                >
                                    <v-icon
                                        size="small"
                                        :color="hintType"
                                    >
                                        {{ hintType === 'error' ? 'mdi-alert-circle-outline' : 'mdi-check-circle-outline' }}
                                    </v-icon>
                                    <span>{{ hint }}</span>
                                </div>

                                <div
                                    v-if="share && !isActive"
                                    class="share-dialog-inactive text-caption mb-3 d-flex align-center flex-wrap ga-2"
                                    data-testid="share-inactive-state"
                                    role="status"
                                >
                                    <v-chip
                                        size="x-small"
                                        color="orange-darken-4"
                                        variant="flat"
                                    >
                                        {{ t('share.state.' + share.state) }}
                                    </v-chip>
                                    <span>{{ t('share.recreateHint') }}</span>
                                </div>

                                <template v-if="isActive">
                                    <v-text-field
                                        :model-value="shareUrl"
                                        :label="t('share.link')"
                                        readonly
                                        variant="outlined"
                                        density="compact"
                                        data-testid="share-link"
                                        @focus="$event.target.select()"
                                    >
                                        <template #append-inner>
                                            <v-btn
                                                size="small"
                                                variant="text"
                                                color="primary"
                                                data-testid="share-copy"
                                                @click="copy(shareUrl)"
                                            >
                                                <v-icon start>
                                                    mdi-content-copy
                                                </v-icon>
                                                {{ t('share.copyLink') }}
                                            </v-btn>
                                        </template>
                                    </v-text-field>
                                    <div class="mb-4 text-caption text-medium-emphasis d-flex align-center flex-wrap ga-2">
                                        <span>{{ viewsText }}</span>
                                    </div>
                                </template>

                                <v-switch
                                    v-model="form.allow_read"
                                    :label="t('share.allowRead')"
                                    color="primary"
                                    density="compact"
                                    hide-details
                                    data-testid="share-allow-read"
                                />
                                <v-switch
                                    v-model="form.allow_download"
                                    :label="t('share.allowDownload')"
                                    color="primary"
                                    density="compact"
                                    hide-details
                                    data-testid="share-allow-download"
                                />
                                <div
                                    v-if="!form.allow_read && !form.allow_download"
                                    class="text-error text-caption mt-1"
                                >
                                    {{ t('share.needOnePermission') }}
                                </div>

                                <v-select
                                    v-model="form.expire_days"
                                    :items="expireItems"
                                    item-title="text"
                                    item-value="value"
                                    :label="t('share.expire')"
                                    variant="outlined"
                                    density="compact"
                                    class="mt-4"
                                    data-testid="share-expire"
                                />
                                <v-text-field
                                    v-model="form.max_views"
                                    :label="t('share.maxViews')"
                                    type="number"
                                    min="0"
                                    variant="outlined"
                                    density="compact"
                                    :rules="[maxViewsRule]"
                                    data-testid="share-max-views"
                                />
                                <v-text-field
                                    v-model="form.password"
                                    :label="t('share.password')"
                                    maxlength="32"
                                    variant="outlined"
                                    density="compact"
                                    append-inner-icon="mdi-dice-multiple-outline"
                                    data-testid="share-password"
                                    @click:append-inner="randomPassword"
                                />

                                <div
                                    v-if="isActive"
                                    class="text-center mt-2"
                                >
                                    <v-btn
                                        variant="text"
                                        color="deep-orange"
                                        data-testid="share-cancel"
                                        @click="cancelDialog = true"
                                    >
                                        <v-icon start>
                                            mdi-link-off
                                        </v-icon>
                                        {{ t('share.cancelShare') }}
                                    </v-btn>
                                </div>
                            </template>
                        </v-col>
                    </v-row>
                </v-card-text>

                <v-card-actions class="px-6 pb-5">
                    <v-spacer />
                    <v-btn
                        variant="text"
                        :disabled="submitting || cancelling"
                        @click="internalValue = false"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        color="primary"
                        variant="flat"
                        :loading="submitting"
                        :disabled="loading || isPrivateBook || (!form.allow_read && !form.allow_download)"
                        data-testid="share-submit"
                        @click="submit"
                    >
                        {{ isActive ? t('common.save') : t('share.createAndCopy') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>

        <v-dialog
            v-model="cancelDialog"
            persistent
            max-width="420"
        >
            <v-card>
                <v-card-title class="text-h6">
                    {{ t('share.cancelShare') }}
                </v-card-title>
                <v-card-text>
                    {{ t('share.cancelConfirm') }}
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn
                        variant="text"
                        :disabled="cancelling"
                        @click="cancelDialog = false"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        color="deep-orange"
                        variant="flat"
                        :loading="cancelling"
                        data-testid="share-cancel-confirm"
                        @click="cancelShare"
                    >
                        {{ t('share.cancelShare') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useNuxtApp } from 'nuxt/app';
import { useMainStore } from '@/stores/main';
import { withBasePath } from '@/utils/base-path';
import { copyText } from '@/utils/clipboard';
import { downloadImage, renderBookShareCard, shareCardFileName } from '@/utils/bookShareCard';
import ShareCardView from '@/components/ShareCardView.vue';

const DEFAULT_EXPIRE_DAYS = 7;

const props = defineProps({
    modelValue: { type: Boolean, default: false },
    book: { type: Object, required: true },
});

const emit = defineEmits(['update:modelValue', 'changed']);

const { t } = useI18n();
const { $backend, $alert } = useNuxtApp();
const store = useMainStore();

const loading = ref(false);
const submitting = ref(false);
const cancelling = ref(false);
const cancelDialog = ref(false);
const share = ref(null);
const form = ref(defaultForm());
const cardImageUrl = ref(null);
const cardGenerating = ref(false);
const cardSeq = ref(0);
const hint = ref('');
const hintType = ref('success');
let hintTimer = null;

const internalValue = computed({
    get: () => props.modelValue,
    set: (value) => emit('update:modelValue', value),
});

const bookId = computed(() => props.book?.id);
const isPrivateBook = computed(() => props.book?.scope === 'private');
const isActive = computed(() => !!share.value && share.value.state === 'active');
const shareUrl = computed(() => {
    if (!isActive.value || !share.value || typeof window === 'undefined') return '';
    if (share.value.url) return share.value.url;
    const configured = String(store.sys?.site_url || '').replace(/\/+$/, '');
    if (configured) return `${configured}${share.value.path}`;
    return `${window.location.origin}${withBasePath(share.value.path)}`;
});
const readFallbackUrl = computed(() => {
    if (!bookId.value || typeof window === 'undefined') return '';
    const configured = String(store.sys?.site_url || '').replace(/\/+$/, '');
    if (configured) return `${configured}/read/${bookId.value}`;
    return `${window.location.origin}${withBasePath(`/read/${bookId.value}`)}`;
});
const cardQrUrl = computed(() => shareUrl.value || readFallbackUrl.value);
const cardAlt = computed(() => t('share.cardAlt', { title: props.book?.title || '' }));
const expireItems = computed(() => {
    const items = [
        { text: t('share.expire1d'), value: 1 },
        { text: t('share.expire7d'), value: 7 },
        { text: t('share.expire30d'), value: 30 },
        { text: t('share.expireForever'), value: 0 },
    ];
    if (isActive.value) {
        items.unshift({ text: currentExpireText.value, value: -1 });
    }
    return items;
});
const currentExpireText = computed(() => {
    if (!share.value || !share.value.expire_time) return t('share.expireKeepForever');
    return t('share.expireKeep', { time: new Date(share.value.expire_time).toLocaleString() });
});
const viewsText = computed(() => {
    if (!share.value) return '';
    const max = share.value.max_views > 0 ? share.value.max_views : '∞';
    return t('share.viewsUsed', { count: share.value.view_count, max });
});
const maxViewsRule = (value) => {
    if (value === '' || value === null || value === undefined) return true;
    const number = Number(value);
    return (Number.isInteger(number) && number >= 0) || t('share.invalidNumber');
};

function defaultForm() {
    return {
        allow_read: true,
        allow_download: false,
        expire_days: DEFAULT_EXPIRE_DAYS,
        max_views: '',
        password: '',
    };
}

function setHint(text, type, ttl) {
    hint.value = text || '';
    hintType.value = type || 'success';
    clearTimeout(hintTimer);
    hintTimer = null;
    if (hint.value && ttl) {
        hintTimer = setTimeout(() => {
            hint.value = '';
            hintTimer = null;
        }, ttl);
    }
}

function applyShare(nextShare) {
    share.value = nextShare;
    if (nextShare && nextShare.state === 'active') {
        form.value = {
            allow_read: nextShare.allow_read,
            allow_download: nextShare.allow_download,
            expire_days: -1,
            max_views: nextShare.max_views > 0 ? String(nextShare.max_views) : '',
            password: nextShare.password || '',
        };
    } else {
        form.value = defaultForm();
    }
}

async function load() {
    if (!bookId.value) return;
    loading.value = true;
    setHint('');
    try {
        const rsp = await $backend(`/admin/share/book/${bookId.value}`);
        if (rsp.err === 'ok') {
            applyShare(rsp.share);
        } else {
            if ($alert) $alert('error', rsp.msg || t('share.loadFailed'));
            internalValue.value = false;
        }
    } catch (e) {
        if ($alert) $alert('error', t('share.networkError'));
        internalValue.value = false;
    } finally {
        loading.value = false;
    }
}

async function refreshCard() {
    const seq = ++cardSeq.value;
    cardGenerating.value = true;
    try {
        const url = await renderBookShareCard({
            title: props.book?.title || '',
            author: props.book?.author || '',
            comments: props.book?.comments || '',
            coverUrl: props.book?.img ? withBasePath(props.book.img) : '',
            qrUrl: cardQrUrl.value,
            qrLabel: shareUrl.value ? t('share.cardScan') : '',
            siteTitle: store.site_title || 'Talebook',
        });
        if (seq === cardSeq.value) cardImageUrl.value = url;
    } catch (e) {
        if (seq === cardSeq.value) cardImageUrl.value = null;
    } finally {
        if (seq === cardSeq.value) cardGenerating.value = false;
    }
}

function downloadCard() {
    if (cardImageUrl.value) {
        downloadImage(cardImageUrl.value, `${shareCardFileName(props.book?.title)}.png`);
    }
}

function randomPassword() {
    const chars = 'abcdefghjkmnpqrstuvwxyz23456789';
    const values = new Uint32Array(8);
    window.crypto.getRandomValues(values);
    form.value.password = Array.from(values, value => chars[value % chars.length]).join('');
}

async function submit() {
    if (submitting.value) return;
    if (isPrivateBook.value) {
        setHint(t('share.privateBookHint'), 'error');
        return;
    }
    if (!form.value.allow_read && !form.value.allow_download) {
        setHint(t('share.needOnePermission'), 'error');
        return;
    }
    const maxViews = form.value.max_views === '' || form.value.max_views === null ? 0 : Number(form.value.max_views);
    if (!Number.isInteger(maxViews) || maxViews < 0) {
        setHint(t('share.invalidNumber'), 'error');
        return;
    }
    submitting.value = true;
    const wasActive = isActive.value;
    try {
        const payload = {
            allow_read: form.value.allow_read,
            allow_download: form.value.allow_download,
            expire_days: Number(form.value.expire_days),
            max_views: maxViews,
            password: form.value.password,
        };
        const rsp = await $backend(`/admin/share/book/${bookId.value}`, {
            method: 'POST',
            body: JSON.stringify(payload),
        });
        if (rsp.err === 'ok') {
            applyShare(rsp.share);
            emit('changed', true);
            if (wasActive) {
                if ($alert) $alert('success', rsp.msg || t('share.saved'));
                internalValue.value = false;
            } else {
                const copied = await copyText(shareUrl.value).catch(() => false);
                if (copied) {
                    if ($alert) $alert('success', t('share.createCopied'));
                    internalValue.value = false;
                } else {
                    setHint(t('share.createCopyFailed'), 'error');
                }
            }
        } else {
            if ($alert) $alert('error', rsp.msg || t('share.saveFailed'));
        }
    } catch (e) {
        if ($alert) $alert('error', t('share.networkError'));
    } finally {
        submitting.value = false;
    }
}

async function cancelShare() {
    if (cancelling.value || !share.value) return;
    cancelling.value = true;
    try {
        const rsp = await $backend(`/admin/share/${share.value.id}/cancel`, { method: 'POST' });
        if (rsp.err === 'ok') {
            cancelDialog.value = false;
            share.value = null;
            form.value = defaultForm();
            emit('changed', false);
            internalValue.value = false;
            if ($alert) $alert('success', rsp.msg || t('share.cancelled'));
        } else {
            if ($alert) $alert('error', rsp.msg || t('share.saveFailed'));
        }
    } catch (e) {
        if ($alert) $alert('error', t('share.networkError'));
    } finally {
        cancelling.value = false;
    }
}

async function copy(text) {
    const ok = await copyText(text);
    if (ok) {
        setHint(t('share.copied'), 'success', 2000);
    } else {
        setHint(t('share.copyFailed'), 'error');
    }
}

watch(
    () => props.modelValue,
    (visible) => {
        if (!visible) return;
        load();
        refreshCard();
    },
    { immediate: true },
);

watch(cardQrUrl, () => {
    if (props.modelValue) refreshCard();
});

onBeforeUnmount(() => {
    clearTimeout(hintTimer);
});
</script>

<style scoped>
.share-dialog-card {
    overflow: hidden;
}

.share-dialog-hint {
    min-height: 24px;
}
</style>
