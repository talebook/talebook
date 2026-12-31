
<template>
    <div>
        <v-row>
            <v-col cols="12">
                <h2>{{ title }}</h2>
                <v-divider class="mt-3 mb-0" />
            </v-col>

            <v-col
                v-if="isSeries && loaded"
                cols="12"
                class="d-flex flex-wrap align-center"
            >
                <v-btn-toggle
                    :model-value="sortMode"
                    density="compact"
                    mandatory
                    data-testid="series-sort-toggle"
                    @update:model-value="change_sort"
                >
                    <v-btn value="series_index">
                        {{ $t('book.sortBySeriesIndex') }}
                    </v-btn>
                    <v-btn value="title">
                        {{ $t('book.sortByTitle') }}
                    </v-btn>
                    <v-btn value="pubdate">
                        {{ $t('book.sortByPubdate') }}
                    </v-btn>
                </v-btn-toggle>
            </v-col>

            <v-col
                v-if="seriesWarnings"
                cols="12"
            >
                <v-alert
                    type="warning"
                    variant="tonal"
                    density="compact"
                    role="status"
                    class="mb-4"
                    data-testid="series-index-warnings"
                >
                    <div v-if="seriesWarnings.duplicates">
                        {{ $t('book.seriesIndexDuplicateWarning', { indexes: seriesWarnings.duplicates }) }}
                    </div>
                    <div v-if="seriesWarnings.missingCount">
                        {{ $t('book.seriesIndexMissingWarning', { count: seriesWarnings.missingCount }) }}
                    </div>
                </v-alert>
            </v-col>

            <v-col cols="12">
                <BookCards
                    :books="books"
                    :show-empty-state="loaded && books.length === 0"
                    :show-series-index="isSeries"
                />
            </v-col>

            <v-col cols="12">
                <v-container class="max-width">
                    <v-pagination
                        v-if="page_cnt > 1"
                        v-model="page"
                        :length="page_cnt"
                        rounded="circle"
                        @update:model-value="change_page"
                    />
                </v-container>
            </v-col>
        </v-row>
    </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useAsyncData, useNuxtApp } from 'nuxt/app';
import { useMainStore } from '@/stores/main';
import { formatSeriesIndex } from '~/utils/series-index';

const route = useRoute();
const router = useRouter();
const store = useMainStore();
const { $backend } = useNuxtApp();

store.setNavbar(true);

const page_size = ref(60);
const page = ref(1);

const loadData = async () => {
    try {
        return await $backend(route.fullPath);
    } catch (e) {
        console.error(e);
        return { err: 'book_list.load_failed' };
    }
};

// 使用 useAsyncData，它会自动处理异步数据
const { data: listData } = useAsyncData(
    'book-list-' + route.fullPath,
    () => loadData(),
    {
        watch: [() => route.fullPath] // 自动监听路由变化
    }
);

// 页面在服务端请求书单后，客户端注水不会再次执行 useAsyncData handler。
// 渲染状态必须直接来自 Nuxt 序列化的 data，不能只依赖 handler 内修改的局部 ref。
const loaded = computed(() => listData.value?.err === 'ok');
const title = computed(() => loaded.value ? listData.value?.title || '' : '');
const books = computed(() => loaded.value && Array.isArray(listData.value?.books) ? listData.value.books : []);
const total = computed(() => loaded.value ? Number(listData.value?.total) || 0 : 0);
const isSeries = computed(() => route.params?.meta === 'series' || route.path?.startsWith('/series/') === true);
const SERIES_SORT_MODES = ['series_index', 'title', 'pubdate'];
const sortMode = computed(() => {
    const requested = typeof route.query?.sort === 'string' ? route.query.sort : '';
    if (SERIES_SORT_MODES.includes(requested)) {
        return requested;
    }
    return SERIES_SORT_MODES.includes(listData.value?.sort) ? listData.value.sort : 'series_index';
});
const seriesWarnings = computed(() => {
    const warnings = listData.value?.series_index_warnings;
    if (!warnings) {
        return null;
    }
    const duplicates = (warnings.duplicates || [])
        .map(item => formatSeriesIndex(item.index))
        .filter(Boolean)
        .join(', ');
    const missingCount = Array.isArray(warnings.missing) ? warnings.missing.length : 0;
    if (!duplicates && !missingCount) {
        return null;
    }
    return { duplicates, missingCount };
});

// Keep the selected page synchronized with the route query (sort changes remove start).
const pageFromQuery = () => {
    const start = parseInt(route.query.start, 10);
    return Number.isFinite(start) && start > 0 ? 1 + Math.floor(start / page_size.value) : 1;
};
page.value = pageFromQuery();
watch(() => route.query.start, () => {
    page.value = pageFromQuery();
});

const page_cnt = computed(() => {
    return total.value > 0 ? Math.max(1, Math.ceil(total.value / page_size.value)) : 0;
});

const change_page = (val) => {
    var r = { ...route.query };
    if (val < 1) val = 1;
    r.start = (val - 1) * page_size.value;
    r.size = page_size.value;
    router.push({ query: r });
};

const change_sort = (value) => {
    const query = { ...route.query };
    if (value === 'series_index') {
        delete query.sort;
    } else {
        query.sort = value;
    }
    delete query.start;
    page.value = 1;
    router.push({ query });
};

// 不再需要 watch，因为 useAsyncData 已经监听了路由变化

useHead({
    title: () => title.value
});
</script>
