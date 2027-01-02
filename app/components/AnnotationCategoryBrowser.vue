<template>
    <section class="annotation-categories" :aria-labelledby="headingId">
        <header class="annotation-categories__header">
            <div>
                <p class="annotation-categories__eyebrow">{{ t('annotations.title') }}</p>
                <h1 :id="headingId" class="annotation-categories__title">{{ t('annotations.categoryBrowse.title') }}</h1>
                <p class="annotation-categories__description">{{ t('annotations.categoryBrowse.description') }}</p>
            </div>
            <v-btn
                icon="mdi-refresh"
                size="small"
                variant="text"
                :loading="loadingCategories"
                :aria-label="t('annotations.categoryBrowse.refresh')"
                @click="loadCategories"
            />
        </header>

        <div v-if="loadingCategories" class="annotation-categories__state" role="status" aria-live="polite">
            <v-progress-circular indeterminate color="primary" size="28" />
            <span>{{ t('annotations.categoryBrowse.loadingCategories') }}</span>
        </div>

        <v-alert v-else-if="categoriesError" type="error" variant="tonal" role="alert">
            <div class="d-flex flex-wrap align-center ga-2">
                <span>{{ categoriesError }}</span>
                <v-btn size="small" variant="text" @click="loadCategories">
                    {{ t('common.retry') }}
                </v-btn>
            </div>
        </v-alert>

        <div
            v-else-if="!categories.length"
            class="annotation-categories__state annotation-categories__state--empty"
        >
            <v-icon size="38" color="medium-emphasis">mdi-tag-outline</v-icon>
            <strong>{{ t('annotations.categoryBrowse.categoriesEmptyTitle') }}</strong>
            <span>{{ t('annotations.categoryBrowse.categoriesEmptyBody') }}</span>
        </div>

        <template v-else>
            <div class="annotation-categories__controls">
                <v-select
                    v-model="selectedCategory"
                    :items="categoryOptions"
                    item-title="title"
                    item-value="name"
                    :label="t('annotations.categoryBrowse.categoryLabel')"
                    density="compact"
                    variant="outlined"
                    hide-details
                    class="annotation-categories__select"
                />
            </div>

            <div
                v-if="loadingAnnotations"
                class="annotation-categories__state"
                role="status"
                aria-live="polite"
            >
                <v-progress-circular indeterminate color="primary" size="28" />
                <span>{{ t('annotations.categoryBrowse.loadingAnnotations') }}</span>
            </div>

            <v-alert v-else-if="annotationsError" type="error" variant="tonal" role="alert">
                <div class="d-flex flex-wrap align-center ga-2">
                    <span>{{ annotationsError }}</span>
                    <v-btn size="small" variant="text" @click="reloadCategory">
                        {{ t('common.retry') }}
                    </v-btn>
                </div>
            </v-alert>

            <div
                v-else-if="selectedCategory && !groups.length"
                class="annotation-categories__state annotation-categories__state--empty"
            >
                <v-icon size="38" color="medium-emphasis">mdi-bookmark-outline</v-icon>
                <strong>{{ t('annotations.categoryBrowse.annotationsEmptyTitle') }}</strong>
                <span>{{ t('annotations.categoryBrowse.annotationsEmptyBody') }}</span>
            </div>

            <div v-else-if="groups.length" class="annotation-categories__groups">
                <section
                    v-for="group in groups"
                    :key="group.book.id"
                    class="annotation-category-group"
                    :aria-label="t('annotations.categoryBrowse.groupLabel', { title: group.book.title })"
                >
                    <header class="annotation-category-group__header">
                        <div class="annotation-category-group__book">
                            <h2 class="annotation-category-group__title">{{ group.book.title }}</h2>
                            <p v-if="group.book.author" class="annotation-category-group__author">
                                {{ group.book.author }}
                            </p>
                        </div>
                        <v-chip size="small" variant="tonal" color="primary">{{ selectedCategory }}</v-chip>
                    </header>

                    <ol class="annotation-category-group__list">
                        <li v-for="annotation in group.annotations" :key="annotation.id">
                            <a
                                class="annotation-category-card"
                                :href="readerHref(annotation)"
                                :aria-label="t('annotations.categoryBrowse.openAnnotation', {
                                    title: group.book.title,
                                    chapter: annotation.chapter || t('annotations.unknownChapter'),
                                })"
                            >
                                <div class="annotation-category-card__topline">
                                    <div class="annotation-category-card__meta">
                                        <v-chip
                                            size="small"
                                            variant="tonal"
                                            :prepend-icon="typeIcon(annotation.annotation_type)"
                                        >
                                            {{ typeLabel(annotation.annotation_type) }}
                                        </v-chip>
                                        <span class="annotation-category-card__chapter">
                                            <v-icon size="14">mdi-book-open-variant</v-icon>
                                            <span>{{ annotation.chapter || t('annotations.unknownChapter') }}</span>
                                        </span>
                                        <span v-if="!annotation.cfi" class="annotation-category-card__fallback">
                                            {{ t('annotations.chapterOnly') }}
                                        </span>
                                    </div>
                                </div>

                                <blockquote v-if="annotation.quote_text" class="annotation-category-card__quote">
                                    {{ annotation.quote_text }}
                                </blockquote>
                                <p v-if="annotation.content" class="annotation-category-card__content">
                                    {{ annotation.content }}
                                </p>

                                <footer class="annotation-category-card__footer">
                                    <span v-if="annotation.author_name" class="annotation-category-card__author">
                                        <v-icon size="14">mdi-account-circle-outline</v-icon>
                                        {{ annotation.author_name }}
                                    </span>
                                    <span>{{ timestampLabel(annotation) }}</span>
                                    <span class="annotation-category-card__action">
                                        <v-icon size="16">
                                            {{ annotation.cfi ? 'mdi-crosshairs-gps' : 'mdi-book-open-page-variant-outline' }}
                                        </v-icon>
                                        {{
                                            annotation.cfi
                                                ? t('annotations.categoryBrowse.locate')
                                                : t('annotations.categoryBrowse.openChapter')
                                        }}
                                    </span>
                                </footer>
                            </a>
                        </li>
                    </ol>
                </section>

                <div v-if="hasMore" class="annotation-categories__more">
                    <v-btn
                        variant="tonal"
                        color="primary"
                        :loading="loadingMore"
                        :disabled="loadingMore"
                        @click="loadMore"
                    >
                        {{ t('annotations.categoryBrowse.loadMore') }}
                    </v-btn>
                </div>
            </div>
        </template>
    </section>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue';
import { useI18n } from 'vue-i18n';
import { withBasePath } from '@/utils/base-path';

const props = defineProps({
    backend: { type: Function, default: null },
});

const { t, locale } = useI18n();
const backend = props.backend || useNuxtApp().$backend;
const headingId = `annotation-categories-heading-${Math.random().toString(36).slice(2)}`;

const categories = ref([]);
const selectedCategory = ref(null);
const annotations = ref([]);
const loadingCategories = ref(true);
const loadingAnnotations = ref(false);
const loadingMore = ref(false);
const categoriesError = ref('');
const annotationsError = ref('');
const nextCursor = ref(null);
const hasMore = ref(false);
let annotationRequest = 0;

const categoryOptions = computed(() => categories.value.map(category => ({
    name: category.name,
    title: t('annotations.categoryBrowse.categoryOption', {
        name: category.name,
        count: category.annotation_count,
    }),
})));

const groups = computed(() => {
    const map = new Map();
    const result = [];
    for (const annotation of annotations.value) {
        const book = annotation.book || { id: annotation.book_id, title: '', author: '' };
        const key = book.id;
        if (!map.has(key)) {
            const group = { book, annotations: [] };
            map.set(key, group);
            result.push(group);
        }
        map.get(key).annotations.push(annotation);
    }
    return result;
});

const typeIcon = (type) => ({
    highlight: 'mdi-marker',
    note: 'mdi-note-text-outline',
    bookmark: 'mdi-bookmark-outline',
    chapter_comment: 'mdi-comment-text-outline',
    book_comment: 'mdi-comment-outline',
}[type] || 'mdi-note-outline');

const typeLabel = (type) => {
    const key = `annotations.types.${type}`;
    const translated = t(key);
    return translated === key ? type : translated;
};

const formatTime = (value) => {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return new Intl.DateTimeFormat(locale.value, { dateStyle: 'medium', timeStyle: 'short' }).format(date);
};

const timestampLabel = (annotation) => {
    const updated = formatTime(annotation.updated_at);
    const created = formatTime(annotation.created_at);
    if (updated && annotation.updated_at !== annotation.created_at) {
        return t('annotations.updatedAt', { time: updated });
    }
    return t('annotations.createdAt', { time: created });
};

const readerHref = (annotation) => {
    const query = new URLSearchParams();
    if (annotation.cfi) query.set('cfi', annotation.cfi);
    if (annotation.chapter) query.set('chapter', annotation.chapter);
    const suffix = query.toString();
    return withBasePath(`/read/${annotation.book_id}${suffix ? `?${suffix}` : ''}`);
};

const categoryUrl = (category, cursor = null, limit = 20) => {
    const query = new URLSearchParams({ group_by: 'list', limit: String(limit) });
    if (cursor) query.set('cursor', String(cursor));
    return `/annotations/categories/${encodeURIComponent(category)}?${query.toString()}`;
};

const loadCategories = async () => {
    loadingCategories.value = true;
    categoriesError.value = '';
    try {
        const response = await backend('/annotations/categories');
        if (response.err === 'ok') {
            categories.value = Array.isArray(response.categories) ? response.categories : [];
            const previousCategory = selectedCategory.value;
            const available = categories.value.some(category => category.name === previousCategory);
            if (!available) {
                selectedCategory.value = categories.value[0]?.name || null;
            }
            if (selectedCategory.value && selectedCategory.value === previousCategory) {
                await loadCategory(selectedCategory.value);
            }
        } else if (response.err === 'user.need_login') {
            categoriesError.value = t('annotations.permissionDenied');
        } else {
            categoriesError.value = response.msg || t('annotations.categoryBrowse.categoriesLoadFailed');
        }
    } catch {
        categoriesError.value = t('annotations.categoryBrowse.categoriesLoadFailed');
    } finally {
        loadingCategories.value = false;
    }
};

const loadCategory = async (category, cursor = null) => {
    if (!category) return;
    const requestId = ++annotationRequest;
    const isMore = Boolean(cursor);
    if (isMore) loadingMore.value = true;
    else loadingAnnotations.value = true;
    annotationsError.value = '';
    try {
        const response = await backend(categoryUrl(category, cursor));
        if (requestId !== annotationRequest) return;
        if (response.err === 'ok') {
            const items = Array.isArray(response.items) ? response.items : [];
            annotations.value = isMore ? [...annotations.value, ...items] : items;
            nextCursor.value = response.next_cursor || null;
            hasMore.value = Boolean(response.has_more);
        } else if (response.err === 'user.need_login') {
            annotationsError.value = t('annotations.permissionDenied');
        } else {
            annotationsError.value = response.msg || t('annotations.categoryBrowse.annotationsLoadFailed');
        }
    } catch {
        if (requestId !== annotationRequest) return;
        annotationsError.value = t('annotations.categoryBrowse.annotationsLoadFailed');
    } finally {
        if (requestId === annotationRequest) {
            loadingAnnotations.value = false;
            loadingMore.value = false;
        }
    }
};

const reloadCategory = () => loadCategory(selectedCategory.value);
const loadMore = () => loadCategory(selectedCategory.value, nextCursor.value);

watch(selectedCategory, (category, previous) => {
    if (category === previous) return;
    annotations.value = [];
    nextCursor.value = null;
    hasMore.value = false;
    annotationsError.value = '';
    if (category) loadCategory(category);
});

onMounted(loadCategories);
</script>

<style scoped>
.annotation-categories {
    --annotation-line: #315f7d;
    width: min(100%, 980px);
    margin: 0 auto;
    padding: clamp(12px, 2vw, 20px);
    border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
    border-radius: 14px;
    background: rgb(var(--v-theme-surface));
}
.annotation-categories__header { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.annotation-categories__eyebrow { margin: 0 0 4px; color: rgba(var(--v-theme-on-surface), .6); font-size: .75rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; }
.annotation-categories__title { margin: 0; font-size: clamp(1.35rem, 2.4vw, 1.75rem); line-height: 1.2; }
.annotation-categories__description { margin: 6px 0 0; color: rgba(var(--v-theme-on-surface), .7); font-size: .88rem; }
.annotation-categories__controls { margin-bottom: 12px; }
.annotation-categories__select { max-width: 420px; }
.annotation-categories__state { display: flex; min-height: 140px; align-items: center; justify-content: center; gap: 10px; color: rgba(var(--v-theme-on-surface), .72); }
.annotation-categories__state--empty { flex-direction: column; text-align: center; }
.annotation-categories__state--empty strong { color: rgb(var(--v-theme-on-surface)); }
.annotation-categories__groups { display: grid; gap: 14px; }
.annotation-category-group { padding: 12px; border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); border-radius: 12px; background: rgba(var(--v-theme-on-surface), .02); }
.annotation-category-group__header { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 10px; margin-bottom: 8px; }
.annotation-category-group__book { min-width: 0; }
.annotation-category-group__title { margin: 0; font-size: 1rem; line-height: 1.35; overflow-wrap: anywhere; }
.annotation-category-group__author { margin: 2px 0 0; color: rgba(var(--v-theme-on-surface), .68); font-size: .8rem; overflow-wrap: anywhere; }
.annotation-category-group__list { display: grid; gap: 8px; margin: 0; padding: 0; list-style: none; }
.annotation-category-card { position: relative; display: block; padding: 10px 12px 9px 15px; overflow: hidden; color: inherit; text-decoration: none; border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); border-radius: 9px; background: rgb(var(--v-theme-surface)); transition: border-color .15s ease, background-color .15s ease; }
.annotation-category-card::before { position: absolute; inset: 0 auto 0 0; width: 3px; background: var(--annotation-line); content: ""; }
.annotation-category-card:hover { border-color: rgb(var(--v-theme-primary)); background: rgba(var(--v-theme-primary), .04); }
.annotation-category-card:focus-visible { outline: 3px solid rgb(var(--v-theme-primary)); outline-offset: 2px; }
.annotation-category-card__topline { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
.annotation-category-card__meta { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 6px; min-width: 0; }
.annotation-category-card__chapter { display: inline-flex; align-items: center; gap: 4px; font-size: .78rem; font-weight: 700; }
.annotation-category-card__fallback { padding: 1px 5px; color: #8a5a00; background: #fff2ce; border-radius: 999px; font-size: .75rem; font-weight: 700; }
.annotation-category-card__quote { margin: 6px 0 3px; padding-inline-start: 10px; color: rgba(var(--v-theme-on-surface), .76); border-inline-start: 2px solid rgba(var(--v-theme-primary), .4); font-family: "Noto Serif SC", "Songti SC", serif; line-height: 1.5; }
.annotation-category-card__content { margin: 3px 0; white-space: pre-wrap; overflow-wrap: anywhere; line-height: 1.45; }
.annotation-category-card__footer { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-height: 28px; margin-top: 4px; color: rgba(var(--v-theme-on-surface), .68); font-size: .75rem; }
.annotation-category-card__author { display: inline-flex; align-items: center; gap: 4px; color: rgba(var(--v-theme-on-surface), .78); font-weight: 600; }
.annotation-category-card__action { display: inline-flex; align-items: center; gap: 4px; margin-inline-start: auto; color: rgb(var(--v-theme-primary)); font-weight: 600; }
.annotation-categories__more { display: flex; justify-content: center; padding-top: 4px; }
@media (max-width: 700px) {
    .annotation-categories { padding: 10px; border-radius: 10px; }
    .annotation-categories__select { max-width: none; }
    .annotation-category-card { padding-inline: 12px 9px; }
}
@media (prefers-reduced-motion: reduce) {
    * { scroll-behavior: auto !important; transition-duration: .01ms !important; }
}
</style>
