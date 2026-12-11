<template>
    <v-container
        fluid
        class="studio"
    >
        <NuxtLink to="/audio-studio">
            {{ t('studio.name') }}
        </NuxtLink>
        <header>
            <h1>{{ doc?.title || title || t('studio.name') }}</h1>
            <div
                v-if="doc"
                class="actions"
            >
                <span role="status">{{ dirty ? t('studio.unsaved') : notice }}</span>
                <v-btn
                    :disabled="busy"
                    variant="outlined"
                    @click="save"
                >
                    {{ t('common.save') }}
                </v-btn>
                <v-btn
                    :disabled="busy || generating"
                    color="primary"
                    @click="generate(false)"
                >
                    {{ t('studio.generate') }}
                </v-btn>
            </div>
        </header>
        <v-alert
            v-if="error"
            type="error"
            variant="tonal"
            class="mb-3"
            closable
            @click:close="error = ''"
        >
            {{ error }} <v-btn
                size="small"
                variant="text"
                @click="reload"
            >
                {{ t('studio.reload') }}
            </v-btn>
        </v-alert>
        <nav>
            <v-btn
                v-for="v in tabs"
                :key="v"
                :variant="tab === v ? 'tonal' : 'text'"
                :aria-pressed="tab === v"
                @click="switchTab(v)"
            >
                {{ t('studio.' + v) }}
            </v-btn>
        </nav>
        <v-progress-linear
            v-if="loading"
            indeterminate
        />
        <fieldset
            v-else-if="tab === 'editor' && doc"
            :disabled="busy"
        >
            <AudiobookStudioEditor
                ref="editor"
                v-model:index="index"
                :doc="doc"
                :revision="revision"
                :save-draft="saveBeforeAudition"
                :book-id="bookId"
                :voices="voices"
                :engine="jobs[0]?.config?.engine || 'edgetts'"
                @error="error = $event"
                @editing-source="rawDirty = $event"
            />
            <v-btn
                v-if="canRegenerate"
                class="mt-3"
                :disabled="busy || generating"
                @click="generate(true)"
            >
                {{ t('studio.regenerate') }}
            </v-btn>
        </fieldset>
        <section
            v-else-if="tab === 'metadata' && doc"
            class="meta"
        >
            <v-text-field
                v-model="doc.title"
                :label="t('studio.bookTitle')"
            />
            <v-text-field
                v-model="doc.author"
                :label="t('studio.author')"
            />
            <v-textarea
                v-model="doc.description"
                :label="t('studio.description')"
            />
            <v-file-input
                :label="t('studio.cover')"
                accept="image/png,image/jpeg"
                @update:model-value="cover"
            />
            <img
                v-if="doc.cover"
                :src="doc.cover"
                :alt="doc.title"
            >
        </section>
        <section
            v-else-if="tab === 'versions'"
            class="versions"
        >
            <p v-if="!releases.length">
                {{ t('studio.noVersions') }}
            </p>
            <article
                v-for="v in releases"
                :key="v.id"
            >
                <header>
                    <h2>v{{ v.revision_number }}</h2><span>{{ t('audiobook.editionStatus_' + v.status) }}</span>
                    <v-btn
                        variant="outlined"
                        size="small"
                        @click="openVersion(v.id)"
                    >
                        {{ t('studio.listen') }}
                    </v-btn>
                    <v-btn
                        v-if="canPublish && ['historical','ready'].includes(v.status)"
                        :disabled="busy"
                        size="small"
                        color="primary"
                        @click="publish(v)"
                    >
                        {{ t('studio.publish') }}
                    </v-btn>
                </header>
                <template v-if="version?.id === v.id">
                    <a
                        :href="version.download_url"
                        download
                    >{{ t('studio.downloadBook') }}</a>
                    <p>{{ version.snapshot.title }} · {{ version.snapshot.author }}</p><p>{{ version.snapshot.description }}</p>
                    <img
                        v-if="version.snapshot.cover"
                        :src="version.snapshot.cover"
                        :alt="version.snapshot.title"
                    >
                    <v-select
                        v-model="previewChapter"
                        :items="version.chapters"
                        item-title="title"
                        item-value="number"
                        :label="t('studio.chapter')"
                    />
                    <template v-if="preview">
                        <audio
                            :key="preview.url"
                            :src="preview.url"
                            controls
                            preload="metadata"
                        />
                        <a
                            :href="preview.url"
                            :download="preview.title + '.mp3'"
                        >{{ t('studio.download') }}</a>
                        <v-btn
                            variant="text"
                            size="small"
                            @click="restoreChapter"
                        >
                            {{ t('studio.restoreChapter') }}
                        </v-btn>
                    </template>
                </template>
            </article>
        </section>
        <section v-else>
            <p v-if="!doc">
                {{ t('studio.preparing') }}
            </p>
            <article
                v-for="j in jobs"
                :key="j.id"
                class="execution"
            >
                <header>
                    <h2>v{{ j.config?.revision_number || 1 }} · {{ t('audiobook.status_' + j.status) }}</h2>
                    <span>#{{ j.id }}</span><v-btn
                        v-if="['failed','cancelled'].includes(j.status) && j.id === jobs[0]?.id"
                        variant="outlined"
                        @click="action(j,'retry')"
                    >
                        {{ t('studio.retry') }}
                    </v-btn>
                    <v-btn
                        v-if="active.includes(j.status)"
                        variant="text"
                        @click="action(j,'cancel')"
                    >
                        {{ t('common.cancel') }}
                    </v-btn>
                    <v-btn
                        v-if="j.status === 'completed'"
                        variant="text"
                        @click="switchTab('versions'); openVersion(j.edition_id)"
                    >
                        {{ t('studio.listen') }}
                    </v-btn>
                </header>
                <AudiobookGenerationProgress :job="j" />
                <p
                    v-if="j.error_message"
                    role="alert"
                >
                    {{ j.error_message }}
                </p>
                <details v-if="j.plan?.chapters?.length">
                    <summary>{{ t('audiobook.chapterProgress') }}</summary>
                    <div
                        v-for="c in j.plan.chapters"
                        :key="c.number"
                    >
                        {{ c.number }} · {{ c.title }} · {{ c.completed_segments || 0 }}/{{ c.total_segments || 0 }}
                    </div>
                </details>
            </article>
        </section>
    </v-container>
</template>
<script setup lang="ts">
import type { StudioDraft } from '@/utils/audiobook-studio';
definePageMeta({ key: (route) => route.path });
const route = useRoute();
const bookId = Number(route.params.bid);
const base = '/book/' + bookId + '/audio-studio';
const { t } = useI18n();
const { $backend } = useNuxtApp();
const tabs = ['editor', 'executions', 'versions', 'metadata'];
const tab = ref('editor');
const doc = ref<StudioDraft | null>(null);
const editor = ref<{ flush: () => boolean }>();
const index = ref(0);
const revision = ref(0);
const jobs = ref<any[]>([]);
const versions = ref<any[]>([]);
const voices = ref<any[]>([]);
const canPublish = ref(false);
const loading = ref(true);
const busy = ref(false);
const title = ref('');
const saved = ref('');
const rawDirty = ref(false);
const dirty = computed(() => !!doc.value && (rawDirty.value || JSON.stringify(doc.value) !== saved.value));
const error = ref('');
const notice = ref('');
const version = ref<any>(null);
const previewChapter = ref(1);
const preview = computed(() => version.value?.chapters.find((c: any) => c.number === previewChapter.value));
const releases = computed(() =>
    versions.value.filter((v) => ['partial', 'ready', 'published', 'historical'].includes(v.status)),
);
const active = ['queued', 'generating', 'inspecting', 'awaiting_review', 'finalizing'];
const generating = computed(
    () => active.includes(jobs.value[0]?.status) && jobs.value[0]?.status !== 'awaiting_review',
);
const canRegenerate = computed(() => ['ready', 'published', 'historical'].includes(versions.value[0]?.status));
function accept(data: any) {
    if (data.err !== 'ok') throw new Error(data.msg || t('studio.failed'));
    return data;
}
let epoch = 0;
let stopped = false;
let poll: ReturnType<typeof setTimeout> | undefined;
async function refresh(full = false) {
    const request = ++epoch;
    try {
        const data = accept(await $backend(base + (full || !doc.value ? '' : '?status=1')));
        if (stopped || request !== epoch) return;
        jobs.value = data.jobs;
        versions.value = data.versions;
        title.value = data.title;
        canPublish.value = data.can_publish;
        if (data.draft && (full || !doc.value)) {
            doc.value = data.draft;
            saved.value = JSON.stringify(data.draft);
            revision.value = data.revision;
            rawDirty.value = false;
            index.value = Math.min(index.value, data.draft.chapters.length - 1);
        }
    } catch (e) {
        if (!stopped && request === epoch) error.value = (e as Error).message;
    } finally {
        if (!stopped) loading.value = false;
    }
}
async function pollJob() {
    if (!busy.value && (generating.value || !doc.value)) await refresh();
    if (!stopped) poll = setTimeout(pollJob, 2200);
}
function guardUnload(e: BeforeUnloadEvent) {
    if (dirty.value) e.preventDefault();
}
onMounted(async () => {
    window.addEventListener('beforeunload', guardUnload);
    await refresh(true);
    if (stopped) return;
    void pollJob();
    try {
        voices.value = (await $backend('/audio-voices')).catalog?.voices || [];
    } catch {
        voices.value = [];
    }
});
onBeforeUnmount(() => {
    stopped = true;
    clearTimeout(poll);
    window.removeEventListener('beforeunload', guardUnload);
});
onBeforeRouteLeave(() => !dirty.value || window.confirm(t('studio.discard')));
function switchTab(next: string) {
    if (editor.value?.flush() !== false) {
        rawDirty.value = false;
        tab.value = next;
    }
}
async function reload() {
    if (dirty.value && !window.confirm(t('studio.discard'))) return;
    error.value = '';
    loading.value = true;
    await refresh(true);
}
async function persist() {
    if (editor.value?.flush() === false || !doc.value) return false;
    const json = JSON.stringify(doc.value);
    if (saved.value === json) return true;
    const response = accept(
        await $backend(base, {
            method: 'PATCH',
            body: JSON.stringify({ revision: revision.value, draft: JSON.parse(json) }),
        }),
    );
    saved.value = json;
    revision.value = response.revision;
    rawDirty.value = false;
    notice.value = t('studio.saved');
    return true;
}
async function run(fn: () => Promise<void>) {
    if (busy.value) return;
    busy.value = true;
    error.value = '';
    notice.value = '';
    try {
        await fn();
    } catch (e) {
        error.value = (e as Error).message;
    } finally {
        busy.value = false;
    }
}
async function saveBeforeAudition() {
    try {
        return await persist();
    } catch (e) {
        error.value = (e as Error).message;
        return false;
    }
}
function save() {
    return run(async () => {
        await persist();
    });
}
function generate(single: boolean) {
    return run(async () => {
        if (!(await persist())) return;
        const data = accept(
            await $backend(base + '/versions', {
                method: 'POST',
                body: JSON.stringify({ revision: revision.value, chapter_number: single ? index.value + 1 : null }),
            }),
        );
        revision.value = data.revision;
        tab.value = 'executions';
        await refresh();
    });
}
async function openVersion(id: number) {
    await run(async () => {
        const data = accept(await $backend('/audio/' + id + '/studio-version'));
        version.value = { ...data, id };
        previewChapter.value = data.chapters[0]?.number;
    });
}
function restoreChapter() {
    if (!doc.value || !version.value) return;
    const historical = version.value.snapshot.chapters[previewChapter.value - 1];
    const i = doc.value.chapters.findIndex((c) => c.id === historical.id);
    if (i < 0) {
        error.value = t('studio.chapterMissing');
        return;
    }
    if (!window.confirm(t('studio.restoreConfirm'))) return;
    const restored = structuredClone(toRaw(historical));
    const oldAssets = version.value.snapshot.assets;
    for (const track of restored.tracks) {
        let name = track.file;
        while (doc.value.assets[name] && doc.value.assets[name] !== oldAssets[track.file])
            name = 'v' + version.value.id + '-' + name;
        doc.value.assets[name] = oldAssets[track.file];
        track.file = name;
    }
    doc.value.chapters[i] = restored;
    index.value = i;
    tab.value = 'editor';
}
function publish(v: any) {
    return run(async () => {
        accept(
            await $backend('/audio/' + v.id, {
                method: 'PATCH',
                body: JSON.stringify({ action: v.status === 'historical' ? 'rollback' : 'publish' }),
            }),
        );
        await refresh();
        notice.value = t('studio.published');
    });
}
function action(j: any, action: string) {
    return run(async () => {
        accept(await $backend('/audio-job/' + j.id, { method: 'PATCH', body: JSON.stringify({ action }) }));
        await refresh();
    });
}
function cover(value: File | File[] | null) {
    const file = Array.isArray(value) ? value[0] : value;
    if (!file) {
        if (doc.value) doc.value.cover = '';
        return;
    }
    if (file.size > 2000000 || !['image/jpeg', 'image/png'].includes(file.type)) {
        error.value = t('studio.coverError');
        return;
    }
    const reader = new FileReader();
    reader.onload = () => {
        if (doc.value) doc.value.cover = String(reader.result);
    };
    reader.readAsDataURL(file);
}
</script>
<style scoped>
.studio { max-width:1560px; padding:28px clamp(14px,3vw,48px); } header,.actions,nav { display:flex; align-items:center; flex-wrap:wrap; gap:12px; }
header { justify-content:space-between; margin:10px 0 18px; } h1 { font:600 clamp(1.5rem,3vw,2.3rem) Georgia,serif; } h2 { font-size:1rem; }
nav { border-bottom:1px solid rgba(var(--v-border-color),.18); padding-bottom:10px; margin-bottom:16px; }
fieldset { border:0; min-width:0; } article { border-bottom:1px solid rgba(var(--v-border-color),.18); padding:12px 0; }
.meta,.versions { max-width:860px; } img { display:block; max-width:120px; max-height:180px; } audio { vertical-align:middle; max-width:100%; }
.versions a { margin:0 16px; } .actions span { font-size:.85rem; }
</style>
