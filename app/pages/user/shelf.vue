<template>
    <div>
        <nav
            class="d-flex flex-wrap ga-2 mb-4"
            :aria-label="t('shelf.pageTitle')"
        >
            <v-btn
                :to="shelfLocation()"
                exact
                :variant="folder === null ? 'tonal' : 'text'"
                :aria-current="folder === null ? 'page' : undefined"
            >
                {{ t('shelf.pageTitle') }}
            </v-btn>
            <v-btn
                :to="shelfLocation(0)"
                exact
                :variant="folder !== null ? 'tonal' : 'text'"
                :aria-current="folder === '0' ? 'page' : undefined"
            >
                {{ t('shelf.importedFolders') }}
            </v-btn>
        </nav>
        <nav
            v-if="trail.length"
            class="d-flex flex-wrap align-center ga-2 mb-3"
            :aria-label="t('shelf.folderPath')"
        >
            <span
                v-for="(part, index) in trail"
                :key="part.id"
                class="d-inline-flex align-center ga-2 shelf-folder-path"
            >
                <v-icon
                    v-if="index"
                    icon="mdi-chevron-right"
                    size="small"
                    aria-hidden="true"
                />
                <NuxtLink
                    v-if="String(part.id) !== folder"
                    v-slot="{ href, navigate }"
                    :to="shelfLocation(part.id)"
                    custom
                >
                    <a
                        :href="href"
                        class="text-high-emphasis text-decoration-underline shelf-folder-link"
                        @click="navigate"
                    >
                        {{ part.name }}
                    </a>
                </NuxtLink>
                <span
                    v-else
                    aria-current="location"
                >{{ part.name }}</span>
            </span>
        </nav>
        <p
            v-if="loading"
            role="status"
            class="text-medium-emphasis"
        >
            {{ t('shelf.loading') }}
        </p>
        <v-alert
            v-else-if="failed"
            type="error"
            variant="tonal"
        >
            {{ t('shelf.loadFailed') }}
        </v-alert>
        <v-list
            v-else-if="folders.length"
            class="mb-4"
            :aria-label="t('shelf.importedFolders')"
        >
            <v-list-item
                v-for="child in folders"
                :key="child.id"
                :to="shelfLocation(child.id)"
                exact
                prepend-icon="mdi-folder-outline"
                append-icon="mdi-chevron-right"
            >
                <v-list-item-title class="shelf-folder-path">
                    {{ child.name }}
                </v-list-item-title>
            </v-list-item>
        </v-list>
        <BookCoverGrid
            v-if="!loading && !failed && (books.length || !folders.length)"
            :books="books"
            :empty-text="t(folder === null ? 'shelf.empty' : 'shelf.emptyFolders')"
            key-prefix="shelf"
            sm="3"
            md="2"
            show-title
        />
    </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import BookCoverGrid from '@/components/BookCoverGrid.vue';
import { useMainStore } from '@/stores/main';
import { useI18n } from 'vue-i18n';

const { $backend } = useNuxtApp();
const mainStore = useMainStore();
const { t } = useI18n();
const route = useRoute();

const books = ref([]);
const folders = ref([]);
const trail = ref([]);
const loading = ref(true);
const failed = ref(false);
const folder = computed(() => route.query.folder ?? null);

// 无 folder 参数时展示个人书架。目录根使用 0，仍走导入分类接口。
function shelfLocation(id = null) {
    const query = { ...route.query };
    if (id === null) {
        delete query.folder;
    } else {
        query.folder = String(id);
    }
    return { path: route.path, query };
}

useHead({
    title: () => t('shelf.pageTitle'),
});

onMounted(() => {
    mainStore.setNavbar(true);
    watch(folder, async (id, _, onCleanup) => {
        // 目录切换后，旧请求可能更晚返回。只让当前请求更新列表、错误和加载状态。
        let current = true;
        onCleanup(() => { current = false; });
        loading.value = true;
        failed.value = false;
        books.value = [];
        folders.value = [];
        trail.value = [];
        try {
            const url = id === null ? '/shelf' : `/shelf?folder=${encodeURIComponent(id)}`;
            const rsp = await $backend(url);
            if (current && rsp?.err === 'ok') {
                books.value = rsp.books || [];
                folders.value = rsp.folders || [];
                trail.value = rsp.trail || [];
            } else if (current) {
                failed.value = true;
            }
        } catch {
            if (current) failed.value = true;
        } finally {
            if (current) loading.value = false;
        }
    }, { immediate: true });
});
</script>

<style scoped>
.shelf-folder-path {
    min-width: 0;
    white-space: normal;
    overflow-wrap: anywhere;
}

.shelf-folder-link {
    display: inline-flex;
    min-height: 36px;
    align-items: center;
}
</style>
