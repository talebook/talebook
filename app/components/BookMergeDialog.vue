<template>
    <v-dialog
        v-model="open"
        :persistent="submitting"
        max-width="580"
        aria-labelledby="book-merge-title"
    >
        <template #activator="{ props: activatorProps }">
            <slot
                name="activator"
                :props="activatorProps"
            />
        </template>
        <v-card>
            <v-card-title id="book-merge-title">
                {{ resultId ? t('bookMerge.complete') : t('bookMerge.action') }}
            </v-card-title>
            <v-card-text v-if="resultId">
                {{ t('bookMerge.success') }}
                <v-alert
                    v-if="cleanupPending"
                    type="warning"
                    variant="tonal"
                    role="status"
                    class="mt-3"
                >
                    <span class="merge-cleanup-note">{{ t('bookMerge.cleanupPending') }}</span>
                </v-alert>
                <v-alert
                    v-if="errorMessage"
                    type="error"
                    variant="tonal"
                    role="alert"
                    class="mt-3"
                >
                    {{ errorMessage }}
                </v-alert>
            </v-card-text>
            <v-card-actions
                v-if="resultId"
                class="flex-wrap ga-2"
            >
                <v-spacer />
                <v-btn
                    v-if="cleanupPending"
                    ref="retryCleanupButton"
                    :loading="submitting"
                    :disabled="submitting"
                    @click="submitRequest"
                >
                    {{ t('bookMerge.retryCleanup') }}
                </v-btn>
                <v-btn
                    :disabled="submitting"
                    @click="open = false"
                >
                    {{ t('common.close') }}
                </v-btn>
                <v-btn
                    ref="viewBookButton"
                    :to="'/book/' + resultId"
                    :disabled="submitting"
                    color="primary"
                    variant="flat"
                    @click="open = false"
                >
                    {{ t('bookMerge.viewBook') }}
                </v-btn>
            </v-card-actions>
            <v-card-text v-if="!resultId">
                <p class="mb-3">
                    {{ t('bookMerge.chooseMetadata') }}
                </p>
                <v-radio-group
                    v-model="targetId"
                    :aria-label="t('bookMerge.chooseMetadata')"
                    :disabled="submitting"
                    hide-details
                >
                    <v-radio
                        v-for="book in books"
                        :key="book.id"
                        :value="book.id"
                        :data-testid="'merge-target-' + book.id"
                        class="merge-option"
                    >
                        <template #label>
                            <div class="d-flex align-center ga-3 py-2">
                                <v-img
                                    :src="book.thumb || book.img"
                                    width="36"
                                    height="50"
                                    class="flex-grow-0 flex-shrink-0"
                                    alt=""
                                    cover
                                />
                                <div class="merge-metadata">
                                    <span class="font-weight-medium">{{ book.title }}</span>
                                    <div class="text-body-2">
                                        {{ book.author || book.authors?.join(', ') }} · #{{ book.id }}
                                    </div>
                                    <div
                                        v-if="book.formats?.length"
                                        class="text-body-2"
                                    >
                                        {{ book.formats.join(' / ') }}
                                    </div>
                                    <p
                                        v-if="book.comments"
                                        class="text-body-2 merge-summary"
                                    >
                                        {{ bookSummary(book.comments) }}
                                    </p>
                                </div>
                            </div>
                        </template>
                    </v-radio>
                </v-radio-group>
                <p class="mt-3 text-body-2">
                    {{ t('bookMerge.resultNote') }}
                </p>
                <v-alert
                    v-if="errorMessage"
                    type="error"
                    variant="tonal"
                    role="alert"
                    class="mt-3"
                >
                    {{ errorMessage }}
                </v-alert>
            </v-card-text>
            <v-card-actions v-if="!resultId">
                <v-spacer />
                <v-btn
                    :disabled="submitting"
                    @click="open = false"
                >
                    {{ t('common.cancel') }}
                </v-btn>
                <v-btn
                    color="primary"
                    variant="flat"
                    :loading="submitting"
                    :disabled="submitting || !targetId || books.length < 2"
                    data-testid="confirm-book-merge"
                    @click="merge"
                >
                    {{ t('bookMerge.confirm') }}
                </v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { nextTick, ref, watch } from 'vue';
import { useNuxtApp } from 'nuxt/app';
import { useI18n } from 'vue-i18n';
import { bookSummary } from '@/utils/book-summary';

const open = ref(false);
const props = defineProps({ books: { type: Array, required: true } });
const emit = defineEmits(['merged']);
const { $backend } = useNuxtApp();
const { t } = useI18n();

const targetId = ref(null);
const submitting = ref(false);
const resultId = ref(null);
const cleanupPending = ref(false);
const requestBody = ref('');
const retryCleanupButton = ref(null);
const viewBookButton = ref(null);
const errorMessage = ref('');

watch(open, (value) => {
    if (value) {
        resultId.value = null;
        cleanupPending.value = false;
        requestBody.value = '';
        targetId.value = null;
        errorMessage.value = '';
    } else if (resultId.value) {
        emit('merged');
    }
});

function merge() {
    if (submitting.value || !targetId.value || props.books.length < 2) return;
    requestBody.value = JSON.stringify({ idlist: props.books.map(book => book.id), target_id: targetId.value });
    return submitRequest();
}

async function submitRequest() {
    if (submitting.value || !requestBody.value) return;
    submitting.value = true;
    errorMessage.value = '';
    const failureKey = resultId.value ? 'bookMerge.cleanupRetryFailed' : 'bookMerge.failed';
    try {
        const response = await $backend('/book/merge', { method: 'POST', body: requestBody.value });
        if (response.err === 'ok') {
            resultId.value = response.book_id;
            cleanupPending.value = response.cleanup_pending === true;
        } else if (!resultId.value && response.err === 'format.conflict' && response.formats?.length) {
            errorMessage.value = t('bookMerge.formatConflict', { formats: response.formats.join(', ') });
        } else {
            errorMessage.value = response.msg || t(failureKey);
        }
    } catch {
        errorMessage.value = t(failureKey);
    } finally {
        submitting.value = false;
        if (resultId.value) {
            await nextTick();
            const action = cleanupPending.value ? retryCleanupButton.value : viewBookButton.value;
            action?.$el.focus();
        }
    }
}
</script>

<style scoped>
.merge-cleanup-note {
    color: rgb(var(--v-theme-on-surface));
}

.merge-option :deep(.v-label) {
    flex: 1;
    min-width: 0;
    white-space: normal;
    opacity: 1;
}
.merge-metadata {
    overflow-wrap: anywhere;
}
.merge-summary {
    display: -webkit-box;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 2;
    overflow: hidden;
}
</style>
