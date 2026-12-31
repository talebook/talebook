<template>
    <section
        class="book-review-panel"
        data-testid="book-review-panel"
        :aria-labelledby="headingId"
    >
        <header class="book-review-panel__header">
            <h2 :id="headingId" class="book-review-panel__title">
                <v-icon size="small" class="mr-1">
                    mdi-star-circle-outline
                </v-icon>
                <span>{{ t('reviews.title') }}</span>
            </h2>
            <v-btn
                icon="mdi-refresh"
                size="small"
                variant="text"
                :aria-label="t('reviews.refresh')"
                :loading="loading"
                @click="loadData"
            />
        </header>

        <v-alert
            v-if="loadError"
            type="error"
            variant="tonal"
            density="compact"
            class="mb-3"
            data-testid="review-load-error"
        >
            {{ loadError }}
        </v-alert>

        <v-alert
            v-if="feedback"
            :type="feedback.code === 'ok' ? 'success' : 'error'"
            variant="tonal"
            density="compact"
            closable
            class="mb-3"
            data-testid="review-feedback"
            :data-feedback-code="feedback.code || ''"
            @click:close="feedback = null"
        >
            {{ feedback.message }}
        </v-alert>

        <div v-if="loading" class="review-loading text-medium-emphasis" role="status">
            <v-progress-circular indeterminate color="primary" size="24" class="mr-2" />
            {{ t('reviews.loading') }}
        </div>

        <template v-else-if="!loadError">
            <div class="review-summary">
                <div class="review-score">
                    <div class="review-score__value" data-testid="review-rating-average">
                        {{ averageDisplay }}
                    </div>
                    <div
                        class="review-stars review-stars--large"
                        role="img"
                        :aria-label="averageAriaLabel"
                    >
                        <v-icon
                            v-for="(icon, idx) in starIcons(stats.rating_average)"
                            :key="idx"
                            :icon="icon"
                            :color="stats.rating_average === null || stats.rating_average === undefined ? 'grey' : 'amber-darken-2'"
                            size="22"
                        />
                    </div>
                    <div class="review-score__caption" data-testid="review-rating-count">
                        {{ t('reviews.stats.ratingCount', { count: stats.rating_count || 0 }) }}
                    </div>
                </div>

                <div class="review-stat-grid">
                    <div class="review-stat" data-testid="review-stat-reading">
                        <v-icon size="20" color="primary">mdi-book-open-page-variant-outline</v-icon>
                        <strong>{{ stats.reading_count || 0 }}</strong>
                        <span>{{ t('reviews.stats.readingCount') }}</span>
                    </div>
                    <div class="review-stat" data-testid="review-stat-finished">
                        <v-icon size="20" color="success">mdi-check-circle-outline</v-icon>
                        <strong>{{ stats.finished_count || 0 }}</strong>
                        <span>{{ t('reviews.stats.finishedCount') }}</span>
                    </div>
                    <div class="review-stat" data-testid="review-stat-favorite">
                        <v-icon size="20" color="pink">mdi-heart-outline</v-icon>
                        <strong>{{ stats.favorite_count || 0 }}</strong>
                        <span>{{ t('reviews.stats.favoriteCount') }}</span>
                    </div>
                    <div class="review-stat" data-testid="review-stat-recommend">
                        <v-icon size="20" color="amber-darken-2">mdi-thumb-up-outline</v-icon>
                        <strong>{{ stats.recommend_count || 0 }}</strong>
                        <span>{{ t('reviews.stats.recommendCount') }}</span>
                    </div>
                </div>
            </div>

            <div v-if="!isLogin" class="review-login-prompt" data-testid="review-login-prompt">
                <v-alert type="info" variant="tonal" density="compact">
                    {{ t('reviews.loginPrompt') }}
                </v-alert>
            </div>

            <v-alert
                v-if="isLogin && ownReview && ownReview.status === 'hidden'"
                type="warning"
                variant="tonal"
                density="compact"
                class="mb-3"
                data-testid="review-hidden-notice"
            >
                {{ t('reviews.form.hiddenNotice') }}
            </v-alert>

            <v-form
                v-if="isLogin"
                ref="formRef"
                class="review-form"
                data-testid="review-form"
                @submit.prevent="submitReview"
            >
                <div class="review-form__head">
                    <strong>{{ ownReview ? t('reviews.form.editTitle') : t('reviews.form.title') }}</strong>
                    <span v-if="editing" class="text-caption text-medium-emphasis">
                        {{ t('reviews.form.editingHint') }}
                    </span>
                </div>
                <div class="review-form__rating">
                    <label for="review-rating-slider" class="review-form__label">
                        {{ t('reviews.form.ratingLabel') }}
                    </label>
                    <v-slider
                        id="review-rating-slider"
                        v-model="form.rating"
                        :min="0"
                        :max="10"
                        :step="1"
                        :ticks="ratingTicks"
                        :tick-labels="ratingTickLabels"
                        show-ticks="always"
                        :aria-label="t('reviews.form.ratingLabel')"
                        color="primary"
                        density="compact"
                        hide-details
                        data-testid="review-rating-input"
                    />
                    <div class="review-form__preview">
                        <div
                            class="review-stars"
                            role="img"
                            :aria-label="formRatingAriaLabel"
                        >
                            <v-icon
                                v-for="(icon, idx) in starIcons(form.rating)"
                                :key="idx"
                                :icon="icon"
                                color="amber-darken-2"
                                size="20"
                            />
                        </div>
                        <span data-testid="review-rating-value">
                            {{ t('reviews.ratingValue', { rating: form.rating }) }}
                        </span>
                    </div>
                </div>
                <v-textarea
                    v-model="form.comment"
                    :label="t('reviews.form.commentLabel')"
                    :placeholder="t('reviews.form.commentPlaceholder')"
                    :hint="t('reviews.form.commentHint', { count: form.comment.length, max: maxCommentLength })"
                    persistent-hint
                    :maxlength="maxCommentLength"
                    rows="3"
                    auto-grow
                    variant="outlined"
                    density="compact"
                    data-testid="review-comment-input"
                />
                <div class="review-form__actions">
                    <v-btn
                        color="primary"
                        variant="flat"
                        type="submit"
                        :loading="saving"
                        data-testid="review-submit"
                    >
                        {{ ownReview ? t('reviews.form.update') : t('reviews.form.submit') }}
                    </v-btn>
                    <v-btn
                        v-if="editing"
                        variant="text"
                        :disabled="saving"
                        data-testid="review-cancel-edit"
                        @click="cancelEdit"
                    >
                        {{ t('reviews.form.cancel') }}
                    </v-btn>
                </div>
            </v-form>

            <div v-if="!reviews.length" class="review-empty" data-testid="review-empty">
                <v-icon size="32" color="medium-emphasis">mdi-comment-text-outline</v-icon>
                <span>{{ t('reviews.empty') }}</span>
            </div>

            <ol v-else class="review-list" :aria-label="t('reviews.listLabel')">
                <li
                    v-for="review in reviews"
                    :key="review.id"
                    class="review-card"
                    :class="{ 'review-card--own': review.is_own }"
                    :data-review-id="review.id"
                    :data-review-status="review.status"
                >
                    <div class="review-card__head">
                        <v-avatar size="32" class="mr-2">
                            <v-img v-if="review.avatar" :src="review.avatar" :alt="review.nickname" />
                            <v-icon v-else>mdi-account-circle</v-icon>
                        </v-avatar>
                        <div class="review-card__identity">
                            <strong class="review-card__nickname">{{ review.nickname || t('reviews.anonymous') }}</strong>
                            <div class="review-card__meta">
                                <div
                                    class="review-stars"
                                    role="img"
                                    :aria-label="ratingAriaLabel(review.rating)"
                                >
                                    <v-icon
                                        v-for="(icon, idx) in starIcons(review.rating)"
                                        :key="idx"
                                        :icon="icon"
                                        color="amber-darken-2"
                                        size="16"
                                    />
                                </div>
                                <span class="review-card__score">{{ review.rating }}/10</span>
                                <v-chip
                                    v-if="review.is_own"
                                    size="x-small"
                                    color="primary"
                                    variant="tonal"
                                >
                                    {{ t('reviews.own') }}
                                </v-chip>
                                <v-chip
                                    v-if="review.status && review.status !== 'approved'"
                                    size="x-small"
                                    :color="review.status === 'pending' ? 'warning' : 'grey'"
                                    variant="tonal"
                                    :data-testid="`review-status-${review.status}`"
                                >
                                    {{ statusLabel(review.status) }}
                                </v-chip>
                            </div>
                        </div>
                        <div v-if="review.is_own" class="review-card__actions">
                            <v-btn
                                size="small"
                                variant="text"
                                prepend-icon="mdi-pencil-outline"
                                :disabled="saving"
                                data-testid="review-edit"
                                @click="startEdit(review)"
                            >
                                {{ t('reviews.edit') }}
                            </v-btn>
                            <v-btn
                                size="small"
                                variant="text"
                                color="error"
                                prepend-icon="mdi-delete-outline"
                                :disabled="saving"
                                data-testid="review-delete"
                                @click="openDeleteDialog"
                            >
                                {{ t('reviews.delete') }}
                            </v-btn>
                        </div>
                    </div>
                    <p v-if="review.comment" class="review-card__comment">
                        {{ review.comment }}
                    </p>
                    <div v-if="review.update_time" class="review-card__time">
                        {{ formatTime(review.update_time) }}
                    </div>
                </li>
            </ol>
        </template>

        <v-dialog
            v-model="deleteDialog"
            max-width="460"
            data-testid="review-delete-dialog"
            :aria-labelledby="`${headingId}-delete-title`"
        >
            <v-card>
                <v-card-title :id="`${headingId}-delete-title`">
                    {{ t('reviews.deleteTitle') }}
                </v-card-title>
                <v-card-text>
                    {{ t('reviews.deleteConfirm') }}
                </v-card-text>
                <v-card-actions>
                    <v-spacer />
                    <v-btn variant="text" @click="deleteDialog = false">
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        color="error"
                        :loading="deleting"
                        data-testid="review-delete-confirm"
                        @click="confirmDelete"
                    >
                        {{ t('reviews.delete') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </section>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, useId, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { useNuxtApp } from 'nuxt/app';

const props = defineProps({
    bookId: { type: [Number, String], required: true },
    isLogin: { type: Boolean, default: false },
    backend: { type: Function, default: null },
});

const MAX_COMMENT_LENGTH = 5000;
const DEFAULT_RATING = 8;
const headingId = useId();

const { t } = useI18n();
const backend = props.backend || useNuxtApp().$backend;

const stats = ref({
    reading_count: 0,
    finished_count: 0,
    favorite_count: 0,
    recommend_count: 0,
    rating_count: 0,
    rating_average: null,
});
const reviews = ref([]);
const ownReview = ref(null);
const loading = ref(true);
const loadError = ref('');
const feedback = ref(null);
const saving = ref(false);
const editing = ref(false);
const deleteDialog = ref(false);
const deleting = ref(false);
const form = reactive({
    rating: DEFAULT_RATING,
    comment: '',
});
const formRef = ref(null);

const ratingTicks = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
const ratingTickLabels = ratingTicks.map(String);
const maxCommentLength = MAX_COMMENT_LENGTH;

const averageText = computed(() => {
    const value = stats.value.rating_average;
    if (value === null || value === undefined) return '—';
    return Number(value).toFixed(1);
});

const averageDisplay = computed(() => {
    const value = stats.value.rating_average;
    if (value === null || value === undefined) return '—';
    return t('reviews.ratingValue', { rating: averageText.value });
});

const averageAriaLabel = computed(() => {
    const value = stats.value.rating_average;
    if (value === null || value === undefined) return t('reviews.noRating');
    return ratingAriaLabel(Number(value));
});

const formRatingAriaLabel = computed(() => ratingAriaLabel(form.rating));

function starIcons(rating) {
    const units = Number(rating);
    const safeUnits = Number.isFinite(units) ? Math.max(0, Math.min(10, units)) / 2 : 0;
    return [0, 1, 2, 3, 4].map((index) => {
        if (safeUnits >= index + 1) return 'mdi-star';
        if (safeUnits >= index + 0.5) return 'mdi-star-half-full';
        return 'mdi-star-outline';
    });
}

function ratingAriaLabel(rating) {
    if (rating === null || rating === undefined) return t('reviews.noRating');
    const stars = (Number(rating) / 2).toFixed(1);
    return t('reviews.starsLabel', { rating: Number(rating), stars });
}

function statusLabel(status) {
    return t(`reviews.status.${status}`);
}

function formatTime(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString();
}

function setFeedback(message, code = '') {
    feedback.value = { message, code };
}

function syncForm() {
    const own = ownReview.value;
    form.rating = own && Number.isInteger(own.rating) ? own.rating : DEFAULT_RATING;
    form.comment = own?.comment || '';
    editing.value = false;
}

async function loadData() {
    loading.value = true;
    loadError.value = '';
    try {
        const requests = [
            backend(`/book/${props.bookId}/social-stats`),
            backend(`/book/${props.bookId}/reviews`),
        ];
        if (props.isLogin) {
            requests.push(backend(`/book/${props.bookId}/review`));
        }
        const [statsRsp, listRsp, ownRsp] = await Promise.all(requests);
        if (statsRsp && statsRsp.err === 'ok') {
            stats.value = { ...stats.value, ...statsRsp };
        } else {
            loadError.value = statsRsp?.msg || t('reviews.loadError');
        }
        if (listRsp && listRsp.err === 'ok') {
            reviews.value = listRsp.reviews || [];
        } else {
            if (!loadError.value) loadError.value = listRsp?.msg || t('reviews.loadError');
        }
        if (ownRsp && ownRsp.err === 'ok') {
            ownReview.value = ownRsp.review || null;
        } else if (ownRsp) {
            ownReview.value = null;
            if (!loadError.value) loadError.value = ownRsp.msg || t('reviews.loadError');
        } else {
            ownReview.value = null;
        }
        syncForm();
    } catch (error) {
        loadError.value = t('reviews.loadError');
    } finally {
        loading.value = false;
    }
}

function startEdit(review) {
    if (!review) return;
    form.rating = Number(review.rating);
    form.comment = review.comment || '';
    editing.value = true;
    feedback.value = null;
    nextTick(() => {
        const formEl = formRef.value?.$el;
        formEl?.scrollIntoView?.({ block: 'center' });
        formEl?.querySelector?.('textarea')?.focus?.();
    });
}

function cancelEdit() {
    syncForm();
}

function openDeleteDialog() {
    deleteDialog.value = true;
}

async function submitReview() {
    if (!props.isLogin) return;
    feedback.value = null;
    const rating = Number(form.rating);
    if (!Number.isInteger(rating) || rating < 0 || rating > 10) {
        setFeedback(t('reviews.form.invalidRating'), 'params.invalid');
        return;
    }
    const comment = form.comment || '';
    if (comment.length > MAX_COMMENT_LENGTH) {
        setFeedback(t('reviews.form.commentTooLong', { max: MAX_COMMENT_LENGTH }), 'params.invalid');
        return;
    }
    saving.value = true;
    try {
        const rsp = await backend(`/book/${props.bookId}/review`, {
            method: 'POST',
            body: JSON.stringify({ rating, comment }),
        });
        if (!rsp || rsp.err !== 'ok') {
            setFeedback(rsp?.msg || t('reviews.form.failed'), rsp?.err || '');
            return;
        }
        editing.value = false;
        setFeedback('');
        feedback.value = null;
        await loadData();
        feedback.value = { message: t('reviews.form.success'), code: 'ok' };
    } catch (error) {
        setFeedback(t('reviews.form.failed'));
    } finally {
        saving.value = false;
    }
}

async function confirmDelete() {
    deleting.value = true;
    try {
        const rsp = await backend(`/book/${props.bookId}/review`, { method: 'DELETE' });
        deleteDialog.value = false;
        if (!rsp || rsp.err !== 'ok') {
            setFeedback(rsp?.msg || t('reviews.form.deleteFailed'), rsp?.err || '');
            return;
        }
        await loadData();
        feedback.value = { message: t('reviews.form.deleted'), code: 'ok' };
    } catch (error) {
        setFeedback(t('reviews.form.deleteFailed'));
    } finally {
        deleting.value = false;
    }
}

watch(() => props.bookId, () => {
    feedback.value = null;
    loadData();
});
watch(() => props.isLogin, () => {
    feedback.value = null;
    loadData();
});

onMounted(loadData);

defineExpose({
    stats,
    reviews,
    ownReview,
    form,
    loading,
    loadError,
    feedback,
    editing,
    saving,
    deleteDialog,
    loadData,
    startEdit,
    cancelEdit,
    submitReview,
    confirmDelete,
    openDeleteDialog,
    starIcons,
});
</script>

<style scoped>
.book-review-panel {
    margin-top: 24px;
    padding: 20px;
    border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
    border-radius: 12px;
    background: rgb(var(--v-theme-surface));
}

.book-review-panel__header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 16px;
}

.book-review-panel__title {
    display: flex;
    align-items: center;
    margin: 0;
    font-size: 1.15rem;
    font-weight: 600;
}

.review-summary {
    display: flex;
    flex-wrap: wrap;
    gap: 20px;
    align-items: center;
    padding: 14px;
    margin-bottom: 16px;
    border-radius: 10px;
    background: rgba(var(--v-theme-primary), 0.05);
}

.review-score {
    min-width: 130px;
    text-align: center;
}

.review-score__value {
    font-size: 2rem;
    font-weight: 700;
    line-height: 1.1;
}

.review-score__caption {
    margin-top: 2px;
    color: rgb(var(--v-theme-on-surface));
    opacity: 0.7;
    font-size: 0.8rem;
}

.review-stars {
    display: inline-flex;
    align-items: center;
    gap: 1px;
}

.review-stat-grid {
    display: grid;
    flex: 1 1 320px;
    grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
    gap: 10px;
}

.review-stat {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
    padding: 8px;
    border-radius: 8px;
    background: rgb(var(--v-theme-surface));
    font-size: 0.8rem;
    text-align: center;
}

.review-stat strong {
    font-size: 1.15rem;
}

.review-loading,
.review-empty {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 18px 8px;
    color: rgba(var(--v-theme-on-surface), 0.65);
}

.review-empty {
    flex-direction: column;
}

.review-form {
    padding: 14px;
    margin-bottom: 18px;
    border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
    border-radius: 10px;
}

.review-form__head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
}

.review-form__rating {
    margin-bottom: 10px;
}

.review-form__label {
    display: inline-block;
    margin-bottom: 2px;
    font-size: 0.85rem;
    font-weight: 500;
}

.review-form__preview {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: 2px;
    font-size: 0.85rem;
}

.review-form__actions {
    display: flex;
    gap: 8px;
    margin-top: 12px;
}

.review-list {
    padding: 0;
    margin: 0;
    list-style: none;
}

.review-card {
    padding: 12px 0;
    border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}

.review-card:first-child {
    border-top: 0;
}

.review-card--own {
    padding: 12px;
    border: 1px solid rgba(var(--v-theme-primary), 0.25);
    border-radius: 10px;
    background: rgba(var(--v-theme-primary), 0.03);
}

.review-card__head {
    display: flex;
    align-items: flex-start;
    gap: 4px;
}

.review-card__identity {
    flex: 1;
    min-width: 0;
}

.review-card__nickname {
    display: block;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.review-card__meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    margin-top: 2px;
}

.review-card__score {
    font-size: 0.78rem;
    color: rgba(var(--v-theme-on-surface), 0.65);
}

.review-card__actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
}

.review-card__comment {
    margin: 8px 0 0;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}

.review-card__time {
    margin-top: 4px;
    font-size: 0.75rem;
    color: rgba(var(--v-theme-on-surface), 0.6);
}

@media (max-width: 600px) {
    .book-review-panel {
        padding: 14px;
    }

    .review-summary {
        padding: 10px;
    }

    .review-card__head {
        flex-wrap: wrap;
    }

    .review-card__actions {
        width: 100%;
    }
}
</style>
