<template>
    <div>
        <UpNextQueue
            :books="upNext.books"
            :candidates="upNext.candidates"
            :limit="upNext.limit"
            :loading="upNextLoading"
            :error="upNextError"
            :saving="upNextSaving"
            @add="addToUpNext"
            @remove="removeFromUpNext"
            @move="moveUpNext"
            @retry="loadUpNext"
        />
        <BookCoverGrid
            :books="books"
            :empty-text="t('shelf.empty')"
            key-prefix="shelf"
            sm="3"
            md="2"
            show-title
        >
            <template #book-actions="{ book }">
                <div class="shelf-book-action">
                    <v-btn
                        size="small"
                        variant="tonal"
                        :color="isInUpNext(book.id) ? 'error' : 'primary'"
                        :disabled="upNextSaving || (!isInUpNext(book.id) && upNextFull)"
                        :data-testid="`shelf-up-next-toggle-${book.id}`"
                        @click="toggleUpNext(book)"
                    >
                        <v-icon start size="small">
                            {{ isInUpNext(book.id) ? 'mdi-playlist-remove' : 'mdi-playlist-plus' }}
                        </v-icon>
                        {{ isInUpNext(book.id) ? t('shelf.upNext.remove') : t('shelf.upNext.add') }}
                    </v-btn>
                </div>
            </template>
        </BookCoverGrid>
    </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue';
import BookCoverGrid from '@/components/BookCoverGrid.vue';
import UpNextQueue from '@/components/UpNextQueue.vue';
import { useMainStore } from '@/stores/main';
import { useI18n } from 'vue-i18n';

const { $backend, $alert } = useNuxtApp();
const mainStore = useMainStore();
const { t } = useI18n();

const books = ref([]);
const upNext = ref({ books: [], candidates: [], limit: 5, total: 0 });
const upNextLoading = ref(true);
const upNextError = ref('');
const upNextSaving = ref(false);

const queueIds = computed(() => new Set((upNext.value.books || []).map(book => book.id)));
const upNextFull = computed(() => (upNext.value.books || []).length >= upNext.value.limit);
const isInUpNext = (bookId) => queueIds.value.has(bookId);

useHead({
    title: () => t('shelf.pageTitle'),
});

const applyUpNextResponse = (rsp) => {
    upNext.value = {
        books: rsp.books || [],
        candidates: rsp.candidates || [],
        limit: rsp.limit || 5,
        total: rsp.total || 0,
    };
};

const loadShelf = () => {
    $backend('/shelf').then(rsp => {
        if (rsp.err === 'ok') {
            books.value = rsp.books || [];
        }
    });
};

const loadUpNext = async () => {
    upNextLoading.value = true;
    upNextError.value = '';
    try {
        const rsp = await $backend('/shelf/up-next');
        if (rsp.err === 'ok') {
            applyUpNextResponse(rsp);
        } else {
            upNextError.value = rsp.msg || t('shelf.upNext.loadFailed');
        }
    } catch (error) {
        upNextError.value = t('shelf.upNext.loadFailed');
    } finally {
        upNextLoading.value = false;
    }
};

const saveQueue = async (bookIds, successKey) => {
    upNextSaving.value = true;
    try {
        const rsp = await $backend('/shelf/up-next', {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ book_ids: bookIds }),
        });
        if (rsp.err === 'ok') {
            applyUpNextResponse(rsp);
            if (successKey) {
                $alert('success', t(successKey));
            }
            return true;
        }
        if (rsp.err === 'params.limit_exceeded') {
            $alert('error', t('shelf.upNext.limitReached', { limit: rsp.limit || upNext.value.limit }));
        } else {
            $alert('error', rsp.msg || t('shelf.upNext.operationFailed'));
        }
        return false;
    } catch (error) {
        $alert('error', t('shelf.upNext.operationFailed'));
        return false;
    } finally {
        upNextSaving.value = false;
    }
};

const currentQueueIds = () => (upNext.value.books || []).map(book => book.id);

const addToUpNext = async (book) => {
    const ids = currentQueueIds();
    if (ids.includes(book.id)) {
        return;
    }
    if (ids.length >= upNext.value.limit) {
        $alert('error', t('shelf.upNext.limitReached', { limit: upNext.value.limit }));
        return;
    }
    await saveQueue([...ids, book.id], 'shelf.upNext.added');
};

const removeFromUpNext = async (book) => {
    await saveQueue(currentQueueIds().filter(id => id !== book.id), 'shelf.upNext.removed');
};

const moveUpNext = async (book, direction) => {
    const ids = currentQueueIds();
    const index = ids.indexOf(book.id);
    const target = index + direction;
    if (index < 0 || target < 0 || target >= ids.length) {
        return;
    }
    const next = [...ids];
    [next[index], next[target]] = [next[target], next[index]];
    await saveQueue(next, 'shelf.upNext.reordered');
};

const toggleUpNext = (book) => {
    if (isInUpNext(book.id)) {
        return removeFromUpNext(book);
    }
    return addToUpNext(book);
};

onMounted(() => {
    mainStore.setNavbar(true);
    loadShelf();
    loadUpNext();
});
</script>

<style scoped>
.shelf-book-action {
    display: flex;
    justify-content: center;
    padding: 0 4px 8px;
}
</style>
