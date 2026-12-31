<template>
    <v-container
        fluid
        class="share-landing py-8 py-md-12"
        data-testid="share-landing"
    >
        <div class="share-landing__inner">
            <div class="share-landing__brand text-center mb-6">
                <v-icon
                    color="primary"
                    size="36"
                    class="mb-2"
                >
                    mdi-book-open-page-variant
                </v-icon>
                <div class="text-subtitle-1 text-medium-emphasis">
                    {{ siteTitle }}
                </div>
            </div>

            <v-card
                v-if="loading"
                class="share-landing__card pa-10 text-center"
                variant="elevated"
                data-testid="share-landing-loading"
            >
                <v-progress-circular
                    indeterminate
                    color="primary"
                    size="44"
                />
                <p class="mt-4 text-medium-emphasis">
                    {{ t('share.landing.loading') }}
                </p>
            </v-card>

            <v-card
                v-else-if="invalid"
                class="share-landing__card pa-8 text-center"
                variant="elevated"
                data-testid="share-landing-invalid"
            >
                <v-icon
                    color="error"
                    size="56"
                    class="mb-3"
                >
                    mdi-link-off
                </v-icon>
                <h1 class="text-h5 mb-2">
                    {{ t('share.landing.invalidTitle') }}
                </h1>
                <p class="text-medium-emphasis mb-0">
                    {{ t('share.landing.invalidDescription') }}
                </p>
            </v-card>

            <v-card
                v-else-if="loadError"
                class="share-landing__card pa-8 text-center"
                variant="elevated"
                data-testid="share-landing-load-error"
            >
                <v-icon
                    color="warning"
                    size="56"
                    class="mb-3"
                >
                    mdi-alert-circle-outline
                </v-icon>
                <h1 class="text-h5 mb-2">
                    {{ t('share.landing.loadErrorTitle') }}
                </h1>
                <p class="text-medium-emphasis mb-5">
                    {{ t('share.landing.loadErrorDescription') }}
                </p>
                <v-btn
                    color="primary"
                    variant="flat"
                    data-testid="share-landing-retry"
                    @click="fetchInfo"
                >
                    <v-icon start>
                        mdi-reload
                    </v-icon>
                    {{ t('share.landing.retry') }}
                </v-btn>
            </v-card>

            <v-card
                v-else-if="info"
                class="share-landing__card overflow-hidden"
                variant="elevated"
            >
                <div class="share-landing__hero pa-5 pa-sm-7">
                    <v-row
                        align="center"
                        no-gutters
                    >
                        <v-col
                            cols="12"
                            sm="4"
                            class="text-center mb-4 mb-sm-0"
                        >
                            <v-img
                                :src="coverUrl"
                                :alt="info.title"
                                class="share-landing__cover mx-auto"
                                :aspect-ratio="11 / 15"
                                cover
                                max-width="170"
                            >
                                <template #error>
                                    <div class="share-landing__cover-fallback d-flex align-center justify-center">
                                        <v-icon size="48">
                                            mdi-book-open-variant
                                        </v-icon>
                                    </div>
                                </template>
                            </v-img>
                        </v-col>
                        <v-col
                            cols="12"
                            sm="8"
                            class="text-center text-sm-left"
                        >
                            <h1
                                class="text-h5 text-sm-h4 font-weight-bold mb-2"
                                data-testid="share-landing-title"
                            >
                                {{ info.title }}
                            </h1>
                            <div
                                v-if="info.author"
                                class="text-body-1 text-medium-emphasis mb-3"
                                data-testid="share-landing-author"
                            >
                                {{ info.author }}
                            </div>
                            <div class="d-flex flex-wrap justify-center justify-sm-start ga-2">
                                <v-chip
                                    size="small"
                                    color="primary"
                                    variant="tonal"
                                    data-testid="share-landing-expiry"
                                >
                                    <v-icon start>
                                        mdi-clock
                                    </v-icon>
                                    {{ expireText }}
                                </v-chip>
                                <v-chip
                                    v-if="info.allow_read"
                                    size="small"
                                    color="teal"
                                    variant="tonal"
                                >
                                    <v-icon start>
                                        mdi-book-open-page-variant
                                    </v-icon>
                                    {{ t('share.allowRead') }}
                                </v-chip>
                                <v-chip
                                    v-if="info.allow_download"
                                    size="small"
                                    color="deep-orange-darken-2"
                                    variant="tonal"
                                >
                                    <v-icon start>
                                        mdi-download
                                    </v-icon>
                                    {{ t('share.allowDownload') }}
                                </v-chip>
                            </div>
                        </v-col>
                    </v-row>
                </div>

                <v-divider />

                <div class="pa-5 pa-sm-7">
                    <p
                        v-if="description"
                        class="share-landing__description text-body-2 text-medium-emphasis mb-5"
                    >
                        {{ description }}
                    </p>

                    <template v-if="!info.granted">
                        <div
                            v-if="info.need_password"
                            class="share-landing__unlock"
                        >
                            <div class="d-flex align-center ga-2 mb-3">
                                <v-icon color="primary">
                                    mdi-lock-outline
                                </v-icon>
                                <h2 class="text-h6">
                                    {{ t('share.landing.passwordTitle') }}
                                </h2>
                            </div>
                            <p class="text-body-2 text-medium-emphasis mb-4">
                                {{ t('share.landing.passwordDescription') }}
                            </p>
                            <v-alert
                                v-if="verifyError"
                                :type="locked ? 'warning' : 'error'"
                                variant="tonal"
                                density="compact"
                                class="mb-4"
                                role="alert"
                                data-testid="share-landing-error"
                            >
                                {{ verifyError }}
                            </v-alert>
                            <v-form @submit.prevent="submitPassword">
                                <v-text-field
                                    v-model="password"
                                    :label="t('share.password')"
                                    type="password"
                                    variant="outlined"
                                    density="comfortable"
                                    autocomplete="off"
                                    :disabled="verifying || locked"
                                    data-testid="share-password-input"
                                />
                                <v-btn
                                    type="submit"
                                    color="primary"
                                    variant="flat"
                                    size="large"
                                    block
                                    :loading="verifying"
                                    :disabled="locked"
                                    data-testid="share-password-submit"
                                >
                                    {{ t('share.landing.unlock') }}
                                </v-btn>
                            </v-form>
                        </div>
                        <div
                            v-else
                            class="text-center py-3"
                            data-testid="share-landing-verifying"
                        >
                            <v-progress-circular
                                indeterminate
                                color="primary"
                                size="36"
                            />
                            <p class="mt-3 text-medium-emphasis mb-0">
                                {{ t('share.landing.opening') }}
                            </p>
                        </div>
                    </template>

                    <template v-else>
                        <div class="d-flex flex-wrap ga-3 mb-4">
                            <v-btn
                                v-if="canRead"
                                color="primary"
                                variant="flat"
                                size="large"
                                :href="withBasePath(`/read/${info.book_id}`)"
                                target="_blank"
                                rel="noopener"
                                data-testid="share-read"
                            >
                                <v-icon start>
                                    mdi-book-open-page-variant
                                </v-icon>
                                {{ t('share.landing.readOnline') }}
                            </v-btn>
                        </div>

                        <v-alert
                            v-if="info.allow_read && !info.readable"
                            type="info"
                            variant="tonal"
                            density="compact"
                            class="mb-4"
                            data-testid="share-landing-read-unavailable"
                        >
                            {{ t('share.landing.readUnavailable') }}
                        </v-alert>

                        <template v-if="info.allow_download && info.files?.length">
                            <h2 class="text-subtitle-1 font-weight-medium mb-2">
                                {{ t('share.landing.downloadFormats') }}
                            </h2>
                            <v-list
                                density="compact"
                                class="share-landing__files"
                                data-testid="share-download-list"
                            >
                                <v-list-item
                                    v-for="file in info.files"
                                    :key="file.format"
                                    :data-testid="`share-download-${String(file.format).toLowerCase()}`"
                                    class="px-0"
                                >
                                    <template #prepend>
                                        <v-icon color="primary">
                                            mdi-download-outline
                                        </v-icon>
                                    </template>
                                    <v-list-item-title class="font-weight-medium">
                                        {{ String(file.format).toUpperCase() }}
                                    </v-list-item-title>
                                    <v-list-item-subtitle v-if="formatSize(file.size)">
                                        {{ formatSize(file.size) }}
                                    </v-list-item-subtitle>
                                    <template #append>
                                        <v-btn
                                            :href="withBasePath(file.href)"
                                            :download="downloadFileName(file)"
                                            color="primary"
                                            variant="tonal"
                                            size="small"
                                            data-testid="share-download"
                                        >
                                            <v-icon start>
                                                mdi-download
                                            </v-icon>
                                            {{ t('common.download') }}
                                        </v-btn>
                                    </template>
                                </v-list-item>
                            </v-list>
                        </template>
                    </template>
                </div>
            </v-card>
        </div>
    </v-container>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useHead, useNuxtApp } from 'nuxt/app';
import { withBasePath } from '@/utils/base-path';

const props = defineProps({
    token: { type: String, required: true },
});

const { t, locale } = useI18n();
const { $backend } = useNuxtApp();

const info = ref(null);
const loading = ref(true);
const invalid = ref(false);
const loadError = ref(false);
const verifying = ref(false);
const password = ref('');
const verifyError = ref('');
const locked = ref(false);
let alive = true;

const siteTitle = computed(() => info.value?.site_title || 'Talebook');
const coverUrl = computed(() => (info.value?.img ? withBasePath(info.value.img) : ''));
const canRead = computed(() => !!(info.value?.allow_read && info.value?.readable));

const expireText = computed(() => {
    if (!info.value) return '';
    if (!info.value.expire_time) return t('share.landing.neverExpires');
    const date = new Date(info.value.expire_time);
    if (Number.isNaN(date.getTime())) return '';
    const zone = typeof locale?.value === 'string' && locale.value ? locale.value : undefined;
    return t('share.landing.expiresAt', { time: date.toLocaleString(zone) });
});

const description = computed(() => {
    const raw = typeof info.value?.comments === 'string' ? info.value.comments : '';
    if (!raw) return '';
    const text = raw.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
    return text && text !== '暂无简介' ? text : '';
});

function formatSize(bytes) {
    const size = Number(bytes);
    if (!Number.isFinite(size) || size <= 0) return '';
    if (size >= 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`;
    if (size >= 1024) return `${Math.round(size / 1024)} KB`;
    return `${Math.round(size)} B`;
}

function downloadFileName(file) {
    const format = String(file?.format || 'file').toLowerCase();
    return `${info.value?.book_id || 'book'}.${format}`;
}

async function verifyWithPassword(value, auto) {
    if (verifying.value) return;
    verifying.value = true;
    verifyError.value = '';
    try {
        const rsp = await $backend(`/share/${encodeURIComponent(props.token)}/verify`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ password: value || '' }),
        });
        if (!alive) return;
        if (rsp?.err === 'ok') {
            info.value = rsp;
            password.value = '';
            invalid.value = false;
            locked.value = false;
            return;
        }
        if (rsp?.err === 'share.locked') {
            locked.value = true;
            verifyError.value = rsp.msg || t('share.landing.locked');
            return;
        }
        if (rsp?.err === 'share.bad_password') {
            verifyError.value = rsp.msg || t('share.landing.badPassword');
            return;
        }
        if (rsp?.err === 'share.invalid') {
            invalid.value = true;
            return;
        }
        if (auto) {
            invalid.value = true;
            return;
        }
        verifyError.value = rsp?.msg || t('share.landing.verifyFailed');
    } catch (e) {
        if (!alive) return;
        if (auto) loadError.value = true;
        else verifyError.value = t('share.networkError');
    } finally {
        if (alive) verifying.value = false;
    }
}

async function fetchInfo() {
    loading.value = true;
    invalid.value = false;
    loadError.value = false;
    verifyError.value = '';
    locked.value = false;
    try {
        const rsp = await $backend(`/share/${encodeURIComponent(props.token)}`);
        if (!alive) return;
        if (rsp?.err !== 'ok') {
            invalid.value = true;
            info.value = null;
            return;
        }
        info.value = rsp;
        if (!rsp.granted && !rsp.need_password) {
            await verifyWithPassword('', true);
        }
    } catch (e) {
        if (alive) {
            loadError.value = true;
            info.value = null;
        }
    } finally {
        if (alive) loading.value = false;
    }
}

function submitPassword() {
    if (locked.value || verifying.value) return;
    verifyWithPassword(password.value, false);
}

onMounted(fetchInfo);
onBeforeUnmount(() => {
    alive = false;
});

useHead(() => ({
    title: info.value?.title || t('share.landing.pageTitle'),
}));
</script>

<style scoped>
.share-landing {
    min-height: 100vh;
    background:
        radial-gradient(circle at top left, rgba(var(--v-theme-primary), 0.12), transparent 42%),
        linear-gradient(180deg, rgba(var(--v-theme-surface), 0.6), rgba(var(--v-theme-background), 1));
}

.share-landing__inner {
    width: 100%;
    max-width: 780px;
    margin: 0 auto;
}

.share-landing__brand {
    letter-spacing: 0.04em;
}

.share-landing__card {
    border-radius: 20px;
}

.share-landing__hero {
    background: rgba(var(--v-theme-primary), 0.04);
}

.share-landing__cover {
    border-radius: 10px;
    box-shadow: 0 10px 24px rgba(15, 23, 42, 0.2);
    background: rgba(var(--v-theme-on-surface), 0.06);
}

.share-landing__cover-fallback {
    width: 100%;
    height: 100%;
    color: rgba(var(--v-theme-on-surface), 0.5);
}

.share-landing__description {
    line-height: 1.7;
    white-space: pre-line;
}

.share-landing__unlock {
    max-width: 420px;
    margin: 0 auto;
}

.share-landing__files {
    background: transparent;
}
</style>
