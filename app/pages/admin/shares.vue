<template>
    <v-card class="shares-page">
        <v-card-title class="d-flex flex-wrap align-center ga-2">
            <h1 class="text-h5">
                {{ t('share.manage.title') }}
            </h1>
        </v-card-title>

        <v-card-text class="pb-2">
            <v-alert
                type="info"
                variant="tonal"
                density="compact"
            >
                {{ t('share.manage.description') }}
            </v-alert>
        </v-card-text>

        <v-card-actions class="px-4 pb-3">
            <v-btn
                variant="outlined"
                color="primary"
                :disabled="loading"
                data-testid="shares-refresh"
                @click="fetchItems"
            >
                <v-icon start>
                    mdi-reload
                </v-icon>
                {{ t('share.manage.refresh') }}
            </v-btn>
        </v-card-actions>

        <v-data-table-server
            :headers="headers"
            :items="items"
            :items-length="total"
            :loading="loading"
            :items-per-page="itemsPerPage"
            :no-data-text="t('share.manage.empty')"
            item-value="id"
            density="compact"
            class="elevation-1 text-body-2"
            data-testid="shares-table"
            @update:options="updateOptions"
        >
            <template #item.title="{ item }">
                <div class="d-flex align-center py-1">
                    <v-img
                        :src="item.thumb"
                        :alt="item.title || `#${item.book_id}`"
                        width="36"
                        height="48"
                        cover
                        class="flex-grow-0 mr-3 rounded"
                    />
                    <a
                        :href="withBasePath(`/book/${item.book_id}`)"
                        target="_blank"
                        rel="noopener"
                        class="text-decoration-none"
                    >
                        {{ item.title || `#${item.book_id}` }}
                    </a>
                </div>
            </template>

            <template #item.permissions="{ item }">
                <div class="d-flex flex-wrap ga-1 py-1">
                    <v-chip
                        v-if="item.allow_read"
                        size="x-small"
                        color="primary"
                        variant="flat"
                    >
                        {{ t('share.manage.read') }}
                    </v-chip>
                    <v-chip
                        v-if="item.allow_download"
                        size="x-small"
                        color="teal"
                        variant="flat"
                    >
                        {{ t('share.manage.download') }}
                    </v-chip>
                </div>
            </template>

            <template #item.expire_time="{ item }">
                <span class="text-no-wrap">
                    {{ item.expire_time ? formatTime(item.expire_time) : t('share.expireForever') }}
                </span>
            </template>

            <template #item.view_count="{ item }">
                <span class="text-no-wrap">
                    {{ item.view_count }} / {{ item.max_views > 0 ? item.max_views : '∞' }}
                </span>
            </template>

            <template #item.state="{ item }">
                <v-chip
                    size="small"
                    :color="stateColor(item.state)"
                    variant="flat"
                >
                    {{ t('share.state.' + item.state) }}
                </v-chip>
            </template>

            <template #item.update_time="{ item }">
                <span class="text-no-wrap">
                    {{ formatTime(item.update_time) }}
                </span>
            </template>

            <template #item.actions="{ item }">
                <div class="d-flex flex-wrap ga-1 py-1">
                    <v-btn
                        icon="mdi-content-copy"
                        size="small"
                        variant="text"
                        color="primary"
                        :title="t('share.copyLink')"
                        :aria-label="t('share.copyLink')"
                        data-testid="share-row-copy"
                        @click="copyLink(item)"
                    />
                    <v-btn
                        v-if="item.status === 1"
                        icon="mdi-link-off"
                        size="small"
                        variant="text"
                        color="deep-orange"
                        :title="t('share.cancelShare')"
                        :aria-label="t('share.cancelShare')"
                        data-testid="share-row-cancel"
                        @click="askCancel(item)"
                    />
                    <v-btn
                        icon="mdi-delete-outline"
                        size="small"
                        variant="text"
                        color="error"
                        :title="t('common.delete')"
                        :aria-label="t('common.delete')"
                        data-testid="share-row-delete"
                        @click="askDelete(item)"
                    />
                </div>
            </template>
        </v-data-table-server>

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
                        :disabled="acting"
                        @click="cancelDialog = false"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        color="deep-orange"
                        variant="flat"
                        :loading="acting"
                        data-testid="shares-cancel-confirm"
                        @click="doAction('cancel')"
                    >
                        {{ t('share.cancelShare') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>

        <v-dialog
            v-model="deleteDialog"
            persistent
            max-width="420"
        >
            <v-card>
                <v-card-title class="text-h6">
                    {{ t('share.manage.deleteTitle') }}
                </v-card-title>
                <v-card-text>
                    {{ t('share.manage.deleteConfirm') }}
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn
                        variant="text"
                        :disabled="acting"
                        @click="deleteDialog = false"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        color="error"
                        variant="flat"
                        :loading="acting"
                        data-testid="shares-delete-confirm"
                        @click="doAction('delete')"
                    >
                        {{ t('common.delete') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </v-card>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRouter } from 'vue-router';
import { useHead, useNuxtApp } from 'nuxt/app';
import { useMainStore } from '@/stores/main';
import { withBasePath } from '@/utils/base-path';
import { copyText } from '@/utils/clipboard';

const store = useMainStore();
const router = useRouter();
const { $backend, $alert } = useNuxtApp();
const { t } = useI18n();

store.setNavbar(true);

const items = ref([]);
const total = ref(0);
const loading = ref(false);
const acting = ref(false);
const itemsPerPage = ref(10);
const options = ref({
    page: 1,
    itemsPerPage: 10,
    sortBy: [{ key: 'update_time', order: 'desc' }],
});
const current = ref(null);
const cancelDialog = ref(false);
const deleteDialog = ref(false);
let ready = false;

const headers = computed(() => [
    { title: t('share.manage.colBook'), key: 'title', sortable: false, minWidth: '220px' },
    { title: t('share.manage.colPermissions'), key: 'permissions', sortable: true, minWidth: '140px' },
    { title: t('share.manage.colExpire'), key: 'expire_time', sortable: true, minWidth: '170px' },
    { title: t('share.manage.colViews'), key: 'view_count', sortable: false, minWidth: '100px' },
    { title: t('share.manage.colState'), key: 'state', sortable: true, minWidth: '110px' },
    { title: t('share.manage.colUpdated'), key: 'update_time', sortable: true, minWidth: '170px' },
    { title: t('share.manage.colActions'), key: 'actions', sortable: false, minWidth: '130px' },
]);

function formatTime(value) {
    if (!value) return '';
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? '' : date.toLocaleString();
}

function stateColor(state) {
    if (state === 'active') return 'success';
    if (state === 'cancelled') return 'grey';
    return 'orange-darken-4';
}

function updateOptions(newOptions) {
    options.value = newOptions;
    if (newOptions.itemsPerPage !== undefined) {
        itemsPerPage.value = newOptions.itemsPerPage;
    }
    if (ready) fetchItems();
}

async function fetchItems() {
    loading.value = true;
    const size = options.value.itemsPerPage || 10;
    const page = options.value.page || 1;
    const start = (page - 1) * size;
    const sortBy = Array.isArray(options.value.sortBy) ? options.value.sortBy[0] : options.value.sortBy;
    const sort = sortBy?.key || 'update_time';
    const desc = sortBy ? sortBy.order !== 'asc' : true;
    const params = new URLSearchParams({ start: String(start), limit: String(size) });
    if (['permissions', 'state', 'expire_time', 'update_time'].includes(sort)) {
        params.append('sort', sort);
    }
    params.append('desc', desc ? 'true' : 'false');
    try {
        const rsp = await $backend(`/admin/shares?${params.toString()}`);
        if (rsp.err !== 'ok') {
            items.value = [];
            total.value = 0;
            if ($alert) $alert('error', rsp.msg || t('share.loadFailed'));
            return;
        }
        items.value = rsp.shares || [];
        total.value = rsp.total || 0;
    } catch (e) {
        if ($alert) $alert('error', t('share.networkError'));
    } finally {
        loading.value = false;
    }
}

async function copyLink(item) {
    const url = item.url || (typeof window !== 'undefined'
        ? `${window.location.origin}${withBasePath(item.path)}`
        : item.path);
    const ok = await copyText(url);
    if (ok) {
        if ($alert) $alert('success', t('share.copied'));
    } else if ($alert) {
        $alert('error', t('share.copyFailed'));
    }
}

function askCancel(item) {
    current.value = item;
    cancelDialog.value = true;
}

function askDelete(item) {
    current.value = item;
    deleteDialog.value = true;
}

async function doAction(action) {
    if (acting.value || !current.value) return;
    acting.value = true;
    try {
        const rsp = await $backend(`/admin/share/${current.value.id}/${action}`, { method: 'POST' });
        if (rsp.err === 'ok') {
            cancelDialog.value = false;
            deleteDialog.value = false;
            if ($alert) $alert('success', rsp.msg || t('share.saved'));
            await fetchItems();
        } else if ($alert) {
            $alert('error', rsp.msg || t('share.saveFailed'));
        }
    } catch (e) {
        if ($alert) $alert('error', t('share.networkError'));
    } finally {
        acting.value = false;
    }
}

onMounted(async () => {
    await store.bootstrap();
    if (!store.user.is_admin) {
        await router.replace('/');
        return;
    }
    ready = true;
    await fetchItems();
});

useHead(() => ({
    title: t('share.manage.title'),
}));
</script>

<style scoped>
.shares-page {
    overflow: hidden;
}

:deep(.v-data-table-footer__items-per-page) {
    min-width: 120px;
}

:deep(.v-data-table-footer__items-per-page .v-field) {
    min-width: 100px;
}
</style>
