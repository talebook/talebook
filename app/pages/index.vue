<template>
    <div>
        <h1 class="d-sr-only">
            {{ t('navigation.home') }}
        </h1>
        <v-row v-if="indexData?.recommendations_enabled !== false">
            <v-col cols="12">
                <h2 class="ma-0 title">
                    {{ t('navigation.recommended') }}
                </h2>
            </v-col>
            <v-col
                v-if="get_random_books.length"
                cols="12"
            >
                <div class="recommendation-grid">
                    <div
                        v-for="(book,idx) in get_random_books"
                        :key="'rec'+idx+book.id"
                        class="book-card"
                    >
                        <RecommendationBookCard :book="book" />
                    </div>
                </div>
            </v-col>
            <!-- 空状态提示 -->
            <v-col
                v-if="!indexPending && get_random_books.length === 0"
                cols="12"
            >
                <v-card class="ma-1 pa-6 text-center">
                    <v-icon
                        large
                        color="grey lighten-2"
                    >
                        mdi-book-open-variant
                    </v-icon>
                    <h3 class="text-h6 grey--text">
                        {{ t(indexData?.visible_books_count ? 'index.noUnreadRecommendations' : 'library.noBooks') }}
                    </h3>
                    <p class="text-caption grey--text">
                        {{ t(indexData?.visible_books_count ? 'index.noUnreadRecommendationsHint' : 'library.addBooksFirst') }}
                    </p>
                </v-card>
            </v-col>
        </v-row>
        <v-row>
            <v-col cols="12">
                <v-divider class="new-legend" />
                <h2 class="ma-0 title">
                    {{ t('index.newReleases') }}
                </h2>
            </v-col>
            <v-col cols="12">
                <BookCards :books="get_recent_books" />
            </v-col>
        </v-row>
        <v-row v-if="recentReviews.length">
            <v-col cols="12">
                <v-divider class="new-legend" />
                <h2 class="ma-0 title">
                    {{ t('index.recentReviews') }}
                </h2>
            </v-col>
            <v-col
                v-for="review in recentReviews"
                :key="'review-'+review.id"
                cols="12"
                md="6"
            >
                <v-card
                    :to="'/book/' + review.book.id"
                    class="recent-review-card h-100"
                    variant="outlined"
                    data-testid="recent-review-card"
                >
                    <v-card-item>
                        <template #prepend>
                            <v-avatar size="44" rounded="4">
                                <v-img
                                    v-if="review.book.img"
                                    :src="review.book.img"
                                    :alt="review.book.title"
                                />
                                <v-icon v-else>mdi-book-open-page-variant</v-icon>
                            </v-avatar>
                        </template>
                        <v-card-title class="recent-review-card__book">
                            {{ review.book.title }}
                        </v-card-title>
                        <v-card-subtitle>
                            {{ review.book.author }}
                        </v-card-subtitle>
                    </v-card-item>
                    <v-card-text>
                        <div class="recent-review-card__meta">
                            <div
                                class="recent-review-card__stars"
                                role="img"
                                :aria-label="t('reviews.starsLabel', { rating: review.rating, stars: (review.rating / 2).toFixed(1) })"
                            >
                                <v-icon
                                    v-for="(icon, idx) in starIcons(review.rating)"
                                    :key="idx"
                                    :icon="icon"
                                    color="amber-darken-2"
                                    size="16"
                                />
                            </div>
                            <span class="recent-review-card__score">{{ review.rating }}/10</span>
                            <span class="recent-review-card__reader">{{ review.nickname || t('reviews.anonymous') }}</span>
                        </div>
                        <p
                            v-if="review.comment"
                            class="recent-review-card__comment"
                        >
                            {{ review.comment }}
                        </p>
                    </v-card-text>
                </v-card>
            </v-col>
        </v-row>
        <v-row>
            <v-col cols="12">
                <v-divider class="new-legend" />
                <h2 class="ma-0 title">
                    {{ t('index.browseByCategory') }}
                </h2>
            </v-col>
            <v-col
                v-for="nav in navs"
                :key="nav.text"
                cols="12"
                sm="6"
                md="4"
            >
                <v-card outlined>
                    <v-list>
                        <v-list-item
                            :to="nav.href"
                            :title="nav.text"
                            :subtitle="nav.subtitle"
                        >
                            <template #prepend>
                                <v-avatar color="primary">
                                    <v-icon color="white">
                                        {{ nav.icon }}
                                    </v-icon>
                                </v-avatar>
                            </template>
                            <template #append>
                                <v-icon>mdi-arrow-right</v-icon>
                            </template>
                        </v-list-item>
                    </v-list>
                </v-card>
            </v-col>
        </v-row>
    </div>
</template>

<script setup>
import { computed, onMounted } from 'vue';
import { useAsyncData, useNuxtApp, useRoute } from 'nuxt/app';
import { useI18n } from 'vue-i18n';
import { useMainStore } from '@/stores/main';
import RecommendationBookCard from '@/components/RecommendationBookCard.vue';

definePageMeta({ middleware: 'home-auth' });

const store = useMainStore();
const { $backend, $alert } = useNuxtApp();
const route = useRoute();
const { t } = useI18n();

onMounted(() => {
    // 处理URL参数中的错误信息
    if (route.query.err === 'opds_disabled' && route.query.msg) {
        if ($alert) {
            $alert('error', route.query.msg);
        }
    }
});

// 每次返回首页都按当前账号和阅读状态重新计算推荐。
const { data: indexData, pending: indexPending } = useAsyncData(
    'index',
    () => $backend('/index'),
    { getCachedData: () => undefined }
);

store.setNavbar(true);

// 使用计算属性直接处理数据
const navs = computed(() => [
    { icon: 'mdi-widgets',        href:'/nav',       text: t('navigation.browse'),  subtitle: t('counts.books', { count: store.sys.books || 0 }) },
    { icon: 'mdi-human-greeting', href:'/author',    text: t('navigation.authors'), subtitle: t('counts.authors', { count: store.sys.authors || 0 }) },
    { icon: 'mdi-home-group',     href:'/publisher', text: t('navigation.publishers'), subtitle: t('counts.publishers', { count: store.sys.publishers || 0 }) },
    { icon: 'mdi-tag-heart',      href:'/tag',       text: t('navigation.tags'), subtitle: t('counts.tags', { count: store.sys.tags || 0 }) },
    { icon: 'mdi-file',           href:'/format',    text: t('navigation.formats'), subtitle: t('counts.formats', { count: store.sys.formats || 0 }) },
    { icon: 'mdi-history',        href:'/recent',    text: t('navigation.recent'), subtitle: '' },
    { icon: 'mdi-trending-up',    href:'/hot',       text: t('navigation.hot'), subtitle: '' },
]);

// 直接计算书籍数据 - 这是正确的做法
const get_random_books = computed(() => {
    const books = indexData.value?.random_books || [];
    return books.map(b => ({
        ...b,
        href: '/book/' + b.id
    }));
});

const get_recent_books = computed(() => {
    const books = indexData.value?.new_books || [];
    return books.map(b => ({
        ...b,
        href: '/book/' + b.id
    }));
});

const recentReviews = computed(() => {
    const items = indexData.value?.recent_reviews || [];
    return items.filter(item => item && item.book && item.book.id);
});

const starIcons = (rating) => {
    const units = Number(rating);
    const safeUnits = Number.isFinite(units) ? Math.max(0, Math.min(10, units)) / 2 : 0;
    return [0, 1, 2, 3, 4].map((index) => {
        if (safeUnits >= index + 1) return 'mdi-star';
        if (safeUnits >= index + 0.5) return 'mdi-star-half-full';
        return 'mdi-star-outline';
    });
};

// 如果你需要单独的 random_books 和 new_books 变量，可以使用计算属性
const random_books = computed(() => indexData.value?.random_books || []);
const new_books = computed(() => indexData.value?.new_books || []);
</script>

<style>
.new-legend {
    margin-top: 30px;
    margin-bottom: 20px;
}
.title {
    font-size: 1.25rem;
    font-weight: 500;
}
</style>

<style scoped>
.recommendation-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 16px;
}

@media (min-width: 600px) {
    .recommendation-grid {
        grid-template-columns: repeat(auto-fill, minmax(min(176px, 100%), 1fr));
    }
}

.recent-review-card__book {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.recent-review-card__meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    font-size: 0.82rem;
}

.recent-review-card__stars {
    display: inline-flex;
    gap: 1px;
}

.recent-review-card__score,
.recent-review-card__reader {
    color: rgba(var(--v-theme-on-surface), 0.7);
}

.recent-review-card__comment {
    display: -webkit-box;
    margin: 8px 0 0;
    overflow: hidden;
    line-clamp: 3;
    -webkit-box-orient: vertical;
    -webkit-line-clamp: 3;
    overflow-wrap: anywhere;
}</style>
