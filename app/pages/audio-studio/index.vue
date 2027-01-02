<template>
    <section class="studio-shelf">
        <div class="shelf-heading">
            <h1>{{ t('studio.name') }}</h1>
            <button
                class="studio-button primary-action"
                @click="creating = true"
            >
                <v-icon
                    icon="mdi-plus"
                    size="18"
                />
                {{ t('studio.newProject') }}
            </button>
        </div>

        <div class="shelf-tools">
            <label class="studio-search">
                <v-icon
                    icon="mdi-magnify"
                    size="20"
                />
                <input
                    v-model="search"
                    type="search"
                    :placeholder="t('studio.searchProjects')"
                    :aria-label="t('studio.searchProjects')"
                >
            </label>
            <button
                v-for="view in views"
                :key="view.name"
                :aria-label="t(view.label)"
                :title="t(view.label)"
                :aria-pressed="layout === view.name"
                class="view-button"
                @click="layout = view.name"
            >
                <v-icon
                    :icon="view.icon"
                    size="19"
                />
            </button>
        </div>
        <div class="shelf-filters">
            <label>
                {{ t('studio.publication') }}
                <select
                    v-model="publication"
                    :aria-label="t('studio.publication')"
                >
                    <option value="all">{{ t('studio.anyStatus') }}</option>
                    <option value="draft">{{ t('studio.unpublished') }}</option>
                    <option value="published">{{ t('studio.published') }}</option>
                </select>
            </label>
            <span
                v-if="!pending && !error"
                aria-live="polite"
            >{{ t('studio.projectCount', { count: visible.length }) }}</span>
        </div>

        <div
            v-if="error"
            class="shelf-message"
            role="alert"
        >
            {{ error.message }}
            <button
                class="studio-button"
                @click="refresh()"
            >
                {{ t('common.retry') }}
            </button>
        </div>
        <v-progress-circular
            v-else-if="pending"
            indeterminate
            size="24"
        />
        <div
            v-else-if="!visible.length"
            class="shelf-message"
        >
            {{ projects.length ? t('studio.empty') : t('studio.noProjects') }}
        </div>
        <div
            v-else
            class="projects"
            :class="{ rows: layout === 'list' }"
        >
            <NuxtLink
                v-for="project in visible"
                :key="projectPath(project)"
                :to="projectPath(project)"
                class="project"
                @click.capture="!project.legacy && openProject($event, project)"
            >
                <span class="art">
                    <img
                        :src="cover(project)"
                        alt=""
                        loading="lazy"
                    >
                </span>
                <span class="description">
                    <strong>{{ project.title }}</strong>
                    <span class="byline">
                        <span>{{ project.author || t('audiobook.unknownAuthor') }}</span>
                        <span v-if="project.legacy">{{ t('studio.legacy') }}</span>
                        <span>{{ project.published ? t('studio.published') + ' v' + project.published_version : t('studio.unpublished') }}</span>
                        <span>{{ t('studio.versionCount', { count: project.versions }) }}</span>
                    </span>
                </span>
            </NuxtLink>
        </div>

        <StudioCreateDialog
            v-if="creating"
            @close="closeCreate"
        />
    </section>
</template>

<script setup lang="ts">
import { withBasePath } from '@/utils/base-path';
import { studioProjectPath } from '@/utils/audiobook-studio';
import { studioFontFaceCss } from '@/utils/studio-font';

definePageMeta({ middleware: 'studio-access', hideUpload: true });

interface Project {
    book_id: number;
    project_key: string | null;
    book_title: string;
    title: string;
    author: string;
    cover: string;
    saved_at: number;
    legacy?: boolean;
    published: boolean;
    published_version: number;
    versions: number;
}

const { t } = useI18n();
const { $backend } = useNuxtApp();
const route = useRoute();
const router = useRouter();
useMainStore().setNavbar(true);
useHead({
    title: () => t('studio.name'),
    style: [{ key: 'studio-inter-font', textContent: studioFontFaceCss() }],
});
const creating = ref(route.query.create === '1');
watch(() => route.query.create, value => { creating.value = value === '1'; });
function closeCreate() {
    creating.value = false;
    if (route.query.create === '1') void router.replace({ query: { ...route.query, create: undefined } });
}

const views = [
    { name: 'grid', label: 'studio.gridView', icon: 'mdi-view-grid-outline' },
    { name: 'list', label: 'studio.listView', icon: 'mdi-format-list-bulleted' },
];
const search = ref('');
const publication = ref('all');
const layout = ref('grid');
const { data: projects, error, pending, refresh } = await useAsyncData<Project[]>('studio-projects', async () => {
    const response = await $backend('/audio-studios?include_legacy=1');
    if (response.err !== 'ok') throw new Error(response.msg || t('audiobook.loadFailed'));
    return response.projects;
}, { default: () => [] });

const visible = computed(() => {
    const term = search.value.trim().toLocaleLowerCase();
    return projects.value.filter(project => {
        if (publication.value !== 'all' && project.published !== (publication.value === 'published')) return false;
        return [project.title, project.author, project.book_title].some(value => value?.toLocaleLowerCase().includes(term));
    }).sort((a, b) => b.saved_at - a.saved_at);
});

function projectPath(project: Project) {
    if (project.legacy) return '/audio-studio/legacy/' + project.book_id;
    const path = studioProjectPath(project.book_id, project.project_key);
    return project.project_key ? path : path + '?from=studio';
}
function openProject(event: MouseEvent, project: Project) {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (!document.startViewTransition || matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    const art = (event.currentTarget as HTMLElement).querySelector('.art')!;
    const { top, right, bottom, left } = art.getBoundingClientRect();
    const radius = getComputedStyle(art).borderRadius;
    const origin = `inset(${top}px ${innerWidth - right}px ${innerHeight - bottom}px ${left}px round ${radius})`;

    event.preventDefault();
    const transition = document.startViewTransition(async () => {
        await router.push(projectPath(project));
    });
    // A resize or another navigation can skip the transition while routing continues.
    transition.ready.then(() => {
        const root = document.documentElement;
        const duration = 400;
        root.animate({ opacity: [1, 1] }, { duration, pseudoElement: '::view-transition-old(root)' });
        root.animate({
            clipPath: [origin, 'inset(0 round 0px)'],
            opacity: [0.3, 1, 1, 1],
            mixBlendMode: ['normal', 'normal'],
        }, {
            duration,
            easing: 'cubic-bezier(.2,.86,.32,1.06)',
            pseudoElement: '::view-transition-new(root)',
        });
    }, () => {});
}
function cover(project: Project) {
    return withBasePath(project.cover || '/get/cover/' + project.book_id + '.jpg');
}
</script>

<style scoped>
.studio-shelf {
    max-width: 1528px;
    min-height: calc(100vh - 240px);
    margin: 0 auto;
    padding: 19px 28px 60px;
    font: 14px/1.5 StudioInter, system-ui, sans-serif;
}
.shelf-heading, .shelf-tools, .shelf-filters, .shelf-filters label, .shelf-message {
    display: flex;
    align-items: center;
    gap: 10px;
}
.shelf-heading { justify-content: space-between; margin-bottom: 42px; }
h1 { font: 500 27px/1.4 StudioInter, system-ui, sans-serif; letter-spacing: -.035em; }
.view-button {
    width: 41px;
    height: 41px;
    border: 1px solid var(--studio-line);
    border-radius: 9px;
}
.view-button:hover, .view-button[aria-pressed=true], .shelf-filters label:hover { background: var(--studio-soft); }
.shelf-filters { margin: 10px 0 24px; font-size: 12px; color: var(--studio-muted); }
.shelf-filters label { border: 1px solid var(--studio-line); border-radius: 7px; padding: 0 7px; gap: 5px; }
.shelf-filters select {
    appearance: auto;
    min-height: 26px;
    cursor: pointer;
    color: rgb(var(--v-theme-on-background));
}
.shelf-filters option { background: rgb(var(--v-theme-surface)); }
.shelf-message { padding: 30px 0; color: var(--studio-muted); }
.projects { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 26px 19px; }
.project { color: inherit; text-decoration: none; min-width: 0; border-radius: 12px; }
.art {
    display: flex;
    justify-content: center;
    aspect-ratio: 16 / 9;
    overflow: hidden;
    border-radius: 14px;
    background: linear-gradient(120deg,#e8e6df,#f6f3ed 55%,#e0e5e2);
    box-shadow: inset 0 0 0 1px #00000008;
}
.v-theme--dark .art { background: linear-gradient(120deg,#302f2c,#423f3b 55%,#2a3130); }
.art img { height: 100%; width: auto; max-width: 100%; object-fit: contain; box-shadow: 0 3px 12px #19313e20; }
.description { display: grid; gap: 4px; padding: 11px 6px; min-width: 0; }
.description strong { font-size: 15px; font-weight: 550; overflow-wrap: anywhere; }
.project:hover strong { text-decoration: underline; text-underline-offset: 3px; }
.byline { display: flex; flex-wrap: wrap; color: var(--studio-muted); font-size: 12px; overflow-wrap: anywhere; }
.byline span + span::before { content: '·'; margin: 0 6px; }
.projects.rows { display: block; }
.rows .project { display: flex; align-items: center; gap: 14px; padding: 9px 0; border-bottom: 1px solid var(--studio-line); border-radius: 0; }
.rows .art { width: 66px; height: 72px; flex-shrink: 0; border-radius: 7px; }
@media (max-width: 960px) {
    .projects { grid-template-columns: repeat(2,minmax(0,1fr)); }
    .studio-shelf { padding-inline: 4px; }
}
</style>
<style>
.studio-shelf, .studio-create {
    --studio-line: rgba(var(--v-theme-on-background), .14);
    --studio-soft: rgba(var(--v-theme-on-background), .055);
    --studio-muted: rgba(var(--v-theme-on-background), .65);
}
:is(.studio-shelf, .studio-create) :is(a, button, select):focus-visible {
    outline: 2px solid currentColor;
    outline-offset: 3px;
}
:is(.studio-shelf, .studio-create) .studio-search {
    display: flex;
    align-items: center;
    gap: 8px;
    height: 42px;
    flex: 1;
    min-width: 0;
    border: 1px solid var(--studio-line);
    border-radius: 9px;
    padding: 0 12px;
}
:is(.studio-shelf, .studio-create) .studio-search:focus-within { border-color: currentColor; }
:is(.studio-shelf, .studio-create) .studio-search input { width: 100%; min-width: 0; outline: none; color: inherit; }
:is(.studio-shelf, .studio-create) .studio-search .v-icon { color: var(--studio-muted); }
:is(.studio-shelf, .studio-create) .studio-button {
    display: inline-flex;
    justify-content: center;
    align-items: center;
    gap: 6px;
    border: 1px solid var(--studio-line);
    border-radius: 8px;
    min-height: 32px;
    font: 500 13px/20px StudioInter, system-ui, sans-serif;
    padding: 5px 10px;
}
:is(.studio-shelf, .studio-create) .primary-action {
    color: rgb(var(--v-theme-background));
    background: rgb(var(--v-theme-on-background));
}
:is(.studio-shelf, .studio-create) .studio-button:hover { opacity: .82; }
:is(.studio-shelf, .studio-create) .studio-button:disabled { opacity: .4; cursor: default; }
</style>
