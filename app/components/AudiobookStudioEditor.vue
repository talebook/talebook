<template>
    <div
        class="editor"
        :class="{ folded: !rail }"
    >
        <aside class="roles">
            <h2>{{ t('studio.cast') }}</h2>
            <v-select
                v-model="scope"
                :items="scopeItems"
                :label="t('studio.roleScope')"
                density="compact"
                hide-details
            />
            <div
                v-for="role in visibleRoles"
                :key="role.name"
                class="role"
            >
                <button
                    type="button"
                    :aria-pressed="selected?.tag.split('@')[0] === role.name"
                    :disabled="selected?.locked"
                    @click="assign(role.name)"
                >
                    <span class="avatar">{{ role.name.slice(0, 2) }}</span>
                    <span>{{ role.name }}<small>{{ counts[role.name] || 0 }}%</small></span>
                </button>
                <v-btn
                    size="small"
                    variant="text"
                    icon="mdi-cog-outline"
                    :aria-label="t('studio.roleSettings') + ' · ' + role.name"
                    @click="openRole(role.name)"
                />
            </div>
            <v-btn
                size="small"
                variant="text"
                prepend-icon="mdi-plus"
                @click="addRole"
            >
                {{ t('studio.addRole') }}
            </v-btn>
        </aside>
        <section class="paper">
            <div class="paper-head">
                <h2>{{ chapter.title }}</h2>
                <v-btn
                    v-if="!raw && selected"
                    icon="mdi-lock-outline"
                    variant="text"
                    size="small"
                    :aria-pressed="!!selected.locked"
                    :aria-label="t(selected.locked ? 'studio.unlock' : 'studio.lock')"
                    :title="t(selected.locked ? 'studio.unlock' : 'studio.lock')"
                    @click="selected.locked = !selected.locked"
                />
                <v-btn
                    v-if="!raw && selected"
                    variant="text"
                    size="small"
                    @click="openTakes"
                >
                    {{ t('studio.lineHistory') }}
                </v-btn>
                <v-btn
                    size="small"
                    variant="tonal"
                    @click="toggleSource"
                >
                    {{ raw ? t('studio.visual') : 'Markdown' }}
                </v-btn>
                <v-btn
                    v-if="!rail"
                    size="small"
                    icon="mdi-format-list-numbered"
                    :aria-label="t('studio.chapters')"
                    @click="rail = true"
                />
            </div>
            <template v-if="raw">
                <v-textarea
                    v-model="source"
                    label="Markdown"
                    rows="14"
                    auto-grow
                    @click="setCaret"
                    @keyup="setCaret"
                />
                <small>{{ t('studio.syntax') }}</small>
            </template>
            <template v-else>
                <div
                    v-for="(row, i) in rows"
                    :key="i"
                    :class="['row', { selected: current === i }]"
                >
                    <button
                        class="gap"
                        type="button"
                        :aria-label="`${t('studio.gap')} · ${i + 1} · ${row.gap} s`"
                        :style="{height: (16 + row.gap * 8) + 'px'}"
                        @pointerdown="startGap($event, row)"
                        @keydown.up.prevent="adjustGap(row, -0.1)"
                        @keydown.down.prevent="adjustGap(row, 0.1)"
                    >
                        {{ row.gap ? row.gap + ' s' : '·' }}
                    </button>
                    <div class="utterance">
                        <button
                            class="speaker"
                            type="button"
                            @click="current = i"
                        >
                            {{ row.tag }}
                        </button>
                        <label><small v-if="row === doc.opening || row === chapter.heading">{{ t(row === doc.opening ? 'studio.bookTitle' : 'studio.chapterTitle') }}</small>
                            <textarea
                                :id="'studio-line-' + row.id"
                                v-model="row.text"
                                :readonly="row.locked"
                                rows="2"
                                :aria-label="t('studio.line') + ' ' + (i + 1)"
                                @select="selectRange($event, i)"
                                @focus="current = i"
                            />
                        </label>
                        <v-btn
                            v-if="row !== doc.opening && row !== chapter.heading"
                            icon="mdi-close"
                            size="x-small"
                            variant="text"
                            :aria-label="t('studio.remove')"
                            :disabled="row.locked"
                            @click="removeLine(row)"
                        />
                    </div>
                </div>
                <v-btn
                    variant="text"
                    prepend-icon="mdi-plus"
                    @click="chapter.lines.push(newLine('', doc.default_role)); current = rows.length - 1"
                >
                    {{ t('studio.addLine') }}
                </v-btn>
            </template>
        </section>
        <aside
            v-if="rail"
            class="chapters"
        >
            <div class="paper-head">
                <h2>{{ t('studio.chapters') }}</h2>
                <v-btn
                    icon="mdi-chevron-right"
                    variant="text"
                    size="small"
                    :aria-label="t('studio.fold')"
                    @click="rail = false"
                />
            </div>
            <button
                v-for="(c, i) in doc.chapters"
                :key="c.id"
                type="button"
                :aria-current="index === i ? 'page' : undefined"
                @click="choose(i)"
            >
                <span>{{ i + 1 }}</span>{{ c.title }}
            </button>
            <div class="chapter-tools">
                <v-btn
                    size="small"
                    icon="mdi-plus"
                    variant="text"
                    :aria-label="t('studio.addChapter')"
                    @click="addChapter"
                />
                <v-btn
                    size="small"
                    icon="mdi-pencil"
                    variant="text"
                    :aria-label="t('studio.renameChapter')"
                    @click="renameChapter"
                />
                <v-btn
                    size="small"
                    icon="mdi-delete-outline"
                    variant="text"
                    :disabled="doc.chapters.length === 1"
                    :aria-label="t('studio.removeChapter')"
                    @click="removeChapter"
                />
                <v-btn
                    v-for="dir in [-1, 1]"
                    :key="dir"
                    size="small"
                    :icon="dir < 0 ? 'mdi-chevron-up' : 'mdi-chevron-down'"
                    variant="text"
                    :aria-label="t(dir < 0 ? 'studio.up' : 'studio.down')"
                    :disabled="index + dir < 0 || index + dir >= doc.chapters.length"
                    @click="move(dir)"
                />
            </div>
        </aside>
        <section class="timeline">
            <div class="paper-head">
                <h2>{{ t('studio.timeline') }}</h2>
                <v-btn
                    size="small"
                    variant="text"
                    disabled
                >
                    {{ t('studio.fxLibrary') }}
                </v-btn>
                <v-btn
                    size="small"
                    variant="text"
                    disabled
                >
                    {{ t('studio.musicLibrary') }}
                </v-btn>
                <v-select
                    v-model="trackKind"
                    :items="trackKinds"
                    density="compact"
                    :label="t('studio.trackType')"
                    hide-details
                />
                <v-btn
                    size="small"
                    variant="tonal"
                    :loading="uploading"
                    @click="fileInput?.click()"
                >
                    {{ t('studio.import') }}
                </v-btn>
                <input
                    ref="fileInput"
                    type="file"
                    accept="audio/*"
                    hidden
                    @change="upload"
                >
            </div>
            <div class="time-grid">
                <small>{{ t('studio.estimated') }}</small>
                <div class="ruler">
                    <span>0 s</span><span>{{ (length / 2).toFixed(1) }} s</span><span>{{ length.toFixed(1) }} s</span>
                </div>
                <strong>{{ t('studio.mainTrack') }}</strong>
                <div class="lane">
                    <button
                        v-for="(entry, i) in speech"
                        :key="entry.row.id"
                        type="button"
                        :style="region(entry.start, entry.duration)"
                        :aria-pressed="current === i"
                        :title="entry.row.tag + ' · ' + entry.row.text"
                        @click="locateRow(i)"
                    >
                        {{ i + 1 }} · {{ entry.row.tag }}
                    </button>
                </div>
                <template
                    v-for="kind in trackKinds"
                    :key="kind.value"
                >
                    <strong>{{ kind.title }}</strong>
                    <div
                        class="lane aux"
                        :class="{ music: kind.value === '音乐' }"
                    >
                        <button
                            v-for="entry in trackPositions.filter(v => v.track.kind === kind.value)"
                            :key="entry.index"
                            type="button"
                            :style="region(entry.track.start, entry.track.duration || 1)"
                            :title="entry.track.label"
                            :aria-label="kind.title + ' · ' + entry.track.label"
                            @click="focusClip(entry.index)"
                        >
                            {{ entry.track.label }}
                        </button>
                    </div>
                </template>
            </div>
            <div
                v-for="(track, i) in chapter.tracks"
                :key="i"
                class="clip"
            >
                <span>{{ t(track.kind === '音乐' ? 'studio.music' : 'studio.sfx') }} · {{ track.label }}</span>
                <label>{{ t('studio.start') }} <input
                    :id="'studio-track-' + i"
                    v-model.number="track.start"
                    :disabled="raw"
                    type="number"
                    min="0"
                    max="14400"
                    step=".1"
                ></label>
                <label>{{ t('studio.volume') }} <input
                    v-model.number="track.gain"
                    :disabled="raw"
                    type="range"
                    min="0"
                    max="1"
                    step=".01"
                ></label>
                <v-btn
                    variant="text"
                    icon="mdi-close"
                    size="small"
                    :aria-label="t('studio.remove')"
                    :disabled="raw"
                    @click="chapter.tracks.splice(i, 1)"
                />
            </div>
        </section>
        <v-dialog
            v-model="takeDialog"
            max-width="600"
        >
            <v-card :title="t('studio.lineHistory')">
                <v-card-text>
                    <p>{{ selection || selected?.text }}</p>
                    <v-alert
                        v-if="takeError"
                        type="error"
                        variant="tonal"
                    >
                        {{ takeError }}
                    </v-alert>
                    <v-btn
                        class="my-3"
                        :loading="taking"
                        :disabled="taking"
                        @click="generateTake"
                    >
                        {{ t(selection ? 'studio.generateSelection' : 'studio.generateLine') }}
                    </v-btn>
                    <p v-if="!history.length">
                        {{ t('studio.noTakes') }}
                    </p>
                    <div
                        v-for="take in history"
                        :key="take.created_at"
                        class="take"
                    >
                        <p>{{ take.tag }} · {{ take.selection || take.text }}</p>
                        <time>{{ new Date(take.created_at).toLocaleString() }}</time>
                        <audio
                            controls
                            preload="none"
                            :src="take.url"
                        />
                        <v-btn
                            variant="text"
                            size="small"
                            :disabled="selected?.locked"
                            @click="restoreTake(take)"
                        >
                            {{ t('studio.restoreTake') }}
                        </v-btn>
                    </div>
                </v-card-text><v-card-actions>
                    <v-btn @click="takeDialog = false">
                        {{ t('common.close') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
        <v-dialog
            :model-value="!!roleSettings"
            max-width="520"
            @update:model-value="closeRole"
        >
            <v-card
                v-if="roleSettings"
                :title="roleSettings.name"
            >
                <v-card-text>
                    <v-checkbox
                        :model-value="(doc.default_role || '旁白') === roleSettings.name"
                        :label="t('studio.defaultRole')"
                        hide-details
                        @update:model-value="setDefaultRole"
                    />
                    <v-text-field
                        v-model="roleSettings.voice_description"
                        :label="t('studio.description')"
                    />
                    <v-select
                        :model-value="roleSettings.voice_overrides[engine]"
                        :items="voiceItems"
                        item-title="name"
                        item-value="id"
                        :label="t('studio.voice')"
                        clearable
                        @update:model-value="setVoice"
                    />
                    <v-select
                        v-model="roleSettings.speed"
                        :items="['自动','x0.75','x0.9','x1.0','x1.1','x1.25','x1.5']"
                        :label="t('studio.speed')"
                    />
                    <audio
                        v-if="preview"
                        :key="preview"
                        controls
                        :src="preview"
                    />
                </v-card-text><v-card-actions>
                    <v-btn @click="closeRole">
                        {{ t('common.close') }}
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </div>
</template>
<script setup lang="ts">
import { applyMarkdown, chapterMarkdown, chapterRows, newLine, pcmUpload } from '@/utils/audiobook-studio';
import type { StudioDraft, StudioLine, StudioTrack, StudioTake } from '@/utils/audiobook-studio';
const props = defineProps<{
    doc: StudioDraft;
    engine: string;
    voices: any[];
    bookId: number;
    revision: number;
    saveDraft: () => Promise<boolean>;
}>();
const doc = computed(() => props.doc);
const index = defineModel<number>('index', { required: true });
const emit = defineEmits<{ error: [message: string]; editingSource: [dirty: boolean] }>();
const { t } = useI18n();
const { $backend } = useNuxtApp();
const route = useRoute();
const router = useRouter();
const chapter = computed(() => doc.value.chapters[index.value]);
const rows = computed(() => chapterRows(doc.value, index.value));
const current = ref(0);
const selected = computed(() => rows.value[current.value]);
const rail = ref(true);
const raw = ref(false);
const source = ref('');
const scope = ref('book');
const selection = ref('');
function selectRange(event: Event, i: number) {
    const field = event.target as HTMLTextAreaElement;
    if (current.value === i) selection.value = field.value.slice(field.selectionStart, field.selectionEnd);
}
watch([current, index], () => {
    selection.value = '';
});
const takeDialog = ref(false);
const taking = ref(false);
const takeError = ref('');
const history = ref<StudioTake[]>([]);
const takesPath = () => '/book/' + props.bookId + '/audio-studio/line/' + selected.value.id + '/takes';
async function openTakes() {
    if (!selected.value || !(await props.saveDraft())) return;
    takeDialog.value = true;
    takeError.value = '';
    history.value = [];
    try {
        const data = await $backend(takesPath());
        if (data.err !== 'ok') throw new Error(data.msg);
        history.value = data.takes;
    } catch (e) {
        takeError.value = (e as Error).message;
    }
}
async function generateTake() {
    taking.value = true;
    takeError.value = '';
    try {
        const data = await $backend(takesPath(), {
            method: 'POST',
            body: JSON.stringify({ revision: props.revision, selection: selection.value }),
        });
        if (data.err !== 'ok') throw new Error(data.msg);
        history.value.unshift(data.take);
    } catch (e) {
        takeError.value = (e as Error).message;
    } finally {
        taking.value = false;
    }
}
function restoreTake(take: StudioTake) {
    if (!selected.value || !window.confirm(t('studio.restoreTakeConfirm'))) return;
    Object.assign(selected.value, {
        tag: take.tag,
        text: take.text,
        take: { asset: take.asset, voice_key: take.applied_voice_key || take.voice_key },
    });
    takeDialog.value = false;
}
function addRole() {
    const name = window.prompt(t('studio.addRole'))?.trim();
    if (!name) return;
    if (/[\[\]@|#\r\n]/u.test(name) || doc.value.characters.some((r) => r.name === name)) {
        emit('error', t('studio.invalidRole'));
        return;
    }
    doc.value.characters.push({
        ...doc.value.characters[0],
        name,
        position: '配角',
        voice_description: '',
        voice_overrides: {},
    } as (typeof doc.value.characters)[number]);
    openRole(name);
}
function addChapter() {
    if (!flush()) return;
    const title = window.prompt(t('studio.chapterTitle'))?.trim();
    if (!title) return;
    const id = Math.max(...doc.value.chapters.map((c) => c.id)) + 1;
    doc.value.chapters.push({
        id,
        title,
        source_key: 'studio-' + newLine().id,
        volume: '',
        heading: newLine(title),
        lines: [],
        tracks: [],
    });
    choose(doc.value.chapters.length - 1);
}
function renameChapter() {
    if (!flush()) return;
    const title = window.prompt(t('studio.chapterTitle'), chapter.value.title)?.trim();
    if (!title) return;
    if (chapter.value.heading.text === chapter.value.title) chapter.value.heading.text = title;
    chapter.value.title = title;
    syncSource();
}
function removeChapter() {
    if (
        !flush() ||
        doc.value.chapters.length < 2 ||
        !window.confirm(t('studio.removeChapter') + ' · ' + chapter.value.title + '?')
    )
        return;
    doc.value.chapters.splice(index.value, 1);
    index.value = Math.min(index.value, doc.value.chapters.length - 1);
    current.value = 0;
    nextTick(syncSource);
}
const scopeItems = computed(() => ['book', 'chapter'].map((value) => ({ title: t('studio.' + value), value })));
const scopeRows = computed(() =>
    scope.value === 'chapter' ? rows.value : doc.value.chapters.flatMap((_, i) => chapterRows(doc.value, i)),
);
const counts = computed(() => {
    const result: Record<string, number> = {};
    let total = 0;
    for (const row of scopeRows.value) {
        const name = row.tag.split('@')[0];
        result[name] = (result[name] || 0) + row.text.length;
        total += row.text.length;
    }
    for (const name of Object.keys(result)) result[name] = Math.round((100 * result[name]) / (total || 1));
    return result;
});
const visibleRoles = computed(() =>
    doc.value.characters.filter(
        (role) => scope.value === 'book' || role.name === '旁白' || role.name in counts.value,
    ),
);
const roleSettings = computed(() => doc.value.characters.find((role) => role.name === route.query.role));
const voiceItems = computed(() =>
    props.voices
        .filter((v) => v.engine === props.engine)
        .map((v) => ({ id: v.voice_id, name: v.display_name || v.name || v.voice_id })),
);
const preview = computed(
    () =>
        props.voices.find(
            (v) => v.engine === props.engine && v.voice_id === roleSettings.value?.voice_overrides[props.engine],
        )?.preview_url,
);
function setDefaultRole(checked: boolean | null) {
    if (roleSettings.value) doc.value.default_role = checked ? roleSettings.value.name : '旁白';
}
function setVoice(voice: string | null) {
    if (!roleSettings.value) return;
    if (voice) roleSettings.value.voice_overrides[props.engine] = voice;
    else delete roleSettings.value.voice_overrides[props.engine];
}
function openRole(name: string) {
    void router.push({ query: { ...route.query, role: name } });
}
function closeRole() {
    const query = { ...route.query };
    delete query.role;
    void router.replace({ query });
}
function assign(name: string) {
    if (!flush()) return;
    if (selected.value) selected.value.tag = name;
    syncSource();
}
function syncSource() {
    if (raw.value) source.value = chapterMarkdown(doc.value, index.value);
}
function flush() {
    if (!raw.value || source.value === chapterMarkdown(doc.value, index.value)) return true;
    try {
        applyMarkdown(doc.value, index.value, source.value);
        syncSource();
        return true;
    } catch (e) {
        const message = (e as Error).message;
        emit('error', message === 'locked' ? t('studio.lockedSource') : t('studio.invalidLine', { n: message }));
        return false;
    }
}
function setCaret(e: Event) {
    const field = e.target as HTMLTextAreaElement;
    const before = source.value.slice(0, field.selectionStart).split('\n');
    const count = before.filter((s) => /^\[(?!#空白 )[^\]]+\]\s/.test(s)).length;
    current.value = Math.max(0, Math.min(rows.value.length - 1, count - 1));
}
function toggleSource() {
    if (flush()) {
        raw.value = !raw.value;
        syncSource();
    }
}
function choose(i: number) {
    if (flush()) {
        index.value = i;
        current.value = 0;
        syncSource();
    }
}
function move(dir: number) {
    if (!flush()) return;
    const i = index.value;
    doc.value.chapters.splice(i + dir, 0, ...doc.value.chapters.splice(i, 1));
    index.value = i + dir;
    current.value = 0;
    nextTick(syncSource);
}
function removeLine(row: StudioLine) {
    chapter.value.lines.splice(chapter.value.lines.indexOf(row), 1);
    current.value = 0;
}
const speech = computed(() => {
    let end = 0;
    return rows.value.map((row) => {
        const start = end + row.gap;
        const duration = Math.max(0.5, Array.from(row.text).length / 4.5);
        end = start + duration;
        return { row, start, duration };
    });
});
const trackPositions = computed(() => chapter.value.tracks.map((track, index) => ({ track, index })));
const length = computed(() => {
    const last = speech.value.at(-1);
    return Math.max(
        1,
        last ? last.start + last.duration : 0,
        ...chapter.value.tracks.map((v) => v.start + (v.duration || 1)),
    );
});
function region(start: number, duration: number) {
    return { left: (100 * start) / length.value + '%', width: (100 * duration) / length.value + '%' };
}
function locateRow(i: number) {
    current.value = i;
    if (!raw.value) document.getElementById('studio-line-' + rows.value[i].id)?.focus();
}
function focusClip(i: number) {
    document.getElementById('studio-track-' + i)?.focus();
}
function adjustGap(row: StudioLine, delta: number) {
    row.gap = Math.round(Math.min(60, Math.max(0, row.gap + delta)) * 10) / 10;
}
function startGap(event: PointerEvent, row: StudioLine) {
    const el = event.currentTarget as HTMLElement;
    const initial = row.gap;
    el.setPointerCapture(event.pointerId);
    el.onpointermove = (e) => {
        row.gap = initial;
        adjustGap(row, (e.clientY - event.clientY) / 16);
    };
    el.onlostpointercapture = () => {
        el.onpointermove = null;
    };
}
const fileInput = ref<HTMLInputElement>();
const uploading = ref(false);
const trackKind = ref<StudioTrack['kind']>('音效');
const trackKinds = computed(() => [
    { title: t('studio.sfx'), value: '音效' },
    { title: t('studio.music'), value: '音乐' },
]);
async function upload(event: Event) {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0];
    if (!file) return;
    const target = chapter.value;
    uploading.value = true;
    try {
        const { body, duration } = await pcmUpload(file);
        const result = await $backend('/book/' + props.bookId + '/audio-studio/assets', { method: 'POST', body });
        if (result.err !== 'ok') throw new Error(result.msg);
        let name = file.name;
        for (let suffix = 2; doc.value.assets[name] && doc.value.assets[name] !== result.asset; suffix++)
            name = suffix + '-' + file.name;
        const newAsset = !Object.hasOwn(doc.value.assets, name);
        doc.value.assets[name] = result.asset;
        // Resolve references a user has already typed before adding a default clip.
        if (target === chapter.value && raw.value && !flush()) return;
        const attached = newAsset ? target.tracks.filter((track) => track.file === name) : [];
        if (attached.length) {
            for (const track of attached) track.duration = duration;
        } else {
            target.tracks.push({ kind: trackKind.value, file: name, label: file.name, start: 0, gain: 1, duration });
        }
        if (target === chapter.value) syncSource();
    } catch {
        emit('error', t('studio.uploadError'));
    } finally {
        input.value = '';
        uploading.value = false;
    }
}
watch([source, raw], () =>
    emit('editingSource', raw.value && source.value !== chapterMarkdown(doc.value, index.value)),
);
watch(index, syncSource, { flush: 'post' });
defineExpose({ flush });
</script>
<style scoped>
.editor :focus-visible { outline:2px solid rgb(var(--v-theme-primary)); outline-offset:-2px; }
.role button[aria-pressed=true]::after { content:"✓"; margin-inline-start:auto; }
.editor { display:grid; grid-template-columns:minmax(155px, .8fr) minmax(320px, 3fr) minmax(160px, .9fr); border:1px solid rgba(var(--v-border-color),.2); border-radius:12px; overflow:hidden; }
.editor.folded { grid-template-columns:minmax(155px,.8fr) minmax(320px,3.9fr); }
h2 { font-size:1rem; } .roles,.chapters,.paper,.timeline { padding:18px; min-width:0; } .roles,.chapters { background:rgba(var(--v-theme-on-surface),.035); }
.roles h2 { margin-bottom:12px; } .role,.paper-head,.utterance,.clip { display:flex; align-items:center; gap:8px; }
.role { margin-top:8px; } .role button:first-child { display:flex; flex:1; gap:8px; align-items:center; text-align:start; min-height:40px; }
.avatar { background:rgba(var(--v-theme-primary),.14); padding:5px; border-radius:50%; font-size:.8rem; }
small { display:block; font-size:.75rem; } .paper-head { justify-content:space-between; flex-wrap:wrap; margin-bottom:12px; } .paper-head h2 { margin-inline-end:auto; }
.paper { max-height:clamp(280px,calc(100dvh - 530px),660px); min-height:280px; overflow:auto; } .paper-head h2 { font:600 1.35rem Georgia,serif; }
.utterance { align-items:flex-start; padding:6px; } .utterance label { flex:1; min-width:0; } textarea { display:block; width:100%; resize:vertical; font:inherit; color:inherit; }
.selected .utterance,[aria-pressed=true],[aria-current=page] { background:rgba(var(--v-theme-primary),.1); border-radius:6px; } .speaker { font-size:.78rem; padding:3px 6px; }
.gap { width:100%; border-block-end:1px dashed rgba(var(--v-border-color),.16); font-size:.72rem; cursor:ns-resize; touch-action:none; }
.chapters { max-height:60vh; overflow:auto; } .chapters > button { display:block; width:100%; padding:8px 4px; text-align:start; } .chapters button span { margin-right:8px; font-variant-numeric:tabular-nums; }
.take { display:grid; gap:6px; margin:12px 0; } .take audio { max-width:100%; } .timeline { grid-column:1/-1; border-top:1px solid rgba(var(--v-border-color),.2); } .timeline .v-select { max-width:140px; }
.time-grid { display:grid; grid-template-columns:auto minmax(0,1fr); align-items:center; gap:4px 12px; font-size:.8rem; }
.ruler { display:flex; justify-content:space-between; font-variant-numeric:tabular-nums; }
.lane { position:relative; height:26px; border-radius:4px; background:rgba(var(--v-theme-on-surface),.05); }
.lane button { position:absolute; height:100%; padding-inline:4px; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; text-align:start; background:rgba(var(--v-theme-primary),.2); border-inline-end:1px solid rgb(var(--v-theme-surface)); border-radius:4px; }
.lane button[aria-pressed=true] { box-shadow:inset 0 0 0 2px rgb(var(--v-theme-primary)); }
.aux button { background:rgba(var(--v-theme-warning),.27); } .aux.music button { background:rgba(var(--v-theme-success),.25); }
.clip { flex-wrap:wrap; margin-top:8px; font-size:.85rem; } .clip input[type=number] { width:6em; border-bottom:1px solid; } .clip label { display:flex; align-items:center; gap:4px; }
@media(max-width:800px){ .editor,.editor.folded { display:flex;flex-direction:column; } .roles,.chapters { max-height:180px; overflow:auto; } .paper { max-height:none; } }
</style>
