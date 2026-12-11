<template>
    <v-container class="studio-home">
        <header>
            <h1>{{ t('studio.name') }}</h1><v-btn
                to="/audios/create?studio=1"
                color="primary"
                prepend-icon="mdi-plus"
            >
                {{ t('audiobook.createAudiobook') }}
            </v-btn>
        </header>
        <div class="filters">
            <v-text-field
                v-model="query"
                :label="t('common.search')"
                prepend-inner-icon="mdi-magnify"
                hide-details
                clearable
            />
            <v-select
                v-model="filter"
                :label="t('studio.publication')"
                :items="filters"
                hide-details
            />
        </div>
        <v-progress-linear
            v-if="pending"
            indeterminate
        />
        <v-alert
            v-else-if="error"
            type="error"
        >
            {{ error.message }} <v-btn
                variant="text"
                @click="refresh()"
            >
                {{ t('studio.retry') }}
            </v-btn>
        </v-alert>
        <v-list
            v-else-if="projects.length"
            lines="two"
        >
            <v-list-item
                v-for="project in projects"
                :key="project.book_id"
                :to="'/audio-studio/' + project.book_id"
                prepend-icon="mdi-book-music-outline"
                append-icon="mdi-chevron-right"
                :title="project.title"
                :subtitle="t(project.published ? 'studio.published' : 'studio.unpublished')"
            />
        </v-list>
        <p
            v-else
            role="status"
        >
            {{ t('studio.empty') }}
        </p>
    </v-container>
</template>
<script setup lang="ts">
const { t } = useI18n();
const { $backend } = useNuxtApp();
const query = ref('');
const filter = ref('all');
const filters = computed(() =>
    ['all', 'published', 'unpublished'].map((value) => ({ title: t('studio.' + value), value })),
);
const { data, pending, error, refresh } = await useAsyncData('audio-studio-projects', async () => {
    const result = await $backend('/audio-studios');
    if (result.err !== 'ok') throw new Error(result.msg);
    return result.projects;
});
const projects = computed(() =>
    (data.value || []).filter(
        (p: any) =>
            p.title.toLocaleLowerCase().includes((query.value || '').trim().toLocaleLowerCase()) &&
            (filter.value === 'all' || p.published === (filter.value === 'published')),
    ),
);
</script>
<style scoped>
.studio-home { max-width: 1040px; padding-block: 48px; }
header,.filters { display:flex; align-items:center; flex-wrap:wrap; gap:16px; margin-bottom:24px; }
header { justify-content:space-between; } h1 { font: 600 clamp(1.6rem,4vw,2.5rem) Georgia,serif; }
.filters > :first-child { flex: 3 1 240px; } .filters > :last-child { flex:1 1 160px; }
</style>
