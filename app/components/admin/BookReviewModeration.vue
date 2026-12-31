<template>
    <v-card class="review-moderation" data-testid="review-moderation">
        <v-card-title class="d-flex flex-wrap align-center ga-2 pl-4">
            <span>{{ t('admin.reviews.title') }}</span>
            <v-spacer />
            <v-btn
                variant="text"
                size="small"
                prepend-icon="mdi-refresh"
                :loading="loading"
                data-testid="review-moderation-refresh"
                @click="load"
            >
                {{ t('admin.reviews.refresh') }}
            </v-btn>
        </v-card-title>
        <v-card-subtitle class="pl-4">
            {{ t('admin.reviews.subtitle') }}
        </v-card-subtitle>

        <v-card-text>
            <div class="review-moderation__toolbar">
                <div
                    class="review-moderation__filters"
                    role="group"
                    :aria-label="t('admin.reviews.filterLabel')"
                >
                    <v-btn
                        v-for="option in filterOptions"
                        :key="option.value"
                        size="small"
                        :variant="status === option.value ? 'flat' : 'outlined'"
                        :color="status === option.value ? 'primary' : undefined"
                        :aria-pressed="status === option.value"
                        :data-testid="`review-filter-${option.value}`"
                        @click="selectStatus(option.value)"
                    >
                        {{ option.label }}
                    </v-btn>
                </div>
                <span
                    v-if="!loading && !error"
                    class="text-caption text-medium-emphasis"
                    data-testid="review-moderation-total"
                >
                    {{ t('admin.reviews.total', { count: total }) }}
                </span>
            </div>

            <v-alert
                v-if="error"
                type="error"
                variant="tonal"
                density="compact"
                class="mt-3"
                data-testid="review-moderation-error"
            >
                {{ error }}
            </v-alert>

            <v-alert
                v-if="feedback"
                :type="feedback.type"
                variant="tonal"
                density="compact"
                closable
                class="mt-3"
                data-testid="review-moderation-feedback"
                @click:close="feedback = null"
            >
                {{ feedback.message }}
            </v-alert>

            <div
                v-if="loading"
                class="review-moderation__state"
                role="status"
            >
                <v-progress-circular
                    indeterminate
                    color="primary"
                    size="24"
                    class="mr-2"
                />
                {{ t('admin.reviews.loading') }}
            </div>

            <div
                v-else-if="!error && !items.length"
                class="review-moderation__state"
                data-testid="review-moderation-empty"
            >
                <v-icon size="32" color="medium-emphasis">mdi-comment-outline</v-icon>
                <span>{{ t('admin.reviews.empty') }}</span>
            </div>

            <ol
                v-else
                class="review-moderation__list"
                :aria-label="t('admin.reviews.title')"
            >
                <li
                    v-for="review in items"
                    :key="review.id"
                    class="review-moderation__item"
                    :data-review-id="review.id"
                    :data-review-status="review.status"
                >
                    <div class="review-moderation__head">
                        <div class="review-moderation__identity">
                            <strong>{{ review.nickname || t('reviews.anonymous') }}</strong>
                            <a
                                class="text-caption review-moderation__book-link"
                                :href="'/book/' + review.book_id"
                            >{{ t('admin.reviews.bookId', { id: review.book_id }) }}</a>
                        </div>
                        <div class="review-moderation__badges">
                            <v-chip
                                size="small"
                                color="amber-darken-2"
                                variant="tonal"
                            >
                                {{ t('admin.reviews.ratingValue', { rating: review.rating }) }}
                            </v-chip>
                            <v-chip
                                size="small"
                                :color="statusColor(review.status)"
                                variant="tonal"
                                :data-testid="`review-status-${review.id}`"
                            >
                                {{ statusLabel(review.status) }}
                            </v-chip>
                        </div>
                    </div>

                    <p v-if="review.comment" class="review-moderation__comment">
                        {{ review.comment }}
                    </p>
                    <p v-else class="review-moderation__comment text-medium-emphasis">
                        {{ t('admin.reviews.noComment') }}
                    </p>

                    <div class="review-moderation__meta text-caption text-medium-emphasis">
                        <span>{{ t('admin.reviews.createdAt') }}: {{ formatTime(review.create_time) }}</span>
                        <span>{{ t('admin.reviews.updatedAt') }}: {{ formatTime(review.update_time) }}</span>
                        <span v-if="review.status === 'hidden' && review.prev_status">
                            {{ t('admin.reviews.prevStatus', { status: statusLabel(review.prev_status) }) }}
                        </span>
                    </div>

                    <div class="review-moderation__actions">
                        <v-btn
                            v-if="review.status !== 'approved'"
                            size="small"
                            color="success"
                            variant="tonal"
                            :loading="pendingAction && pendingAction.id === review.id && pendingAction.action === 'approve'"
                            :disabled="busy(review.id)"
                            :data-testid="`review-approve-${review.id}`"
                            @click="runAction(review, 'approve')"
                        >
                            {{ t('admin.reviews.action.approve') }}
                        </v-btn>
                        <v-btn
                            v-if="review.status !== 'hidden'"
                            size="small"
                            color="warning"
                            variant="tonal"
                            :loading="pendingAction && pendingAction.id === review.id && pendingAction.action === 'hide'"
                            :disabled="busy(review.id)"
                            :data-testid="`review-hide-${review.id}`"
                            @click="runAction(review, 'hide')"
                        >
                            {{ t('admin.reviews.action.hide') }}
                        </v-btn>
                        <v-btn
                            v-if="review.status === 'hidden'"
                            size="small"
                            color="primary"
                            variant="tonal"
                            :loading="pendingAction && pendingAction.id === review.id && pendingAction.action === 'restore'"
                            :disabled="busy(review.id)"
                            :data-testid="`review-restore-${review.id}`"
                            @click="runAction(review, 'restore')"
                        >
                            {{ t('admin.reviews.action.restore') }}
                        </v-btn>
                        <v-btn
                            size="small"
                            color="error"
                            variant="text"
                            :disabled="busy(review.id)"
                            :data-testid="`review-delete-${review.id}`"
                            @click="openDeleteDialog(review)"
                        >
                            {{ t('admin.reviews.action.delete') }}
                        </v-btn>
                    </div>
                </li>
            </ol>

            <div
                v-if="!loading && !error && totalPages > 1"
                class="review-moderation__pagination"
            >
                <v-pagination
                    v-model="page"
                    :length="totalPages"
                    :total-visible="5"
                    density="comfortable"
                    :aria-label="t('admin.reviews.paginationLabel')"
                    @update:model-value="load"
                />
            </div>
        </v-card-text>

        <v-dialog
            v-model="deleteDialog"
            max-width="480"
            aria-labelledby="review-moderation-delete-title"
            data-testid="review-delete-dialog"
        >
            <v-card>
                <v-card-title id="review-moderation-delete-title">
                    {{ t('admin.reviews.action.deleteTitle') }}
                </v-card-title>
                <v-card-text>
                    <p>{{ t('admin.reviews.action.deleteConfirm') }}</p>
                    <p v-if="deleteTarget" class="mt-3 text-medium-emphasis">
                        {{ deleteTarget.nickname || t('reviews.anonymous') }}
                        ·
                        {{ t('admin.reviews.ratingValue', { rating: deleteTarget.rating }) }}
                    </p>
                    <p v-if="deleteTarget?.comment" class="mt-1 review-moderation__dialog-comment">
                        {{ deleteTarget.comment }}
                    </p>
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn
                        variant="text"
                        :disabled="Boolean(pendingAction)"
                        @click="deleteDialog = false"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        color="error"
                        :loading="pendingAction && pendingAction.action === 'delete'"
                        data-testid="review-delete-confirm"
                        @click="confirmDelete"
                    >
                        {{ t('admin.reviews.action.confirmDelete') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </v-card>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import { useI18n } from 'vue-i18n';
import { useNuxtApp } from 'nuxt/app';

const props = defineProps({
    backend: { type: Function, default: null },
});

const { t } = useI18n();
const backend = props.backend || useNuxtApp().$backend;

const STATUSES = ['pending', 'approved', 'hidden'];
const PAGE_SIZE = 10;

const status = ref('all');
const page = ref(1);
const total = ref(0);
const items = ref([]);
const loading = ref(true);
const error = ref('');
const feedback = ref(null);
const pendingAction = ref(null);
const deleteDialog = ref(false);
const deleteTarget = ref(null);

const filterOptions = computed(() => [
    { value: 'all', label: t('admin.reviews.filter.all') },
    ...STATUSES.map((value) => ({ value, label: statusLabel(value) })),
]);

const totalPages = computed(() => Math.max(1, Math.ceil(total.value / PAGE_SIZE)));

function statusLabel(value) {
    return t(`admin.reviews.status.${value}`);
}

function statusColor(value) {
    if (value === 'pending') return 'warning';
    if (value === 'hidden') return 'grey';
    return 'success';
}

function formatTime(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString();
}

function busy(reviewId) {
    return Boolean(pendingAction.value && pendingAction.value.id === reviewId);
}

async function load() {
    loading.value = true;
    error.value = '';
    try {
        const params = new URLSearchParams();
        params.append('page', String(page.value));
        params.append('page_size', String(PAGE_SIZE));
        if (status.value !== 'all') params.append('status', status.value);
        const rsp = await backend(`/admin/book-reviews?${params.toString()}`);
        if (!rsp || rsp.err !== 'ok') {
            items.value = [];
            total.value = 0;
            error.value = rsp?.msg || t('admin.reviews.loadError');
            return;
        }
        items.value = rsp.reviews || [];
        total.value = Number(rsp.total) || 0;
        if (!items.value.length && page.value > 1) {
            page.value -= 1;
            await load();
        }
    } catch (err) {
        items.value = [];
        total.value = 0;
        error.value = t('admin.reviews.loadError');
    } finally {
        loading.value = false;
    }
}

function selectStatus(value) {
    if (status.value === value) return;
    status.value = value;
    page.value = 1;
    feedback.value = null;
    load();
}

async function runAction(review, action) {
    if (!review || !action) return;
    pendingAction.value = { id: review.id, action };
    feedback.value = null;
    try {
        const rsp = await backend('/admin/book-reviews', {
            method: 'POST',
            body: JSON.stringify({ id: review.id, action }),
        });
        if (!rsp || rsp.err !== 'ok') {
            feedback.value = { type: 'error', message: rsp?.msg || t('admin.reviews.messages.actionFailed') };
            return false;
        }
        const successKey = {
            approve: 'admin.reviews.messages.approved',
            hide: 'admin.reviews.messages.hidden',
            restore: 'admin.reviews.messages.restored',
            delete: 'admin.reviews.messages.deleted',
        }[action];
        feedback.value = { type: 'success', message: successKey ? t(successKey) : t('admin.reviews.messages.actionFailed') };
        if (action === 'delete') deleteDialog.value = false;
        await load();
        return true;
    } catch (err) {
        feedback.value = { type: 'error', message: t('admin.reviews.messages.actionFailed') };
        return false;
    } finally {
        pendingAction.value = null;
    }
}

function openDeleteDialog(review) {
    deleteTarget.value = review;
    deleteDialog.value = true;
}

async function confirmDelete() {
    if (!deleteTarget.value) return;
    const ok = await runAction(deleteTarget.value, 'delete');
    if (ok) deleteTarget.value = null;
}

defineExpose({
    status,
    page,
    total,
    items,
    loading,
    error,
    feedback,
    deleteDialog,
    deleteTarget,
    filterOptions,
    totalPages,
    load,
    selectStatus,
    runAction,
    openDeleteDialog,
    confirmDelete,
});

onMounted(load);
</script>

<style scoped>
.review-moderation__toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 12px;
}

.review-moderation__filters {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
}

.review-moderation__state {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 32px 12px;
    color: rgba(var(--v-theme-on-surface), 0.65);
    text-align: center;
}

.review-moderation__list {
    padding: 0;
    margin: 0;
    list-style: none;
}

.review-moderation__item {
    padding: 14px 0;
    border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}

.review-moderation__item:first-child {
    border-top: 0;
}

.review-moderation__head {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    justify-content: space-between;
    gap: 8px;
}

.review-moderation__identity {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 8px;
}

.review-moderation__book-link {
    color: rgb(var(--v-theme-primary));
    text-decoration: underline;
    text-underline-offset: 2px;
}

.review-moderation__badges {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
}

.review-moderation__comment {
    margin: 8px 0 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}

.review-moderation__meta {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 12px;
    margin-top: 6px;
}

.review-moderation__actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 10px;
}

.review-moderation__pagination {
    display: flex;
    justify-content: center;
    margin-top: 16px;
}

.review-moderation__dialog-comment {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
</style>
