<template>
    <div>
        <v-row v-if="navs.length">
            <template
                v-for="nav in navs"
                :key="nav.legend"
            >
                <v-col cols="12">
                    <h2>{{ nav.legend }}</h2>
                    <v-btn
                        v-for="item in nav.tags"
                        :key="item.name"
                        rounded
                        size="small"
                        class="ma-1"
                        :to="'/tag/' + encodeURIComponent(item.name)"
                        variant="outlined"
                        color="primary"
                    >
                        {{ item.name }}
                        <span>&nbsp;({{ item.count }})</span>
                    </v-btn>
                </v-col>
            </template>
        </v-row>

        <v-row
            v-else-if="Number.isInteger(visibleBookCount)"
            class="empty-state"
        >
            <v-col cols="12">
                <v-card class="ma-1 pa-6 text-center">
                    <v-icon
                        size="large"
                        color="grey lighten-2"
                        aria-hidden="true"
                    >
                        mdi-book-open-variant
                    </v-icon>
                    <h2 class="text-h6 grey--text">
                        {{ t(visibleBookCount === 0 ? 'messages.noBooks' : 'library.noTags') }}
                    </h2>
                    <p
                        v-if="visibleBookCount === 0"
                        class="text-caption grey--text"
                    >
                        {{ t('messages.addBooksFirst') }}
                    </p>
                    <v-btn
                        v-else
                        class="mt-2"
                        color="primary"
                        variant="flat"
                        to="/library/local"
                    >
                        {{ t('navigation.localLibrary') }}
                    </v-btn>
                </v-card>
            </v-col>
        </v-row>
    </div>
</template>

<script setup>
import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useAsyncData, useNuxtApp } from 'nuxt/app';
import { useMainStore } from '@/stores/main';

const store = useMainStore();
const { $backend } = useNuxtApp();
const { t } = useI18n();

const { data: navData } = useAsyncData('nav', () => $backend('/book/nav'));
const navs = computed(() => (navData.value?.navs ?? []).filter(nav => nav.tags.length));
const visibleBookCount = computed(() => navData.value?.visible_books_count);

store.setNavbar(true);

useHead(() => ({
    title: t('messages.bookIndex')
}));
</script>
