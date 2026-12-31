<template>
    <div>
        <v-row>
            <v-col cols="12">
                <h2>{{ title }}</h2>
                <v-divider class="mt-3 mb-0" />
            </v-col>

            <v-col
                v-if="searchMode"
                cols="12"
            >
                <SearchAdvancedPanel
                    v-model:open="drawerOpen"
                    :clauses="searchClauses"
                    :filters="activeFilters"
                    :loading="pendingApply"
                    :order="activeOrder"
                    :server-errors="serverErrors"
                    :sort="activeSort"
                    @apply="applyFilters"
                    @remove-clause="removeClause"
                    @update-sort="updateSort"
                />
                <v-alert
                    v-if="searchError"
                    class="mt-3"
                    data-testid="search-error"
                    role="alert"
                    type="error"
                    variant="tonal"
                >
                    <strong>{{ searchError.msg || '搜索条件有误' }}</strong>
                    <ul v-if="serverErrors.length">
                        <li
                            v-for="(error, index) in serverErrors"
                            :key="`${error.path || error.code}-${index}`"
                        >
                            {{ error.message }}
                        </li>
                    </ul>
                </v-alert>
            </v-col>

            <v-col cols="12">
                <BookCards
                    :books="books"
                    :show-empty-state="loaded && books.length === 0"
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
import { computed, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useAsyncData, useNuxtApp } from 'nuxt/app';
import { useMainStore } from '@/stores/main';
import SearchAdvancedPanel from '@/components/SearchAdvancedPanel.vue';

const props = defineProps({
    searchMode: { type: Boolean, default: false },
});

const route = useRoute();
const router = useRouter();
const store = useMainStore();
const { $backend } = useNuxtApp();

store.setNavbar(true);

const page_size = ref(60);
const page = ref(1);
const drawerOpen = ref(false);
const pendingApply = ref(false);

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
const searchError = computed(() => (
    props.searchMode && ['params.search.invalid', 'params.invalid'].includes(listData.value?.err)
        ? listData.value
        : null
));
const serverErrors = computed(() => {
    const errors = listData.value?.errors;
    return Array.isArray(errors) && listData.value?.err === 'params.search.invalid' ? errors : [];
});

function parseFiltersQuery(value) {
    if (!value) return null;
    if (typeof value === 'object') {
        return Array.isArray(value.clauses) ? value : null;
    }
    if (typeof value !== 'string' || !value.trim()) return null;
    try {
        const parsed = JSON.parse(value);
        return parsed && Array.isArray(parsed.clauses) ? parsed : null;
    } catch {
        return null;
    }
}

const searchClauses = computed(() => {
    if (loaded.value && Array.isArray(listData.value?.clauses)) {
        return listData.value.clauses;
    }
    return [];
});
const activeFilters = computed(() => {
    if (loaded.value && listData.value?.search?.filters) {
        return listData.value.search.filters;
    }
    return parseFiltersQuery(route.query.filters);
});
const activeSort = computed(() => {
    if (loaded.value && listData.value?.search?.sort) {
        return listData.value.search.sort;
    }
    return typeof route.query.sort === 'string' ? route.query.sort : '';
});
const activeOrder = computed(() => {
    if (loaded.value && listData.value?.search?.order) {
        return listData.value.search.order;
    }
    return typeof route.query.order === 'string' ? route.query.order : '';
});

function querySignature(query) {
    return Object.keys(query)
        .filter(key => query[key] !== undefined)
        .sort()
        .map(key => {
            const value = query[key];
            return `${key}=${Array.isArray(value) ? value.join(',') : value}`;
        })
        .join('&');
}

function pushSearchQuery(nextQuery) {
    if (querySignature(route.query) === querySignature(nextQuery)) {
        return false;
    }
    router.push({ path: route.path || '/search', query: nextQuery });
    return true;
}

function applyFilters(payload) {
    const nextQuery = { ...route.query };
    if (payload.filters) {
        nextQuery.filters = JSON.stringify(payload.filters);
    } else {
        delete nextQuery.filters;
    }
    delete nextQuery.start;
    const changed = pushSearchQuery(nextQuery);
    if (!changed) {
        drawerOpen.value = false;
        pendingApply.value = false;
        return;
    }
    pendingApply.value = true;
}

function removeClause(clause) {
    if (!clause) return;
    const nextQuery = { ...route.query };
    if (clause.kind === 'keyword' || clause.kind === 'raw') {
        delete nextQuery.name;
    } else if (clause.kind === 'filter') {
        const current = parseFiltersQuery(nextQuery.filters) || activeFilters.value;
        if (current && Array.isArray(current.clauses)) {
            const filters = {
                schema_version: current.schema_version || 1,
                match: current.match === 'any' ? 'any' : 'all',
                clauses: current.clauses.slice(),
            };
            const index = typeof clause.index === 'number' ? clause.index : -1;
            if (index >= 0 && index < filters.clauses.length) {
                filters.clauses.splice(index, 1);
            }
            if (filters.clauses.length) {
                nextQuery.filters = JSON.stringify(filters);
            } else {
                delete nextQuery.filters;
            }
        }
    }
    delete nextQuery.start;
    pushSearchQuery(nextQuery);
}

function updateSort(payload) {
    const nextQuery = { ...route.query };
    if (payload.sort) {
        nextQuery.sort = payload.sort;
        nextQuery.order = payload.order || 'asc';
    } else {
        delete nextQuery.sort;
        delete nextQuery.order;
    }
    delete nextQuery.start;
    pushSearchQuery(nextQuery);
}

watch(() => listData.value, value => {
    if (!pendingApply.value) return;
    pendingApply.value = false;
    if (value?.err === 'ok') {
        drawerOpen.value = false;
    }
});

// Calculate page from query
if (route.query.start) {
    page.value = 1 + Math.floor(parseInt(route.query.start) / page_size.value);
}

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

// 不再需要 watch，因为 useAsyncData 已经监听了路由变化

useHead({
    title: () => title.value
});
</script>
