<template>
    <section class="mx-auto px-4 py-6">
        <v-progress-linear
            v-if="status === 'pending' || status === 'idle'"
            :aria-label="t('bookLists.loading')"
            indeterminate
        />
        <template v-else-if="data?.err === 'ok'">
            <h1 class="text-h5 mb-4 text-break">
                {{ data.name }}
            </h1>
            <BookCoverGrid
                :books="data.books"
                :empty-text="t('bookLists.emptySharedBooks')"
                show-title
                adaptive
            />
        </template>
        <v-alert
            v-else
            type="error"
            variant="tonal"
        >
            {{ data?.err === 'book_list.not_found' ? t('bookLists.unavailable') : t('bookLists.loadError') }}
        </v-alert>
    </section>
</template>

<script setup>
import { useI18n } from 'vue-i18n';
import BookCoverGrid from '@/components/BookCoverGrid.vue';

definePageMeta({ middleware: 'auth' });

const { t } = useI18n();
const route = useRoute();
const { $backend } = useNuxtApp();
const token = computed(() => String(route.params.token));
const { data, status } = useAsyncData(
    computed(() => `shared-book-list-${token.value}`),
    () => /^[0-9a-f]{64}$/.test(token.value)
        ? $backend(`/shared-book-list/${token.value}`, { cache: 'no-store' })
        : Promise.resolve({ err: 'book_list.not_found' }),
    { server: false, getCachedData: () => undefined },
);

useHead(() => ({
    title: data.value?.name || t('bookLists.sharedTitle'),
    meta: [{ name: 'referrer', content: 'no-referrer' }],
}));
</script>
