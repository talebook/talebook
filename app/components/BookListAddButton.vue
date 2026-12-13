<template>
    <v-dialog
        v-model="open"
        max-width="480"
        :aria-label="t('bookLists.addBook')"
        :persistent="saving"
    >
        <template #activator="{ props }">
            <v-btn
                v-bind="props"
                variant="tonal"
                color="primary"
                prepend-icon="mdi-playlist-plus"
            >
                {{ t('bookLists.addBook') }}
            </v-btn>
        </template>
        <v-card :title="t('bookLists.addBook')">
            <v-card-text>
                <v-progress-linear
                    v-if="loading"
                    :aria-label="t('bookLists.loading')"
                    indeterminate
                />
                <v-alert
                    v-if="message"
                    :type="added ? 'success' : 'error'"
                    role="status"
                    variant="tonal"
                >
                    {{ message }}
                </v-alert>
                <v-select
                    v-if="lists.length && !added"
                    v-model="listId"
                    class="mt-3"
                    :items="lists"
                    item-title="name"
                    item-value="id"
                    :label="t('bookLists.selectList')"
                    :disabled="saving"
                    hide-details
                />
                <NuxtLink
                    v-else-if="!loading && !message"
                    to="/me/book-list"
                >
                    {{ t('bookLists.createFirst') }}
                </NuxtLink>
            </v-card-text>
            <v-card-actions>
                <v-spacer />
                <v-btn
                    :disabled="saving"
                    @click="open = false"
                >
                    {{ t('common.close') }}
                </v-btn>
                <v-btn
                    v-if="lists.length && !added"
                    color="primary"
                    :disabled="listId === null"
                    :loading="saving"
                    @click="addBook"
                >
                    {{ t('bookLists.add') }}
                </v-btn>
            </v-card-actions>
        </v-card>
    </v-dialog>
</template>

<script setup>
import { useI18n } from 'vue-i18n';

const props = defineProps({ bookId: { type: Number, required: true } });
const { t } = useI18n();
const { $backend } = useNuxtApp();
const open = ref(false);
const lists = ref([]);
const listId = ref(null);
const message = ref('');
const loading = ref(false);
const saving = ref(false);
const added = ref(false);

watch(open, async (visible, _, onCleanup) => {
    if (!visible) return;
    const controller = new AbortController();
    onCleanup(() => controller.abort());
    lists.value = [];
    listId.value = null;
    message.value = '';
    added.value = false;
    loading.value = true;
    try {
        const result = await $backend('/book-list', { signal: controller.signal });
        if (result.err !== 'ok') throw new Error();
        if (!controller.signal.aborted) lists.value = result.lists;
    } catch {
        if (!controller.signal.aborted) message.value = t('bookLists.loadError');
    } finally {
        if (!controller.signal.aborted) loading.value = false;
    }
});

async function addBook() {
    if (listId.value === null || saving.value) return;
    saving.value = true;
    message.value = '';
    try {
        const result = await $backend(`/book-list/${listId.value}/book/${props.bookId}`, { method: 'PUT' });
        if (result.err === 'params.book.invalid') throw new Error(t('bookLists.bookUnavailable'));
        if (result.err !== 'ok') throw new Error(t('bookLists.saveError'));
        added.value = true;
        message.value = t('bookLists.added');
    } catch (error) {
        message.value = error instanceof Error && error.message ? error.message : t('bookLists.saveError');
    } finally {
        saving.value = false;
    }
}
</script>
