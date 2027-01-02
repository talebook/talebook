import { effects } from './effects.js';
'use strict';
import { api, navigate, projectId, projectKey, fromStudio, initialScreen, assetUrl, realVoices } from './api.js';
import { toEditor, toDocument, roleProfile, narrationPrompt, cuePrompt } from './document.js';
import { chapterHeader, readScriptHeader, deliveryCue, formatScriptRow, parseScriptRow, inlineTags, spokenText, voiceTag } from './script-row.js';
import { createCallLog } from './call-log.js';
import { showTagPicker } from './tag-picker.js';
import { collections, paintPortrait } from './portraits.js';
import { readSelection, restoreSelection, selectedText } from './selection.js';
import { bookVoices, engines, modelIndex, modelOptions, matchesVoice, voiceGroup as localeLabel, voiceTitle } from './voices.js';
import { locale, localizeShell, studioError, tr } from './i18n.js';

localizeShell();
const copy = (value) => JSON.parse(JSON.stringify(value));
let remote = null,
    source = null,
    bookName = '',
    revision = null,
    hasDraft = false;
let roleNames = ['旁白'],
    profiles = [],
    voiceCatalog = [],
    voiceLanguage = null,
    voiceOptions = [],
    voices = [];
let chapterNames = [],
    chapterOrder = [],
    originalTitles = [],
    releasedOrder = [],
    releasedTitles = [];
let assets = {},
    sources = [],
    baseCharacters = [],
    saveTask = Promise.resolve();
let saveTimer,
    savePending = false,
    lastSaved = '',
    conflict = false;
const editionCache = new Map();
const storageSuffix = ':' + (new URLSearchParams(location.search).get('account') || '') + ':' + projectId + ':' + (projectKey || 'default');
const defaultMetadata = { title: '', author: '', summary: '', cover: '' };
// Each role keeps its row tint and its text color when a different voice is selected.
const roleColors = [
    ['#ffffff', '#606060'],
    ['#faebff', '#8e3cab'],
    ['#ebfff8', '#216555'],
    ['#ffebfc', '#943967'],
    ['#f3ffeb', '#46632e'],
    ['#fdffeb', '#745c1a'],
    ['#ebfbff', '#28647a'],
    ['#f8ebff', '#664795'],
    ['#ebebff', '#4d5297'],
    ['#ffebeb', '#93483c'],
];

let metadata = { ...defaultMetadata },
    savedAt = null;
let roleScope = 'chapter',
    roleQuery = '',
    detailRole = null;
let selectedRoleClips = new Set();
let markdownMode = false,
    rawDirty = false,
    rawBackup = null;

function titleLine(type, text) {
    return {
        id: crypto.randomUUID().replaceAll('-', ''),
        heading: type,
        kind: 1,
        role: 0,
        text,
        overrides: { kind: true },
    };
}
let draft = [],
    publishedAudio = [];
const models = ['Edge TTS', 'Qwen3 TTS', 'GPT Realtime 2.1 mini', tr('豆包语音 2.0'), tr('豆包语音 3.0')],
    paragraphKinds = [tr('正文'), tr('标题 1'), tr('标题 2')];
const initialSettings = { volume: 1, fadeIn: 0, fadeOut: 0, kind: 0, role: 0, model: 0, prompt: '' };
let projectSettings = { ...initialSettings };
function paragraphDefaults() {
    const { role, prompt, ...settings } = projectSettings;
    return settings;
}

let chapter = 1,
    selected = 2,
    cast = 1,
    panel = 'roles',
    version = 0;
let generating = null;
let rate = 1,
    playback = null,
    playToken = 0,
    toastTimer;
const byId = (id) => document.getElementById(id);
const audio = new Audio();
const dialog = byId('modal');

const ns = 'http://www.w3.org/2000/svg';
function icon(name) {
    const svg = document.createElementNS(ns, 'svg'),
        use = document.createElementNS(ns, 'use');
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    use.setAttribute('href', '#i-' + name);
    svg.append(use);
    return svg;
}
function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
}
function button(label, cls, action, symbol) {
    const b = el('button', cls);
    if (symbol) b.append(icon(symbol));
    b.append(label);
    b.onclick = action;
    return b;
}
function formatTime(s) {
    const seconds = Math.floor(s);
    return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
}
function currentLines() {
    return draft[chapter];
}
const RATE = 24000;

const decoder = new OfflineAudioContext(2, 1, RATE);
const mediaNames = new Map([
    ['sfx', 'harbor-bell.wav'],
    ['music', 'night-voyage.wav'],
    ['boom', 'boom.mp3'],
]);
const decoded = new Map(),
    speechCache = new Map(),
    files = new Map(),
    takes = new Map(),
    exportsLog = [];
let mix = [],
    releasedMix = [];
let undoStack = [],
    redoStack = [],
    nextId = 1,
    caret = 0,
    selectionEnd = 0,
    zoomScale = 60,
    cursor = 0;
let liveContext = null,
    chosenTake = new Map(),
    ready = new Set();
let currentLayout = [],
    spanSeconds = 0;

function memo(map, key, factory) {
    if (!map.has(key))
        map.set(
            key,
            Promise.resolve()
                .then(factory)
                .catch((e) => {
                    map.delete(key);
                    throw e;
                }),
        );
    return map.get(key);
}
function blank(seconds, channels = 1) {
    return decoder.createBuffer(channels, Math.max(1, Math.ceil(seconds * RATE)), RATE);
}
function lineVoice(l, vm) {
    const id = l.lockedVoice ?? l.voice ?? vm[l.role];
    const model = l.model ?? projectSettings.model;
    if (voiceOptions[id]?.[engines[model]]) return id;
    return defaultVoice(profiles[l.role]?.gender, false, model);
}
function linePrompt(l) {
    return narrationPrompt(l, profiles, projectSettings);
}
function signature(l, vm) {
    return JSON.stringify([
        l.text,
        lineVoice(l, vm),
        l.breaks || [],
        l.cuts || [],
        l.stability ?? 50,
        l.tagState || '',
        l.model ?? projectSettings.model,
        ...((l.model ?? projectSettings.model) >= 2 ? [{ prompt: linePrompt(l) }] : []),
        l.recording || '',
        !!l.clean,
        l.volume ?? 1,
        l.roleVolume ?? 1,
        l.fadeIn || 0,
        l.fadeOut || 0,
        ...(profiles[l.role]?.speed && !['自动', 'x1.0'].includes(profiles[l.role].speed) ? [profiles[l.role].speed] : []),
    ]);
}
function regionId(c, l) {
    return c + '/' + l.id;
}
function isReady(c, l, vm) {
    return ready.has(regionId(c, l) + '/' + signature(l, vm));
}
const callLog = createCallLog({ el, button, running: (id) => isWorking(jobRuns.find((j) => j.id === id)) });
let speechQueue = Promise.resolve(), castAnchor;
function cloudNotice(model) {
    if (model < 2) return '';
    return voiceCatalog.some((v) => v.engine === engines[model])
        ? tr('试听和生成会将朗读文本与提示词发送给服务商，费用由站点承担。')
        : tr('此语音服务未配置，请切换模型或联系管理员。');
}
async function sourceSpeech(text, voice, chapter, model, prompt, role, output) {
    const engine = engines[model];
    if (model >= 2 && !voiceCatalog.some((v) => v.engine === engine))
        throw Error(tr('此语音服务未配置，请切换模型或联系管理员。'));
    const id = voiceOptions[voice]?.[engine] || '';
    const location = chapter == null ? tr('试听音色样例') : chapterNames[chapter];
    const parts = [];
    const buffer = await memo(speechCache, JSON.stringify([text, engine, id, prompt]), () => {
        const task = speechQueue.then(async () => {
            await saveTask;
            output?.signal?.throwIfAborted();
            if (!remote.draft && (!castAnchor || castAnchor.revision !== remote.revision)) {
                const state = await api(baseApi());
                if (!state.draft?.opening) throw Error(tr('剧本准备好后即可试听此音色。'));
                castAnchor = { id: state.draft.opening.id, revision: state.revision };
            }
            const anchor = remote.draft ? { id: remote.draft.opening.id, revision } : castAnchor;
            const res = await callLog.preview(() => api(baseApi() + '/line/' + anchor.id + '/takes', 'POST', {
                revision: anchor.revision,
                preview: { text, voice: id, engine, stream: true, ...(model >= 2 ? { prompt } : {}) },
            }, {
                signal: output?.signal,
                push(data) {
                    const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
                    const samples = new Int16Array(bytes.buffer);
                    const block = decoder.createBuffer(1, samples.length, RATE);
                    const values = block.getChannelData(0);
                    for (let i = 0; i < samples.length; i++) values[i] = samples[i] / 32768;
                    parts.push(block);
                    output?.push(block);
                },
            }), role, location);
            if (res.take) return decodeUrl(assetUrl(projectId, res.take.asset));
            if (!parts.length) throw Error(tr('音频无法读取'));
            return joinBuffers(parts);
        });
        speechQueue = task.catch(() => {});
        return task;
    });
    if (!parts.length) output?.push(buffer);
    return buffer;
}
async function decodeUrl(url) {
    return memo(decoded, url, async () => {
        const response = await fetch(url, { credentials: 'same-origin' });
        if (!response.ok) throw Error(tr('音频无法读取'));
        return decoder.decodeAudioData(await response.arrayBuffer());
    });
}
function shapeDelivery(buf, stability, offset = 0) {
    if (stability === 50) return buf;
    const out = blank(buf.duration),
        src = buf.getChannelData(0),
        dst = out.getChannelData(0);
    // The offline preview approximates delivery variation with a small, continuous timing shift.
    const depth = ((50 - stability) / 50) * (RATE * 0.007);
    for (let i = 0; i < src.length; i++) {
        const pos = Math.min(src.length - 1, Math.max(0, i + depth * Math.sin((2 * Math.PI * (offset + i)) / (RATE * 0.71))));
        const k = Math.floor(pos),
            f = pos - k;
        dst[i] = src[k] * (1 - f) + (src[k + 1] ?? src[k]) * f;
    }
    return out;
}
function joinBuffers(parts, stereo = false) {
    const frames = parts.reduce((a, b) => a + b.length, 0),
        out = decoder.createBuffer(stereo ? 2 : 1, Math.max(1, frames), RATE);
    for (let ch = 0; ch < out.numberOfChannels; ch++) {
        let p = 0;
        for (const b of parts) {
            out.getChannelData(ch).set(b.getChannelData(Math.min(ch, b.numberOfChannels - 1)), p);
            p += b.length;
        }
    }
    return out;
}
function highpass(input) {
    const context = new OfflineAudioContext(input.numberOfChannels, input.length, input.sampleRate);
    const source = context.createBufferSource(), filter = context.createBiquadFilter();
    filter.type = 'highpass';
    filter.frequency.value = 125;
    source.buffer = input;
    source.connect(filter).connect(context.destination);
    source.start();
    return context.startRendering();
}
const knownDurations = new Map();
async function spoken(l, vm, c, output) {
    if (!l.text.trim()) throw Error(tr('请先填写空白段落。'));
    const key = signature(l, vm), prompt = linePrompt(l), model = l.model ?? projectSettings.model;
    const id = regionId(c, l);
    const chosen = chosenTake.get(id);
    const cached = chosen?.sig === key ? chosen : takes.get(id)?.findLast((take) => take.sig === key);
    if (cached?.buffer) {
        knownDurations.set(key, cached.buffer.duration);
        output?.push(cached.buffer);
        return cached.buffer;
    }
    let streamed = 0;
    const sink = output && {
        signal: output.signal,
        push(block) {
            output.push(shapeDelivery(block, l.stability ?? 50, streamed));
            streamed += block.length;
        },
    };
    const buffer = await memo(speechCache, key, async () => {
        if (l.clean) {
            let previous, queue = Promise.resolve();
            const input = await spoken({ ...l, clean: false }, vm, c, output && {
                signal: output.signal,
                push(block) {
                    streamed += block.length;
                    queue = queue.then(async () => {
                        // Warm the offline filter with preceding samples to avoid packet-boundary clicks.
                        const source = previous ? joinBuffers([previous, block]) : block;
                        const filtered = await highpass(source);
                        const out = decoder.createBuffer(1, block.length, RATE);
                        out.copyToChannel(filtered.getChannelData(0).subarray(source.length - block.length), 0);
                        previous = block;
                        output.push(out);
                    });
                },
            });
            await queue;
            return highpass(input);
        }
        if (l.recording) {
            const audio = files.get(l.recording);
            if (!audio) throw Error(tr('本段的录音素材未能读取。'));
            return audio;
        }
        const chunks = [];
        const cue = engines[model] === 'doubao3' && !l.prompt?.trim() && deliveryCue(l.tagState);
        const speak = (text) => sourceSpeech(cue ? '[' + cue + ']' + text : text, lineVoice(l, vm), c, model, prompt, roleLabel(l.role), sink);
        let pos = 0;
        const boundaries = [
            ...(l.breaks || []),
            ...(l.cuts || []).filter((at) => at > 0 && at < l.text.length).map((at) => ({ at, seconds: 0 })),
        ];
        for (const br of boundaries.sort((a, b) => a.at - b.at)) {
            if (br.at > pos) chunks.push(await speak(l.text.slice(pos, br.at)));
            if (br.seconds) {
                const silence = blank(br.seconds);
                chunks.push(silence);
                sink?.push(silence);
            }
            pos = br.at;
        }
        if (pos < l.text.length) chunks.push(await speak(l.text.slice(pos)));
        return shapeDelivery(chunks.length === 1 ? chunks[0] : joinBuffers(chunks), l.stability ?? 50);
    });
    // Playback and selection generation use copies. Reject a late result if
    // the user changed the original paragraph while the provider was busy.
    const current = l.id && draft[c]?.find((row) => row.id === l.id);
    if (signature(l, vm) !== key || (current && linePrompt(current) !== prompt))
        throw Error(tr('朗读设置已更改，请重新生成。'));
    if (!streamed) output?.push(buffer);
    knownDurations.set(key, buffer.duration);
    return buffer;
}
function estimate(l, vm, c) {
    if (l.recording && files.has(l.recording)) return files.get(l.recording).duration;
    const key = signature(l, vm);
    if (knownDurations.has(key)) return knownDurations.get(key);
    return Math.max(0.35, spokenText(l.text).length * 0.235) + (l.breaks || []).reduce((n, b) => n + b.seconds, 0);
}
function positions(lines, vm, c) {
    let t = 0;
    return lines.map((l) => {
        t += l.gap || 0;
        const start = t,
            duration = estimate(l, vm, c);
        t += duration;
        return { start, duration, end: t };
    });
}
function capture() {
    return {
        projectSettings: { ...projectSettings },
        draft: copy(draft),
        voices: [...voices],
        mix: copy(mix),
        chapter,
        selected,
        chapterNames: [...chapterNames],
        chapterOrder: [...chapterOrder],
        roleNames: [...roleNames],
        profiles: copy(profiles),
    };
}
function remember() {
    undoStack.push(capture());
    if (undoStack.length > 60) undoStack.shift();
    redoStack = [];
    syncUndo();
}
function syncUndo() {
    byId('undo').disabled = !undoStack.length;
    byId('redo').disabled = !redoStack.length;
}
function undoMove(from, to) {
    if (!from.length || generating) return;
    to.push(capture());
    const state = from.pop();
    projectSettings = state.projectSettings;
    draft = state.draft;
    voices = state.voices;
    mix = state.mix;
    chapterNames = state.chapterNames;
    chapterOrder = state.chapterOrder;
    roleNames = state.roleNames;
    profiles = state.profiles;
    clearRoleRoute();
    goTo(state.chapter, state.selected);
    syncUndo();
    checkpoint();
}
function demoAsset(type) {
    if (files.has(type)) return files.get(type);
    const music = type === 'music',
        buf = blank(music ? 8 : 2.4),
        data = buf.getChannelData(0);
    for (let i = 0; i < data.length; i++) {
        const t = i / RATE;
        if (music) {
            const beat = Math.floor(t),
                local = t - beat,
                hz = [220, 261.63, 329.63, 392, 293.66, 261.63, 246.94, 196][beat % 8];
            data[i] =
                0.3 *
                Math.min(1, local * 30) *
                Math.exp(-local * 3.8) *
                (Math.sin(2 * Math.PI * hz * t) + 0.25 * Math.sin(4 * Math.PI * hz * t));
        } else
            data[i] =
                0.38 *
                Math.min(1, t * 70) *
                Math.exp(-2.5 * t) *
                (Math.sin(2 * Math.PI * 497 * t) + 0.36 * Math.sin(2 * Math.PI * 991 * t));
    }
    files.set(type, buf);
    return buf;
}
function snapshotTake(c, l, vm, buffer) {
    const id = regionId(c, l),
        sig = signature(l, vm);
    const arr = takes.get(id) || [];
    const item = { n: (arr.at(-1)?.n || 0) + 1, when: new Date(), line: copy(l), voice: lineVoice(l, vm), sig, buffer };
    item.line.model ??= projectSettings.model;
    if (item.line.model >= 2) item.prompt = linePrompt(l);
    arr.push(item);
    takes.set(id, arr);
    chosenTake.set(id, item);
    ready.add(id + '/' + sig);
    const upload = uploadBuffer(buffer)
        .then((asset) => {
            item.asset = asset;
            checkpoint();
        })
        .catch((e) => sayStatus(e.message))
        .finally(() => pendingAuditions.delete(item));
    pendingAuditions.set(item, upload);
    return item;
}
async function prepareLines(lines, vm, c) {
    for (const l of lines) {
        const buf = await spoken(l, vm, c);
        if (!isReady(c, l, vm)) snapshotTake(c, l, vm, buf);
    }
}
async function renderAudio(lines, vm, c, settings) {
    const speech = await Promise.all(lines.map((l) => spoken(l, vm, c))),
        pos = positions(lines, vm, c);
    return mixBuffers(lines, speech, pos, settings);
}
async function mixBuffers(lines, speech, pos, settings) {
    const ends = settings.tracks.map((t) => t.start + t.length);
    const end = Math.max(0.01, pos.at(-1)?.end || 0, ...ends);
    const offline = new OfflineAudioContext(2, Math.ceil(end * RATE), RATE);
    function add(buffer, start, vol, offset = 0, length = buffer.duration, fadeIn = 0, fadeOut = 0, elapsed = 0) {
        const node = offline.createBufferSource(),
            gain = offline.createGain();
        node.buffer = buffer;
        gain.gain.setValueAtTime(fadeIn ? vol * Math.min(1, elapsed / fadeIn) : vol, start);
        const attack = Math.min(Math.max(0, fadeIn - elapsed), length),
            release = Math.min(fadeOut, length - attack);
        if (attack) gain.gain.linearRampToValueAtTime(vol * ((elapsed + attack) / fadeIn), start + attack);
        if (release) {
            gain.gain.setValueAtTime(vol, start + length - release);
            gain.gain.linearRampToValueAtTime(0, start + length);
        }
        node.connect(gain).connect(offline.destination);
        node.start(start, offset, Math.min(length, buffer.duration - offset));
    }
    if (!settings.muted)
        speech.forEach((b, i) =>
            add(
                b,
                pos[i].start,
                settings.volume * (lines[i].volume ?? 1) * (lines[i].roleVolume ?? 1),
                0,
                b.duration,
                lines[i].fadeIn || 0,
                lines[i].fadeOut || 0,
                pos[i].elapsed || 0,
            ),
        );
    for (const t of settings.tracks) if (!t.muted) add(files.get(t.asset), t.start, t.volume, t.offset, t.length);
    const out = await offline.startRendering();
    let peak = 1;
    for (let ch = 0; ch < out.numberOfChannels; ch++) {
        const data = out.getChannelData(ch);
        for (let i = 0; i < data.length; i++) peak = Math.max(peak, Math.abs(data[i]));
    }
    if (peak > 1)
        for (let ch = 0; ch < out.numberOfChannels; ch++) {
            const data = out.getChannelData(ch);
            for (let i = 0; i < data.length; i++) data[i] /= peak;
        }
    return { out, pos };
}
function stopAudio(redraw = true) {
    playback?.output?.stop();
    playback?.resetCast?.();
    const sample = playback?.sampleButton;
    if (sample) {
        sample.setAttribute('aria-pressed', 'false');
        sample.setAttribute('aria-label', tr('试听') + (locale === 'zh-CN' ? '' : ' ') + (sample.dataset.sample || tr('当前角色')));
        sample.replaceChildren(icon('play'), sample.dataset.sample ? '' : tr('试听'));
    }
    ++playToken;
    audio.pause();
    audio.onended = null;
    audio.onerror = null;
    playback = null;
    if ((redraw || byId('playStatus').textContent) && screenName === 'studio') updateCursor();
    document
        .querySelectorAll(
            '.listen-rows button,.compare-controls button,#releasesDesk [aria-pressed]:not(.edition-item)',
        )
        .forEach((b) => b.setAttribute('aria-pressed', 'false'));
}
function unlockAudio() {
    liveContext ??= new AudioContext();
    return liveContext.resume();
}
// Schedule packets on the audio clock. A gap in delivery is not the end of a preview.
function previewOutput(token, speed = 1, level = 1) {
    const nodes = new Set();
    const controller = new AbortController();
    const gain = liveContext.createGain();
    gain.gain.value = level;
    gain.connect(liveContext.destination);
    let until = 0, complete = false, after, elapsed = 0;
    let mediaSource, modulation;
    function drained() {
        if (complete && !nodes.size && token === playToken) {
            stopAudio();
            after?.();
        }
    }
    const output = {
        signal: controller.signal,
        playSample(url, stability) {
            const player = new Audio(url);
            output.media = player;
            player.playbackRate = speed;
            mediaSource = liveContext.createMediaElementSource(player);
            if (stability === 50) mediaSource.connect(gain);
            else {
                const delay = liveContext.createDelay();
                const depth = liveContext.createGain();
                depth.gain.value = (stability - 50) * 0.007;
                delay.delayTime.value = Math.abs(depth.gain.value);
                modulation = liveContext.createOscillator();
                modulation.frequency.value = speed / 0.71;
                modulation.connect(depth).connect(delay.delayTime);
                modulation.start();
                mediaSource.connect(delay).connect(gain);
            }
            player.onended = () => stopAudio();
            player.onerror = () => {
                stopAudio();
                sayStatus(tr('音频无法读取'));
            };
            return player.play();
        },
        started: false,
        paused: false,
        push(buffer, offset = 0, duration = buffer.duration - offset) {
            if (token !== playToken || duration <= 0) return;
            const node = liveContext.createBufferSource();
            node.buffer = buffer;
            node.playbackRate.value = speed;
            node.connect(gain);
            nodes.add(node);
            node.onended = () => {
                nodes.delete(node);
                drained();
            };
            const start = Math.max(liveContext.currentTime + 0.025, until);
            node.start(start, offset, duration);
            until = start + duration / speed;
            if (output.tick) {
                const base = elapsed;
                elapsed += duration;
                function frame() {
                    if (token !== playToken) return;
                    const t = (liveContext.currentTime - start) * speed;
                    if (t >= 0) output.tick(base + Math.min(t, duration));
                    if (t < duration) requestAnimationFrame(frame);
                }
                requestAnimationFrame(frame);
            }
            if (!output.started) output.onstart?.();
            output.started = true;
        },
        finish(callback) {
            after = callback;
            complete = true;
            drained();
        },
        stop() {
            if (!complete) controller.abort();
            if (output.media) {
                output.media.onended = output.media.onerror = null;
                output.media.pause();
                output.media.removeAttribute('src');
                output.media.load();
                mediaSource.disconnect();
                modulation?.stop();
            }
            for (const node of nodes) {
                node.onended = null;
                node.stop();
                node.disconnect();
            }
            gain.disconnect();
            if (output.paused) liveContext.resume();
        },
    };
    playback.output = output;
    return output;
}
async function voiceSample(v, role, output, stability = 50) {
    const option = voiceOptions[v];
    const sample = projectSettings.model === 1 ? option?.qwenSample : projectSettings.model === 0 ? option?.sample : null;
    if (sample) {
        await output.playSample(sample, stability);
        if (playback?.output === output) {
            output.started = true;
            output.onstart?.();
        }
        return;
    }
    const example = voiceLanguage.code === 'zh' ? '你好，欢迎收听有声书。窗外的雨终于停了。' :
        (remote.draft?.opening?.text || bookName);
    await sourceSpeech(example, v, null, projectSettings.model, linePrompt({ role }), roleLabel(role), output);
    output.finish();
}
function castPreviewButton(r, samples) {
    const lines = samples.map(([, text]) => text);
    const useLines = () => lines.length && !generating;
    const control = button('', 'btn', toggle);
    control.id = 'castPreview';
    control.setAttribute('aria-live', 'polite');
    function resetCast() {
        control.replaceChildren(icon('play'), useLines() ? tr('试听书中对白') : tr('试听音色样例'));
    }
    resetCast();
    async function toggle() {
        if (playback?.resetCast === resetCast) {
            const output = playback.output;
            if (!output?.started) return stopAudio();
            output.paused = !output.paused;
            if (output.media) {
                if (output.paused) output.media.pause();
                else await output.media.play();
            } else if (output.paused) await liveContext.suspend();
            else await liveContext.resume();
            if (playback?.output === output)
                control.replaceChildren(icon(output.paused ? 'play' : 'pause'), output.paused ? tr('继续试听') : tr('暂停试听'));
            return;
        }
        stopAudio();
        const token = playToken;
        playback = { kind: 'cast', resetCast };
        control.replaceChildren(icon('stop'), tr('取消试听'));
        try {
            await unlockAudio();
            if (token !== playToken) return;
            const output = previewOutput(token, speechRate(profiles[r].speed));
            output.onstart = () => control.replaceChildren(icon('pause'), tr('暂停试听'));
            if (!useLines()) return await voiceSample(voices[r], r, output);
            for (const text of lines) {
                if (token !== playToken) return;
                await sourceSpeech(text, voices[r], null, projectSettings.model, linePrompt({ role: r }), roleLabel(r), output);
            }
            output.finish();
        } catch (e) {
            if (token !== playToken) return;
            stopAudio();
            sayStatus(e.message);
        }
    }
    return control;
}
let lookAhead = true,
    stopAfterParagraph = false;
function playbackOptions() {
    const body = modal(tr('播放设置'));
    for (const [label, value, update] of [
        [tr('提前生成'), lookAhead, (v) => (lookAhead = v)],
        [tr('段落后暂停'), stopAfterParagraph, (v) => (stopAfterParagraph = v)],
    ]) {
        const row = el('label', 'check-option'),
            check = el('input');
        check.type = 'checkbox';
        check.checked = value;
        check.onchange = () => update(check.checked);
        row.append(check, label);
        body.append(row);
    }
    action(tr('完成'), closeModal, true);
}
async function playDraft() {
    stopAudio(false);
    const requested = playToken,
        c = chapter,
        lines = copy(draft[c]),
        vm = [...voices],
        layers = copy(mix[c]);
    const initialLayout = positions(lines, vm, c);
    let i = initialLayout.findIndex((p) => p.end > cursor);
    let at = cursor;
    if (i === -1) i = lines.length;
    playback = { kind: 'draft' };
    updateCursor();
    try {
        await unlockAudio();
        if (requested !== playToken) return;
        // Prefetch at most one line. If playback catches up, forward its remaining packets live.
        function prepare(line) {
            const pending = { blocks: [] };
            pending.result = spoken(line, vm, c, {
                signal: playback.output.signal,
                push(block) {
                    if (pending.send) pending.send(block);
                    else pending.blocks.push(block);
                },
            }).then(buffer => ({ buffer }), error => ({ error }));
            return pending;
        }
        async function part(index, pending) {
            const session = playToken;
            const line = lines[index];
            playback = { kind: 'draft', preparing: line && !isReady(c, line, vm) && !line.recording };
            updateCursor();
            try {
                const output = previewOutput(session, rate);
                const start = index === 0 ? 0 : positions(lines, vm, c)[index - 1].end;
                const origin = at;
                output.tick = (t) => {
                    cursor = origin + t;
                    updateCursor();
                };
                output.onstart = () => {
                    playback.preparing = false;
                    if (line) {
                        selected = index;
                        cast = line.role;
                        paintSelection();
                        renderPanel();
                        renderTrack();
                        renderEditorStatus();
                    }
                    updateCursor();
                };
                let time = start;
                async function mixBlock(block, gap, last) {
                    if (session !== playToken) return;
                    const end = time + gap + block.duration;
                    if (end > at) {
                        const tracks = [];
                        for (const t of layers.tracks) {
                            const left = Math.max(time, t.start), right = Math.min(end, t.start + t.length);
                            if (right > left) tracks.push({
                                ...t, start: left - time, offset: t.offset + left - t.start, length: right - left,
                            });
                        }
                        const offset = Math.max(0, at - time);
                        const elapsed = Math.max(0, time - start - (line?.gap || 0));
                        const part = { ...line, fadeOut: last ? line?.fadeOut : 0 };
                        const { out } = await mixBuffers([part], [block], [{ start: gap, end: end - time, elapsed }], { ...layers, tracks });
                        output.push(out, offset);
                    }
                    time = end;
                }
                if (line) {
                    pending ??= prepare(line);
                    let blocks = [], frames = 0, queue = Promise.resolve();
                    function flush(count, last) {
                        const batch = blocks.splice(0, count);
                        if (!batch.length) return;
                        const block = batch.length === 1 ? batch[0] : joinBuffers(batch);
                        frames -= block.length;
                        queue = queue.then(() => mixBlock(block, time === start ? line.gap || 0 : 0, last));
                    }
                    pending.send = (block) => {
                        if (session !== playToken) return;
                        blocks.push(block);
                        frames += block.length;
                        // Keep only the fade-out tail until the final duration is known.
                        const hold = RATE * (line.fadeOut || 0);
                        if (frames < hold + RATE * 0.08) return;
                        let count = blocks.length, tail = 0;
                        while (count && tail < hold) tail += blocks[--count].length;
                        flush(count, false);
                    };
                    for (const block of pending.blocks) pending.send(block);
                    pending.blocks.length = 0;
                    const result = await pending.result;
                    if (session !== playToken) return;
                    if (result.error) throw result.error;
                    flush(blocks.length, true);
                    if (!isReady(c, line, vm)) {
                        snapshotTake(c, line, vm, result.buffer);
                        renderTrack();
                        renderEditorStatus();
                    }
                    await queue;
                } else {
                    const end = Math.max(start, ...layers.tracks.map(t => t.start + t.length));
                    if (end > start) await mixBlock(blank(end - start), 0, true);
                }
                if (session !== playToken) return;
                const next = lines[index + 1];
                const ahead = lookAhead && !stopAfterParagraph && next ? prepare(next) : null;
                output.finish(() => {
                    at = time;
                    cursor = time;
                    if (!stopAfterParagraph && line) {
                        if (next || layers.tracks.some(t => t.start + t.length > time + 0.002))
                            return part(index + 1, ahead);
                        cursor = 0;
                    }
                    updateCursor();
                });
            } catch (err) {
                if (session === playToken) {
                    stopAudio();
                    sayStatus(err.message);
                }
            }
        }
        part(i);
    } catch (e) {
        if (requested !== playToken) return;
        stopAudio();
        sayStatus(e.message);
    }
}

function pcm16(f) {
    return Math.max(-32768, Math.min(32767, Math.round(f * 32767)));
}
async function encodeFile(buffer, format) {
    const n = buffer.length,
        ch = buffer.numberOfChannels,
        l = buffer.getChannelData(0),
        r = buffer.getChannelData(ch - 1);
    if (format === 'mp3') {
        const encoder = new lamejs.Mp3Encoder(2, RATE, 96),
            parts = [];
        for (let i = 0; i < n; i += 1152) {
            const a = Int16Array.from(l.subarray(i, i + 1152), pcm16),
                b = Int16Array.from(r.subarray(i, i + 1152), pcm16);
            const chunk = encoder.encodeBuffer(a, b);
            if (chunk.length) parts.push(Uint8Array.from(chunk));
            if (i % (1152 * 32) === 0) await new Promise((done) => setTimeout(done, 0));
        }
        parts.push(Uint8Array.from(encoder.flush()));
        return new Blob(parts, { type: 'audio/mpeg' });
    }
    const bytes = new ArrayBuffer(44 + n * 4),
        view = new DataView(bytes),
        byte = new Uint8Array(bytes);
    function tag(i, s) {
        for (let j = 0; j < s.length; j++) byte[i + j] = s.charCodeAt(j);
    }
    tag(0, 'RIFF');
    view.setUint32(4, 36 + n * 4, true);
    tag(8, 'WAVE');
    tag(12, 'fmt ');
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 2, true);
    view.setUint32(24, RATE, true);
    view.setUint32(28, RATE * 4, true);
    view.setUint16(32, 4, true);
    view.setUint16(34, 16, true);
    tag(36, 'data');
    view.setUint32(40, n * 4, true);
    for (let i = 0; i < n; i++) {
        view.setInt16(44 + i * 4, pcm16(l[i]), true);
        view.setInt16(46 + i * 4, pcm16(r[i]), true);
    }
    return new Blob([bytes], { type: 'audio/wav' });
}
async function zipFiles(entries) {
    const headers = [],
        directory = [];
    let offset = 0,
        centralSize = 0;
    const crcTable = Uint32Array.from({ length: 256 }, (_, v) => {
        for (let i = 0; i < 8; i++) v = (v >>> 1) ^ (v & 1 ? 0xedb88320 : 0);
        return v;
    });
    for (const entry of entries) {
        const data = new Uint8Array(await entry.blob.arrayBuffer()),
            name = new TextEncoder().encode(entry.name);
        let crc = 0xffffffff;
        for (const b of data) crc = crcTable[(crc ^ b) & 255] ^ (crc >>> 8);
        crc ^= 0xffffffff;
        function header(central) {
            const base = central ? 46 : 30,
                b = new Uint8Array(base + name.length),
                v = new DataView(b.buffer),
                delta = central ? 2 : 0;
            v.setUint32(0, central ? 0x02014b50 : 0x04034b50, true);
            if (central) v.setUint16(4, 20, true);
            v.setUint16(4 + delta, 20, true);
            v.setUint16(6 + delta, 2048, true);
            v.setUint16(12 + delta, 33, true);
            v.setUint32(14 + delta, crc, true);
            v.setUint32(18 + delta, data.length, true);
            v.setUint32(22 + delta, data.length, true);
            v.setUint16(26 + delta, name.length, true);
            if (central) v.setUint32(42, offset, true);
            b.set(name, base);
            return b;
        }
        const local = header(false),
            central = header(true);
        headers.push(local, data);
        directory.push(central);
        centralSize += central.length;
        offset += local.length + data.length;
    }
    const end = new Uint8Array(22),
        v = new DataView(end.buffer);
    v.setUint32(0, 0x06054b50, true);
    v.setUint16(8, entries.length, true);
    v.setUint16(10, entries.length, true);
    v.setUint32(12, centralSize, true);
    v.setUint32(16, offset, true);
    return new Blob([...headers, ...directory, end], { type: 'application/zip' });
}

function sayStatus(message) {
    if (dialog.open) {
        byId('audioMsg').textContent = message;
        return;
    }
    clearTimeout(toastTimer);
    byId('toast').textContent = message;
    toastTimer = setTimeout(() => (byId('toast').textContent = ''), 4200);
}
function dirtyChapters() {
    return chapterOrder.filter(
        (c) =>
            chapterAudioState(draft[c]) !== publishedAudio[c] ||
            JSON.stringify(mix[c]) !== JSON.stringify(releasedMix[c]),
    );
}
function chapterAudioState(lines, castProfiles = profiles, settings = projectSettings) {
    return JSON.stringify(lines.map((line) => audioFields(line, castProfiles, settings)));
}
function audioFields(l, castProfiles, settings) {
    return [
        l.role,
        l.text,
        l.gap || 0,
        l.breaks || [],
        l.lockedVoice ?? l.voice ?? null,
        l.volume ?? 1,
        l.fadeIn || 0,
        l.fadeOut || 0,
        l.cuts || [],
        l.roleVolume ?? 1,
        l.stability ?? 50,
        l.specialTag || '',
        l.tagState || '',
        l.kind ?? 0,
        l.model ?? settings.model ?? 0,
        narrationPrompt(l, castProfiles, settings),
        l.recording || '',
        !!l.clean,
        l.overrides || {},
    ];
}
function showPanel(name) {
    if (name !== 'tools') clearTool();
    if (name !== 'roles' && detailRole !== null) clearRoleRoute();
    panel = name;
    document.querySelectorAll('[data-panel]').forEach((b) => {
        b.classList.toggle('active', b.dataset.panel === name);
        b.setAttribute('aria-pressed', String(b.dataset.panel === name));
    });
    renderPanel();
}
function focusLine(i, offset = 0) {
    const root = byId('script');
    if (!root.children[i]) return;
    restoreSelection(root, { start: { index: i, offset } });
    root.children[i].scrollIntoView({ block: 'nearest' });
}
function goTo(c, i = 0, focus = false) {
    clearTool();
    selectedRoleClips.clear();
    stopAudio(false);
    if (c !== chapter) {
        clearRoleRoute();
        roleQuery = '';
    }
    chapter = c;
    selected = Math.min(Math.max(0, i), draft[c].length - 1);
    cast = currentLines()[selected].role;
    caret = 0;
    selectionEnd = 0;
    cursor = positions(currentLines(), voices, c)[selected]?.start || 0;
    render();
    byId('main').scrollTop = 0;
    if (focus) focusLine(selected);
}
function refreshDraft() {
    stopAudio(false);
    checkpoint();
    byId('saveStatus').textContent = tr('未保存');
    updateHeader();
    renderChapters();
    renderPanel();
    renderTrack();
    renderEditorStatus();
    syncSource();
}
function renderChapters() {
    const list = byId('chapterList');
    list.className = 'chapter-list';
    list.replaceChildren();
    const dirty = dirtyChapters();
    for (const c of chapterOrder) {
        const row = el('div', 'chapter-row');
        row.dataset.chapter = c;
        const handle = button('', 'chapter-grip', () => {}, 'grip');
        handle.title = tr('拖动排序，或用上下方向键移动');
        handle.setAttribute('aria-label', tr('移动章节 ') + chapterNames[c]);
        const jump = button(chapterNames[c], 'chapter-name', () => goTo(c));
        jump.setAttribute('aria-current', String(chapter === c));
        jump.title = chapterNames[c];
        const more = button('', 'chapter-more', () => chapterMenu(c, more), 'dots');
        more.setAttribute('aria-label', chapterNames[c] + tr(' 的章节操作'));
        more.setAttribute('aria-haspopup', 'menu');
        row.append(handle, jump);
        if (c === chapter) {
            const tick = el('span', 'tickmark');
            tick.append(icon('check'));
            row.append(tick);
        } else if (dirty.includes(c)) jump.title += tr(' · 已修改');
        row.append(more);
        list.append(row);
        handle.onkeydown = (e) => {
            if (!['ArrowUp', 'ArrowDown'].includes(e.key)) return;
            e.preventDefault();
            const target = chapterOrder.indexOf(c) + (e.key === 'ArrowUp' ? -1 : 1);
            if (target >= 0 && target < chapterOrder.length) {
                moveChapter(c, target);
                list.querySelector('[data-chapter="' + c + '"] .chapter-grip').focus();
            }
        };
        let slot = null,
            originY;
        handle.onpointerdown = (e) => {
            if (e.button !== 0) return;
            originY = e.clientY;
            slot = null;
            handle.setPointerCapture(e.pointerId);
        };
        handle.onpointermove = (e) => {
            if (!handle.hasPointerCapture(e.pointerId) || Math.abs(e.clientY - originY) < 3) return;
            const others = [...list.children].filter((n) => n !== row);
            const next = others.find((n) => {
                const r = n.getBoundingClientRect();
                return e.clientY < r.top + r.height / 2;
            });
            slot = next ? others.indexOf(next) : others.length;
            row.classList.add('moving');
            for (const n of list.children) n.classList.remove('drop-before', 'drop-after');
            if (next) next.classList.add('drop-before');
            else others.at(-1)?.classList.add('drop-after');
            const rect = byId('chapterNav').getBoundingClientRect();
            if (e.clientY < rect.top + 30) byId('chapterNav').scrollBy(0, -12);
            if (e.clientY > rect.bottom - 30) byId('chapterNav').scrollBy(0, 12);
        };
        handle.onpointerup = (e) => {
            if (handle.hasPointerCapture(e.pointerId)) handle.releasePointerCapture(e.pointerId);
            if (slot !== null && slot !== chapterOrder.indexOf(c)) moveChapter(c, slot);
            else renderChapters();
        };
        handle.onpointercancel = renderChapters;
    }
}
function moveOpeningTitle(previousFirst) {
    const first = chapterOrder[0];
    if (previousFirst !== first) {
        const lines = draft[previousFirst],
            index = lines.findIndex((l) => l.heading === 'book');
        if (index >= 0) draft[first].unshift(lines.splice(index, 1)[0]);
    }
}
function moveChapter(c, target) {
    const from = chapterOrder.indexOf(c);
    if (from === target || from < 0 || target < 0 || target >= chapterOrder.length) return;
    const previousFirst = chapterOrder[0],
        line = currentLines()[selected];
    remember();
    chapterOrder.splice(from, 1);
    chapterOrder.splice(target, 0, c);
    moveOpeningTitle(previousFirst);
    goTo(chapter, currentLines().indexOf(line));
    refreshDraft();
    sayStatus(tr('已移至第 {0} 章', target + 1));
}
function chapterMenu(c, anchor) {
    const menu = byId('chapterMenu');
    if (menu.matches(':popover-open')) menu.hidePopover();
    menu.replaceChildren();
    function item(label, run, disabled = false) {
        const b = button(label, '', () => {
            menu.hidePopover();
            run();
        });
        b.setAttribute('role', 'menuitem');
        b.disabled = disabled;
        menu.append(b);
    }
    const i = chapterOrder.indexOf(c);
    item(tr('重命名'), () => chapterTitleForm(c));
    item(tr('上移'), () => moveChapter(c, i - 1), i === 0);
    item(tr('下移'), () => moveChapter(c, i + 1), i === chapterOrder.length - 1);
    item(
        tr('移除'),
        () => {
            const b = modal(tr('移除「{0}」？', chapterNames[c]));
            b.append(el('p', null, tr('将此章移出有声书。可用撤销恢复正文和音轨。')));
            action(tr('取消'), closeModal);
            action(
                tr('移除章节'),
                () => {
                    const previousFirst = chapterOrder[0],
                        line = currentLines()[selected];
                    remember();
                    chapterOrder.splice(i, 1);
                    moveOpeningTitle(previousFirst);
                    closeModal();
                    goTo(
                        chapter === c ? chapterOrder[Math.min(i, chapterOrder.length - 1)] : chapter,
                        chapter === c ? 0 : currentLines().indexOf(line),
                    );
                    refreshDraft();
                },
                true,
            );
        },
        chapterOrder.length === 1,
    );
    const r = anchor.getBoundingClientRect();
    menu.style.left = Math.max(4, r.right - 148) + 'px';
    menu.showPopover();
    menu.style.top = Math.min(r.bottom + 3, innerHeight - menu.offsetHeight - 6) + 'px';
    menu.querySelector('button').focus();
}
function chapterTitleForm(c = null) {
    const b = modal(c === null ? tr('添加章节') : tr('重命名章节')),
        label = el('label', 'config-row', tr('章节名称')),
        input = el('input');
    input.required = true;
    input.maxLength = 100;
    input.value = c === null ? '' : chapterNames[c];
    label.append(input);
    b.append(label);
    action(tr('取消'), closeModal);
    const apply = action(
        c === null ? tr('添加') : tr('保存'),
        () => {
            const name = input.value.trim();
            if (!name) {
                input.setCustomValidity(tr('请输入章节名称'));
                input.reportValidity();
                return;
            }
            remember();
            let target = c;
            if (c === null) {
                target = chapterNames.length;
                chapterNames.push(name);
                chapterOrder.splice(chapterOrder.indexOf(chapter) + 1, 0, target);
                draft[target] = [
                    titleLine('chapter', name),
                    {
                        id: crypto.randomUUID().replaceAll('-', ''),
                        role: projectSettings.role,
                        defaultRole: true,
                        text: '',
                        ...paragraphDefaults(),
                        ...deliveryFor(projectSettings.role),
                    },
                ];
                mix[target] = { volume: 1, muted: false, tracks: [] };
            } else {
                const title = draft[c].find((line) => line.heading === 'chapter');
                if (title && !title.locked && title.text === chapterNames[c] && title.text !== name) {
                    updateLineText(title, name);
                }
                chapterNames[c] = name;
            }
            closeModal();
            goTo(c === null ? target : chapter, c === null ? 1 : selected);
            refreshDraft();
            if (c === null && !markdownMode) focusLine(1);
        },
        true,
    );
    input.oninput = () => input.setCustomValidity('');
    input.onkeydown = (e) => {
        if (e.key === 'Enter' && !e.isComposing) apply.click();
    };
    input.focus();
    input.select();
}
function deliveryFor(r) {
    return { roleVolume: profiles[r].volume, stability: profiles[r].stability };
}
function rolePalette(r) {
    return roleColors[r === 0 ? 0 : 1 + ((r - 1) % (roleColors.length - 1))];
}
const nameCharacters = new Intl.Segmenter('zh', { granularity: 'grapheme' });
function roleAvatar(r, id = profiles[r]?.avatar) {
    const characters = Array.from(nameCharacters.segment(roleLabel(r)), (part) => part.segment);
    const face = el('span', 'role-avatar', characters.slice(0, 2).join(''));
    face.style.setProperty('--role-ink', rolePalette(r)[1]);
    paintPortrait(face, id);
    face.setAttribute('aria-hidden', 'true');
    return face;
}
function avatarPicker(r, change) {
    const trigger = button('', 'avatar-picker', open);
    trigger.type = 'button';
    trigger.setAttribute('aria-label', tr('更换角色头像'));
    trigger.setAttribute('aria-haspopup', 'dialog');
    trigger.title = tr('更换角色头像');
    trigger.append(roleAvatar(r), icon('edit'));
    function open() {
        const body = modal(tr('选择角色头像'));
        const tabs = el('div', 'portrait-tabs');
        const grid = el('div', 'portrait-grid');
        const current = profiles[r].avatar;
        let selected = current;
        function draw(group) {
            for (const tab of tabs.children) tab.setAttribute('aria-pressed', String(tab.dataset.group === group.key));
            grid.replaceChildren();
            for (const entry of group.entries) {
                const item = button('', 'portrait-choice', () => {
                    selected = entry.id;
                    for (const b of grid.children) b.setAttribute('aria-pressed', String(b === item));
                });
                item.append(roleAvatar(r, entry.id), el('small', null, tr(entry.name)));
                item.setAttribute('aria-pressed', String(selected === entry.id));
                grid.append(item);
            }
        }
        for (const group of collections) {
            const tab = button(tr(group.title), '', () => draw(group));
            tab.dataset.group = group.key;
            tabs.append(tab);
        }
        body.append(tabs, grid);
        function apply(value) {
            closeModal();
            if (current !== value) {
                change(value);
                trigger.firstElementChild.replaceWith(roleAvatar(r, value));
            }
            trigger.focus();
        }
        action(tr('恢复文字头像'), () => apply('')).disabled = !current;
        action(tr('取消'), closeModal);
        action(tr('确定'), () => apply(selected), true);
        draw(collections.find((g) => current?.startsWith(g.key + '-')) || collections[0]);
    }
    return trigger;
}
const speedChoices = ['自动', 'x0.75', 'x0.9', 'x1.0', 'x1.1', 'x1.25', 'x1.5'];
const speechRate = (value) => Number(value?.replace(/^x/, '')) || 1;
function roleChoice(key, title, options, value) {
    const field = el('label', 'role-field');
    const select = el('select');
    select.name = key;
    select.setAttribute('aria-label', title);
    for (const item of new Set([...options, value])) {
        select.add(new Option(key === 'speed' && item.startsWith('x') ? item.slice(1) + '×' : tr(item), item));
    }
    select.value = value;
    field.append(el('span', null, title), select);
    return field;
}
function roleAttributes(r) {
    const p = profiles[r];
    const fields = el('div', 'role-attributes');
    if (r) fields.append(roleChoice('position', tr('定位'), ['主角', '重要角色', '配角', '群体', '未知'], p.position));
    fields.append(
        roleChoice('gender', tr('性别'), ['未知', '男', '女', '中性'], p.gender),
        roleChoice('age_group', tr('年龄段'), ['未知', '童年', '少年', '青年', '中年', '老年', '幼体', '成年', '古老'], p.age_group),
        roleChoice('character_type', tr('类型'), ['人类', '神明', '鬼魂', '妖怪', '灵兽', '怪兽', '机器人', '其他非人类'], p.character_type),
        roleChoice('region', tr('地域'), ['未知', '中原', '北京', '上海', '东北', '天津', '南京/江淮', '陕西/西北山区',
            '闽南/福建/台湾', '四川/重庆/西南山区', '广东/香港/岭南', '山区', '海外·英语区', '海外·西班牙/拉美'], p.region),
    );
    return fields;
}
function showOpeningLink() {
    const first = chapterOrder[0],
        line = draft[first].find((l) => l.heading === 'book');
    byId('openingLink').hidden = chapter === first || !line;
    if (!line || chapter === first) return;
    byId('openingText').textContent = line.text;
    byId('openingMarker').replaceChildren(roleAvatar(line.role));
    byId('openingMarker').title = tr('开篇书名 · ') + speakerLabel(line);
    byId('openingText').onclick = byId('openingMarker').onclick = () => {
        clearRoleRoute();
        showPanel('roles');
        goTo(first, draft[first].indexOf(line), true);
    };
}
// Display names never flow back into script tags, character keys or voice overrides.
function roleLabel(index) {
    return index === 0 && roleNames[index] === '旁白' ? tr('旁白') : roleNames[index];
}
function activeRoleLabels() {
    return activeRoleNames().map((name, i) => name == null ? null : roleLabel(i));
}
function speakerLabel(line) {
    return (line.specialTag || roleLabel(line.role)) + (line.tagState || '');
}
function profileDescription(description) {
    if (!description?.startsWith('共用音色 · ')) return description;
    return description.split(' · ').map((part) => tr(part)).join(' · ');
}
function activeRoleNames() {
    return roleNames.map((name, r) => (profiles[r]?.removed ? null : name));
}
function roleCounts() {
    const counts = roleNames.map(() => 0),
        present = new Set([0]);
    for (const c of roleScope === 'chapter' ? [chapter] : chapterOrder) {
        for (const l of draft[c]) {
            present.add(l.role);
            counts[l.role] += (spokenText(l.text).match(/[\p{L}\p{N}]/gu) || []).length;
        }
    }
    return { counts, present, total: counts.reduce((a, b) => a + b, 0) };
}
function roleRoute() {
    const match = location.hash.match(/^#(?:studio|editor)\/roles\/(\d+)$/);
    return match && activeRoleNames()[Number(match[1])] != null ? Number(match[1]) : null;
}
function restoreRoleRoute() {
    detailRole = roleRoute();
    parent.postMessage({ type: 'studio-hash', hash: location.hash }, location.origin);
    if (history.state?.roleScope) {
        roleScope = history.state.roleScope;
        roleQuery = history.state.roleQuery || '';
    }
    showPanel('roles');
    byId('sidebar').scrollTop = 0;
}
function openRole(r) {
    const base = '#studio',
        state = { roleScope, roleQuery };
    history.replaceState(state, '', base);
    history.pushState({ ...state, fromRoles: true }, '', base + '/roles/' + r);
    parent.postMessage({ type: 'studio-hash', hash: location.hash }, location.origin);
    detailRole = r;
    renderPanel();
    byId('sidebar').scrollTop = 0;
    byId('roleBack').focus({ preventScroll: true });
}
function backToRoles() {
    if (history.state?.fromRoles) {
        history.back();
        return;
    }
    history.replaceState({ roleScope, roleQuery }, '', '#studio');
    restoreRoleRoute();
}
function clearRoleRoute() {
    detailRole = null;
    if (roleRoute() !== null) {
        history.replaceState({ roleScope, roleQuery }, '', '#studio');
        parent.postMessage({ type: 'studio-hash', hash: location.hash }, location.origin);
    }
}
window.addEventListener('popstate', () => {
    if (location.hash.endsWith('/book')) return leaveProject('/book/' + projectId);
    if (!hasDraft) return;
    if (screenName !== 'studio') openStudio();
    if (!restoreTool()) restoreRoleRoute();
});
function setSpeaker(line, r) {
    line.role = r;
    delete line.defaultRole;
    delete line.specialTag;
    if (!deliveryCue(line.tagState)) delete line.tagState;
    delete line.voice;
    if (line.overrides) delete line.overrides.voice;
    Object.assign(line, deliveryFor(r));
}
function rawRoleTarget() {
    const field = byId('sourceText'),
        prefix = field.value.slice(0, field.selectionStart),
        at = prefix.lastIndexOf('\n') + 1;
    const before = field.value.slice(0, at).split('\n');
    if (before.some((s) => s.trimStart().startsWith(fence))) return null;
    const names = new Set(activeRoleNames());
    const row = parseScriptRow(field.value.slice(at).split('\n')[0], names);
    if (!row) return null;
    return { index: before.filter((s) => parseScriptRow(s, names)).length, bodyStart: at + row.bodyStart };
}
function assignRole(r) {
    const raw = markdownMode ? rawRoleTarget() : null;
    if (markdownMode && (!raw || rawDirty)) {
        sayStatus(tr('请把光标放在已应用的正文行中'));
        return;
    }
    const i = raw ? raw.index : selected,
        lines = currentLines(),
        line = lines[i];
    const targets = selectedRoleClips.size ? lines.filter((l) => selectedRoleClips.has(l.id)) : [line];
    const unlocked = targets.filter((l) => !l.locked),
        changed = unlocked.filter((l) => l.role !== r || l.specialTag);
    if (!changed.length) {
        sayStatus(unlocked.length ? tr('所选段落已使用该角色') : tr('所选段落已锁定'));
        return;
    }
    const field = markdownMode ? byId('sourceText') : scriptBox;
    const focused = document.activeElement === field;
    const selection = markdownMode ? null : readSelection(scriptBox);
    const from = field.selectionStart, to = field.selectionEnd;
    const oldTag = raw ? scriptTag(line) : '';
    selected = i;
    editSettings(() => {
        for (const item of changed) setSpeaker(item, r);
        cast = lines[i].role;
    });
    if (focused && selection) {
        restoreSelection(scriptBox, selection);
    } else if (markdownMode) {
        const delta = raw ? scriptTag(line).length - oldTag.length : 0;
        const after = byId('sourceText');
        if (focused) after.focus({ preventScroll: true });
        after.setSelectionRange(
            from + (raw && from >= raw.bodyStart ? delta : 0),
            to + (raw && to >= raw.bodyStart ? delta : 0),
        );
    } else {
        byId('panelBody')
            .querySelector('[data-assign="' + r + '"]')
            ?.focus({ preventScroll: true });
    }
    const locked = targets.length - unlocked.length;
    sayStatus(
        tr('已将 {0} 个片段分配给{1}', changed.length, roleLabel(r)) + (locked ? tr('，跳过 {0} 个锁定片段', locked) : ''),
    );
}
function addRole() {
    const body = modal(tr('添加角色')),
        name = el('input'),
        wrap = el('label', 'field');
    name.maxLength = 48;
    name.required = true;
    wrap.append(el('span', null, tr('角色名称')), name);
    body.append(wrap);
    name.oninput = () => name.setCustomValidity('');
    action(tr('取消'), closeModal);
    action(
        tr('添加'),
        () => {
            const n = name.value.trim();
            if (!n || activeRoleNames().includes(n) || ['?', '音'].includes(n) || /[@|\[\]\r\n]/.test(n)) {
                name.setCustomValidity(tr('请使用唯一且可写入剧本标签的角色名称'));
                name.reportValidity();
                return;
            }
            remember();
            const r = roleNames.length;
            roleNames.push(n);
            voices.push(defaultVoice());
            profiles.push(roleProfile());
            closeModal();
            roleScope = 'all';
            roleQuery = '';
            refreshDraft();
            openRole(r);
        },
        true,
    );
    name.focus();
}
function removeRole(r) {
    if (!r) return;
    const lines = draft.flat().filter((l) => l.role === r);
    const body = modal(tr('移除角色「{0}」？', roleLabel(r)));
    if (lines.some((l) => l.locked)) {
        body.append(el('p', null, tr('此角色有已锁定的段落，请先解锁再移除。')));
        action(tr('返回'), closeModal, true);
        return;
    }
    body.append(
        el(
            'p',
            null,
            lines.length
                ? tr('全书 {0} 个片段将改由旁白朗读。可用撤销恢复。', lines.length)
                : tr('这个角色没有片段。可用撤销恢复。'),
        ),
    );
    action(tr('取消'), closeModal);
    action(
        tr('移除角色'),
        () => {
            closeModal();
            editSettings(() => {
                for (const l of lines) setSpeaker(l, 0);
                profiles[r].removed = true;
                if (projectSettings.role === r) projectSettings.role = 0;
                selectedRoleClips.clear();
                cast = currentLines()[selected].role;
            });
            sayStatus(tr('已移除角色「{0}」', roleLabel(r)));
        },
        true,
    );
}
function roleMenu(r, anchor) {
    const menu = byId('roleMenu');
    if (menu.matches(':popover-open')) menu.hidePopover();
    menu.replaceChildren();
    anchor.setAttribute('aria-expanded', 'true');
    const matches = currentLines().filter((l) => l.role === r && !l.specialTag);
    function item(label, run, disabled = false) {
        const b = button(label, '', () => {
            menu.hidePopover();
            run();
        });
        b.setAttribute('role', 'menuitem');
        b.disabled = disabled;
        menu.append(b);
        return b;
    }
    item(
        tr('选择所有片段'),
        () => {
            if (markdownMode) setEditorMode(false);
            selectLine(currentLines().indexOf(matches[0]));
            selectedRoleClips = new Set(matches.map((l) => l.id));
            paintSelection();
            renderTrack();
            renderPanel();
            byId('script').children[selected].scrollIntoView({ block: 'nearest' });
            sayStatus(tr('已选择本章{0}的 {1} 个片段', roleLabel(r), matches.length));
        },
        !matches.length,
    ).title = tr('选择当前章节中该角色的所有片段');
    item(
        tr('设为默认'),
        () => {
            changeProject('role', r);
            sayStatus(tr('新段落默认使用') + roleLabel(r));
        },
        projectSettings.role === r,
    );
    const remove = item(tr('移除角色'), () => removeRole(r), r === 0);
    remove.className = 'remove-role';
    remove.prepend(icon('trash'));
    if (!r) remove.title = tr('旁白是全书固定角色');
    menu.ontoggle = () => anchor.setAttribute('aria-expanded', String(menu.matches(':popover-open')));
    menu.onkeydown = (e) => {
        const buttons = [...menu.querySelectorAll('button:not(:disabled)')],
            i = buttons.indexOf(document.activeElement);
        if (['ArrowDown', 'ArrowUp'].includes(e.key) && buttons.length) {
            e.preventDefault();
            buttons[(i + buttons.length + (e.key === 'ArrowDown' ? 1 : -1)) % buttons.length].focus();
        }
        if (e.key === 'Escape') {
            e.preventDefault();
            menu.hidePopover();
            anchor.focus();
        }
    };
    const rect = anchor.getBoundingClientRect();
    menu.showPopover();
    menu.style.left = Math.max(4, rect.right - menu.offsetWidth) + 'px';
    menu.style.top = Math.min(rect.bottom + 3, innerHeight - menu.offsetHeight - 5) + 'px';
    menu.querySelector('button:not(:disabled)')?.focus();
}
function currentSpeaker() {
    const index = markdownMode ? (rawDirty ? null : rawRoleTarget()?.index) : selected;
    const line = index == null ? null : currentLines()[index];
    return line && !line.specialTag ? line.role : null;
}
function syncSpeakerCheck() {
    const speaker = currentSpeaker();
    document
        .querySelectorAll('[data-assign]')
        .forEach((b) => b.setAttribute('aria-pressed', String(Number(b.dataset.assign) === speaker)));
}
byId('sourceText').addEventListener('selectionchange', syncSpeakerCheck);
function roleList(box) {
    const { counts, present, total } = roleCounts();
    const ids = roleNames
        .map((_, r) => r)
        .filter((r) => !profiles[r].removed && (roleScope === 'all' || present.has(r)))
        .sort((a, b) => (a === 0 ? -1 : b === 0 ? 1 : counts[b] - counts[a] || a - b));
    const title = el('div', 'pane-title', tr('角色'));
    const add = button('', 'icon-btn', addRole, 'plus');
    add.setAttribute('aria-label', tr('添加角色'));
    title.append(add);
    box.append(title);
    const section = el('section', 'panel-section role-section'),
        tabs = el('div', 'role-tabs');
    tabs.setAttribute('role', 'group');
    tabs.setAttribute('aria-label', tr('角色范围'));
    for (const [scope, label] of [
        ['chapter', tr('当前章节')],
        ['all', tr('全部角色')],
    ]) {
        const b = button(label, '', () => {
            roleScope = scope;
            roleQuery = '';
            renderPanel();
        });
        b.setAttribute('aria-pressed', String(roleScope === scope));
        tabs.append(b);
    }
    const search = el('input', 'role-search');
    search.type = 'search';
    search.placeholder = tr('搜索角色…');
    search.setAttribute('aria-label', tr('搜索角色'));
    search.value = roleQuery;
    const list = el('div', 'cast-rows');
    list.setAttribute('aria-label', tr('角色列表'));
    function draw() {
        list.replaceChildren();
        for (const r of ids.filter((r) =>
            roleLabel(r).toLocaleLowerCase().includes(roleQuery.trim().toLocaleLowerCase()),
        )) {
            const row = el('div', 'cast-row'),
                name = roleLabel(r);
            const assign = button('', 'cast-assign', () => assignRole(r));
            assign.dataset.assign = r;
            assign.setAttribute('aria-pressed', String(currentSpeaker() === r));
            assign.setAttribute('aria-label', tr('分配角色 ') + name);
            assign.title = tr('将所选片段分配给') + name;
            assign.onmousedown = (e) => {
                if (e.button === 0) e.preventDefault();
            };
            row.style.setProperty('--role-color', rolePalette(r)[0]);
            const body = el('span', 'cast-summary'),
                top = el('span', 'cast-name'),
                pct = total ? (100 * counts[r]) / total : 0;
            top.append(el('strong', null, roleLabel(r)));
            if (!r) top.append(el('small', 'default-role', tr('固定')));
            if (r === projectSettings.role) top.append(el('small', 'default-role', tr('默认')));
            top.append(el('small', 'share-value', Number(pct.toFixed(1)) + '%'));
            const meter = el('span', 'share-meter'),
                fill = el('i');
            fill.style.width = pct + '%';
            meter.append(fill);
            meter.setAttribute('role', 'meter');
            meter.setAttribute('aria-label', roleLabel(r) + tr('的发言字数占比'));
            meter.setAttribute('aria-valuemin', '0');
            meter.setAttribute('aria-valuemax', '100');
            meter.setAttribute('aria-valuenow', pct.toFixed(1));
            const tone = el('small', 'cast-tone', tr('由 {0} 配音', voiceName(voices[r])));
            assign.setAttribute('aria-description', tone.textContent + tr('，发言占比 ') + Number(pct.toFixed(1)) + '%');
            body.append(top, tone);
            assign.append(roleAvatar(r), body);
            const controls = el('div', 'cast-actions'),
                settings = button('', '', () => openRole(r), 'tune');
            settings.setAttribute('aria-label', name + tr('的角色设置'));
            settings.title = tr('角色设置');
            const more = button('', '', () => roleMenu(r, more), 'dots');
            more.setAttribute('aria-label', name + tr('的更多操作'));
            more.setAttribute('aria-haspopup', 'menu');
            more.setAttribute('aria-expanded', 'false');
            more.title = tr('更多操作');
            controls.append(settings, more);
            row.append(meter, assign, controls);
            list.append(row);
        }
        if (!list.children.length) list.append(el('p', 'remain', tr('没有匹配的角色')));
    }
    search.oninput = () => {
        roleQuery = search.value;
        draw();
    };
    section.append(tabs);
    section.append(search);
    if (selectedRoleClips.size) {
        const selection = el('div', 'cast-selection', tr('本章已选 ') + selectedRoleClips.size + tr(' 个片段'));
        selection.append(button(tr('取消选择'), '', () => selectLine(selected, false)));
        section.append(selection);
    }
    section.append(
        list,
        el('small', 'share-caption', roleScope === 'all' ? tr('发言占比按全书台词字数统计') : tr('发言占比按本章台词字数统计')),
    );
    box.append(section);
    draw();
}
function roleDetail(box, r) {
    const p = profiles[r],
        title = el('nav', 'pane-title role-crumb'),
        back = button(tr('角色'), '', backToRoles),
        current = el('span', null, roleLabel(r));
    back.id = 'roleBack';
    title.setAttribute('aria-label', tr('角色配置导航'));
    current.setAttribute('aria-current', 'page');
    title.append(back, icon('right'), current);
    box.append(title);
    const form = el('form', 'role-form');
    form.setAttribute('aria-label', tr('角色配置'));
    function field(label, control) {
        const item = el('label', 'role-field');
        item.append(el('span', null, label), control);
        form.append(item);
    }
    const name = el('input');
    name.value = roleLabel(r);
    name.required = true;
    name.maxLength = 48;
    name.readOnly = r === 0;
    const identity = el('div', 'role-identity');
    const picture = avatarPicker(r, (avatar) => {
        remember();
        profiles[r].avatar = avatar;
        renderLines();
        checkpoint();
    });
    field(tr('名称'), name);
    identity.append(picture, name.parentElement);
    form.append(identity);
    const traits = roleAttributes(r);
    const speed = roleChoice('speed', tr('语速'), speedChoices, p.speed);
    traits.append(speed);
    form.append(traits);
    if (!r) name.title = tr('旁白是全书固定角色');
    const desc = el('textarea');
    desc.setAttribute('aria-label', tr('描述'));
    desc.rows = 2;
    desc.maxLength = 500;
    desc.value = profileDescription(p.description);
    field(tr('描述'), desc);
    if (projectSettings.model >= 2) desc.placeholder = tr('描述角色特点，供选角参考');
    const suggest = button('', 'suggest-voice', () => pickVoice(true), 'spark');
    suggest.type = 'button';
    suggest.title = tr('按描述推荐音色');
    suggest.setAttribute('aria-label', suggest.title);
    desc.parentElement.append(suggest);
    let voice = voices[r];
    const voiceGroup = el('section', 'role-field'),
        voiceBox = el('div', 'voice-group');
    const card = button('', 'voice-choice', () => pickVoice(false)),
        face = el('i', 'voice-face'),
        stamp = el('span', 'voice-stamp'),
        chosen = el('strong');
    card.type = 'button';
    card.setAttribute('aria-label', tr('选择角色音色'));
    card.setAttribute('aria-haspopup', 'dialog');
    stamp.append(chosen, el('small', null, tr('当前选中的音色')));
    card.append(face, stamp, icon('right'));
    function updateVoice() {
        chosen.textContent = voiceName(voice);
        face.dataset.voice = voice;
        face.style.setProperty('--voice-hue', (voice * 137) % 360 + 'deg');
    }
    updateVoice();
    const remix = button(tr('创建新音色或重混现有音色'), 'voice-remix', null, 'spark');
    remix.disabled = true;
    remix.title = tr('需要连接音色服务');
    const sample = button(tr('试听'), 'audition-role', () => audition(voice, sample), 'play');
    sample.type = 'button';
    sample.setAttribute('aria-label', tr('试听当前角色'));
    sample.setAttribute('aria-pressed', 'false');
    const sampleRow = el('div', 'role-sample');
    sampleRow.append(card, sample);
    voiceBox.append(sampleRow, remix);
    voiceGroup.append(el('h3', null, tr('音色')), voiceBox);
    form.append(el('h2', 'role-edit-heading', tr('编辑语音')), voiceGroup);
    if (projectSettings.model >= 2) form.append(promptField('role', { role: r }));
    const volWrap = el('div', 'role-field'),
        pair = el('div', 'range-pair'),
        volBox = el('span', 'volume-box'),
        number = el('input');
    function slider(label, value, max) {
        const control = el('input', 'role-slider');
        control.type = 'range';
        control.min = 0;
        control.max = max;
        control.value = value;
        control.setAttribute('aria-label', label);
        return control;
    }
    function paint(control) {
        control.style.setProperty('--fill', (control.value / control.max) * 100 + '%');
    }
    const volume = slider(tr('音色音量'), Math.round(p.volume * 100), 200);
    number.type = 'number';
    number.min = 0;
    number.max = 200;
    number.value = volume.value;
    number.setAttribute('aria-label', tr('音色音量百分比'));
    volBox.append(number, el('span', null, '%'));
    pair.append(volume, volBox);
    volWrap.append(el('h3', null, tr('音色音量')), pair);
    form.append(volWrap);
    const settings = el('section', 'role-field'),
        controls = el('div', 'generation-controls');
    settings.append(el('h3', null, tr('生成设置')), controls);
    form.append(settings);
    function addSetting(label, value, low, high, disabled) {
        const group = el('div', 'setting'),
            ends = el('div', 'range-ends'),
            range = slider(label, value, 100);
        range.disabled = disabled;
        ends.append(el('span', null, low), el('span', null, high));
        group.append(el('strong', null, label), ends, range);
        if (disabled) {
            group.classList.add('unavailable');
            group.title = tr('需要使用克隆音色');
        }
        controls.append(group);
        paint(range);
        return range;
    }
    const stability = addSetting(tr('稳定性'), p.stability, tr('创意'), tr('稳健'), false);
    addSetting(tr('克隆强度'), 0, tr('低'), tr('高'), true);
    paint(volume);
    volume.oninput = () => {
        number.value = volume.value;
        paint(volume);
    };
    number.oninput = () => {
        if (number.value !== '' && number.validity.valid) {
            volume.value = number.value;
            paint(volume);
        }
    };
    number.onchange = () => {
        if (!number.value || !number.validity.valid) number.value = volume.value;
    };
    stability.oninput = () => paint(stability);
    function audition(id, control) {
        return auditionSample(control, tr('停止角色试听'), async (output) => {
            const push = output.push;
            let offset = 0;
            output.push = (block) => {
                push(shapeDelivery(block, +stability.value, offset));
                offset += block.length;
            };
            await voiceSample(id, r, output, +stability.value);
        }, +volume.value / 100, speechRate(speed.querySelector('select').value));
    }
    function pickVoice(suggested) {
        const body = modal(suggested ? tr('按描述选择音色') : tr('选择角色音色')),
            ordered = voiceLabels().flatMap((label, i) => label ? [i] : []);
        const edge = projectSettings.model === 0;
        if (edge) {
            const summary = el('div', 'voice-language', voiceLanguage.label + ' · ' + ordered.length + tr(' 个音色'));
            summary.append(el('span', null, 'Edge TTS'));
            body.append(summary);
            ordered.sort((a, b) => voiceOptions[a].locale.localeCompare(voiceOptions[b].locale));
        }
        if (suggested) {
            const best = defaultVoice(profiles[r].gender === '女' || /女|姑娘|少女/.test(desc.value) ? '女' : '男',
                profiles[r].age_group === '老年' || /老人|老者|低沉/.test(desc.value));
            if (ordered.includes(best)) ordered.unshift(...ordered.splice(ordered.indexOf(best), 1));
        }
        let previous;
        for (const id of ordered) {
            const option = voiceOptions[id];
            if (edge && previous !== option.locale) {
                previous = option.locale;
                body.append(el('h3', 'voice-locale', localeLabel(previous)));
            }
            const item = el('div', 'picker-row'),
                orb = el('span', 'voice-face');
            orb.dataset.voice = id;
            orb.style.setProperty('--voice-hue', (id * 137) % 360 + 'deg');
            item.title = option[engines[projectSettings.model]];
            const pick = button('', 'choose-voice', async () => {
                voice = id;
                await commit();
                updateVoice();
                closeModal();
                card.focus();
            });
            pick.setAttribute('aria-pressed', String(id === voice));
            pick.append(orb, el('span', null, voiceName(id)));
            if (id === voice) pick.append(icon('check'));
            const listen = button('', 'icon-btn', () => audition(id, listen), 'play');
            listen.setAttribute('aria-label', tr('试听') + (locale === 'zh-CN' ? '' : ' ') + voiceName(id));
            listen.dataset.sample = voiceName(id);
            item.append(pick, listen);
            body.append(item);
        }
        if (!ordered.length) body.append(el('p', null, tr('此语言暂无可选音色。')));
    }
    function commit() {
        const n = r === 0 ? '旁白' : name.value.trim();
        if (
            !n ||
            activeRoleNames().some((x, i) => i !== r && x === n) ||
            ['?', '音'].includes(n) ||
            /[@|\[\]\r\n]/.test(n)
        ) {
            name.setCustomValidity(tr('请使用唯一且可写入剧本标签的角色名称'));
            name.reportValidity();
            return;
        }
        const updated = {
            ...profiles[r],
            ...Object.fromEntries(Array.from(traits.querySelectorAll('select'), (s) => [s.name, s.value])),
            description: desc.value === profileDescription(p.description) ? p.description : desc.value.trim(),
            volume: Number(volume.value) / 100,
            stability: Number(stability.value),
        };
        const voiceChanged = voice !== voices[r],
            changedDelivery = profiles[r].stability !== updated.stability || profiles[r].volume !== updated.volume;
        if (n === roleNames[r] && !voiceChanged && Object.keys(updated).every((k) => updated[k] === profiles[r][k]))
            return;
        remember();
        roleNames[r] = n;
        current.textContent = roleLabel(r);
        profiles[r] = updated;
        picture.firstElementChild.replaceWith(roleAvatar(r));
        voices[r] = voice;
        if (voiceChanged || changedDelivery)
            for (const l of draft.flat())
                if (l.role === r && !l.locked) {
                    if (voiceChanged && !l.overrides?.voice) delete l.voice;
                    Object.assign(l, deliveryFor(r));
                }
        updateHeader();
        renderChapters();
        renderLines();
        renderTrack();
        syncSource();
        return flushDraft().catch((e) => sayStatus(e.message));
    }
    name.oninput = () => name.setCustomValidity('');
    form.onchange = commit;
    form.onsubmit = (e) => {
        e.preventDefault();
        commit();
    };
    box.append(form);
}
function editSettings(change) {
    remember();
    change();
    refreshDraft();
    renderLines();
}
function changeProject(key, value) {
    if (projectSettings[key] === value) return;
    editSettings(() => {
        const previous = projectSettings[key];
        projectSettings[key] = value;
        if (key === 'role') return;
        if (key === 'model') {
            voices = voices.map((id, i) => {
                const profile = profiles[i];
                const prior = voiceOptions[id]?.[engines[previous]];
                if (prior) (profile.voicesByEngine ??= {})[engines[previous]] = prior;
                const engine = engines[value];
                const wanted = profile.voicesByEngine?.[engine] || baseCharacters[i]?.voice_overrides?.[engine];
                const saved = wanted ? voiceOptions.findIndex((v) => v[engine] === wanted && matchesVoice(v, value, voiceLanguage.code)) : -1;
                if (saved >= 0) return saved;
                return voiceOptions[id] && matchesVoice(voiceOptions[id], value, voiceLanguage.code)
                    ? id : defaultVoice(profile.gender, i !== 0, value, i);
            });
        }
        for (const line of draft.flat()) {
            if (line.locked || line.overrides?.[key]) continue;
            if ((line[key] ?? initialSettings[key]) === previous) line[key] = value;
        }
    });
}
function settingsSelect(title, options, value, change, id) {
    const wrap = el('label', 'studio-select'),
        select = el('select');
    options.forEach((name, i) => {
        if (name != null) select.add(new Option(name, i));
    });
    if (id) select.id = id;
    select.value = value;
    select.setAttribute('aria-label', title);
    select.onchange = () => change(Number(select.value));
    wrap.append(el('span', null, title), select);
    return wrap;
}
function settingsSwitch(title, checked, change) {
    const label = el('label', 'studio-switch'),
        input = el('input');
    input.type = 'checkbox';
    input.checked = checked;
    input.onchange = () => change(input.checked);
    label.append(input, el('span', null, title));
    return label;
}
function playbackSettings(host, settings, change) {
    const group = el('section', 'settings-group');
    group.append(el('h3', null, tr('播放')));
    for (const [key, title, max, unit] of [
        ['volume', tr('音量'), 200, '%'],
        ['fadeIn', tr('淡入'), 10, 's'],
        ['fadeOut', tr('淡出'), 10, 's'],
    ]) {
        const factor = key === 'volume' ? 100 : 1,
            row = el('div', 'play-setting'),
            meter = el('input', 'role-slider'),
            num = el('input'),
            valueBox = el('label', 'setting-value');
        const value = (settings[key] ?? initialSettings[key]) * factor;
        function paint(v) {
            meter.value = v;
            num.value = Number(Number(v).toFixed(2));
            meter.style.setProperty('--fill', (100 * v) / max + '%');
        }
        meter.type = 'range';
        num.type = 'number';
        meter.min = num.min = 0;
        meter.max = num.max = max;
        meter.step = num.step = key === 'volume' ? '1' : '0.1';
        meter.setAttribute('aria-label', title);
        num.setAttribute('aria-label', title + tr('数值'));
        paint(value);
        meter.oninput = () => paint(meter.value);
        meter.onchange = () => change(key, Number(meter.value) / factor);
        num.onchange = () => {
            if (num.value !== '' && num.reportValidity()) change(key, Number(num.value) / factor);
            else paint(value);
        };
        const glyph =
            key === 'volume'
                ? button('', 'gain-button', () => change(key, value === 0 ? 1 : 0), value === 0 ? 'mute' : 'speaker')
                : el('span', 'fade-glyph', key === 'fadeIn' ? '▂▄▆' : '▆▄▂');
        if (key === 'volume') glyph.setAttribute('aria-label', value === 0 ? tr('取消静音') : tr('静音'));
        valueBox.append(num, el('span', null, unit));
        row.append(el('span', null, title), glyph, meter, valueBox);
        group.append(row);
    }
    host.append(group);
}
function promptField(scope, { role, line, castChange } = {}) {
    const field = el('div', 'prompt-field');
    const label = tr('朗读提示词（Prompt）');
    const input = el('textarea');
    input.dataset.promptScope = scope;
    input.id = 'prompt-' + scope;
    input.setAttribute('aria-label', label);
    input.setAttribute('aria-describedby', input.id + '-source');
    input.rows = 3;
    input.maxLength = 500;
    const owner = () => line ?? (role == null ? projectSettings : profiles[role]);
    input.value = owner().prompt || '';
    const caption = el('label', null, label);
    caption.htmlFor = input.id;
    const source = el('span');
    source.id = input.id + '-source';
    source.setAttribute('role', 'status');
    const count = el('span', 'prompt-count');
    const foot = el('div', 'prompt-footer');
    foot.append(source, count);
    const state = deliveryCue(line?.tagState);
    const character = line && profiles[line.role]?.prompt?.trim();
    const project = scope !== 'project' && projectSettings.prompt?.trim();
    const inherited = state ? tr('使用识别语气') : character ? tr('沿用角色提示词') :
        project ? tr('沿用项目提示词') : tr('使用模型默认语气');
    const own = line ? tr('仅此段落') : role == null ? tr('全书默认') : tr('此角色的默认语气');
    // The generated instruction stays identical across UI languages.
    const cueLabel = state && locale !== 'zh-CN'
        ? (state === '低语' ? tr('请压低声音，像在耳语。') : tr('请用{0}的语气朗读。', tr(state)))
        : cuePrompt(state);
    input.placeholder = cueLabel || character || project || tr('例如，放慢语速，轻声讲述。');
    field.append(caption);
    if (state) {
        const cue = el('div', 'prompt-emotion');
        const remove = button(tr('移除语气'), '', () => {
            editSettings(() => { delete line.tagState; });
            byId(input.id)?.focus();
        });
        remove.type = 'button';
        cue.append(el('span', null, tr('识别语气 · {0}', tr(state))), remove);
        field.append(cue);
    }
    const update = () => {
        const text = input.value.trim() ? own : inherited;
        if (source.textContent !== text) source.textContent = text;
        count.textContent = input.value.length + ' / ' + input.maxLength;
    };
    // Never rebuild the sidebar while typing, including during IME composition.
    let remembered = false;
    input.onfocus = () => { remembered = false; };
    input.oninput = () => {
        stopAudio(false);
        if (castChange) castChange('prompt', input.value);
        else {
            if (!remembered) remember();
            remembered = true;
            owner().prompt = input.value;
            byId('saveStatus').textContent = tr('未保存');
            checkpoint();
            renderEditorStatus();
        }
        update();
    };
    input.onchange = (e) => {
        e.stopPropagation();
        if (!castChange) {
            renderChapters();
            renderTrack();
        }
    };
    update();
    field.append(input, foot);
    return field;
}
function projectPanel(box) {
    box.append(el('div', 'pane-title', tr('项目设置')));
    const body = el('div', 'inspector-body');
    box.append(body);
    playbackSettings(body, projectSettings, changeProject);
    body.append(
        settingsSelect(tr('默认段落类型'), paragraphKinds, projectSettings.kind, (v) => changeProject('kind', v)),
        settingsSelect(tr('新段落默认角色'), activeRoleLabels(), projectSettings.role, (v) => changeProject('role', v)),
        settingsSelect(tr('项目语音模型'), modelOptions(voiceCatalog, models, projectSettings.model), projectSettings.model, (v) => {
            changeProject('model', v);
            renderPanel();
            byId('projectSpeechModel')?.focus();
        }, 'projectSpeechModel'),
        ...(projectSettings.model >= 2 ? [promptField('project')] : []),
        el(
            'p',
            'inspector-note',
            tr('项目设置用于各章。已分配的说话人和单段覆盖优先。模型选择会记入生成历史，试听使用所选语音模型。'),
        ),
    );
    if (projectSettings.model >= 2) body.append(el('p', 'inspector-note', cloudNotice(projectSettings.model)));
}
function segmentLabel(lines, index) {
    const type = lines[index].heading;
    if (type) return type === 'book' ? tr('书名') : tr('章名');
    return tr('第{0}段', lines.slice(0, index + 1).filter((l) => !l.heading).length);
}
function paragraphPanel(box) {
    const l = currentLines()[selected],
        body = el('div', 'inspector-body'),
        title = el('div', 'pane-title', tr('编辑当前段落'));
    title.append(el('span', null, segmentLabel(currentLines(), selected)));
    box.append(title, body);
    const fields = el('fieldset', 'paragraph-fields');
    fields.disabled = !!l.locked;
    body.append(fields);
    if ((l.model ?? projectSettings.model) >= 2) fields.append(promptField('paragraph', { line: l }));
    const set = (key, value) =>
        editSettings(() => {
            (l.overrides ??= {})[key] = true;
            l[key] = value;
        });
    playbackSettings(fields, l, set);
    fields.append(settingsSelect(tr('段落类型'), paragraphKinds, l.kind || 0, (v) => set('kind', v)));
    const options = [...activeRoleLabels(), tr('? · 待确认'), tr('音 · 拟声')],
        value = l.specialTag ? roleNames.length + (l.specialTag === '音' ? 1 : 0) : l.role;
    fields.append(
        settingsSelect(
            tr('说话人'),
            options,
            value,
            (v) =>
                editSettings(() => {
                    setSpeaker(l, v < roleNames.length ? v : 0);
                    if (v >= roleNames.length) l.specialTag = v === roleNames.length ? '?' : '音';
                    cast = l.role;
                }),
            'speaker',
        ),
    );
    fields.append(
        settingsSwitch(tr('覆盖音色设置'), l.voice != null, (enabled) =>
            editSettings(() => {
                if (enabled) {
                    (l.overrides ??= {}).voice = true;
                    l.voice = lineVoice(l, voices);
                } else {
                    delete l.voice;
                    if (l.overrides) delete l.overrides.voice;
                }
            }),
        ),
    );
    if (l.voice != null) fields.append(settingsSelect(tr('段落音色'), voiceLabels(l.model), lineVoice(l, voices), (v) => set('voice', v)));
    fields.append(
        el('h3', null, tr('语音模型')),
        el('div', 'model-summary', tr('项目默认 · ') + models[projectSettings.model]),
        settingsSwitch(tr('为此段落覆盖模型'), !!l.overrides?.model, (enabled) =>
            editSettings(() => {
                (l.overrides ??= {}).model = enabled;
                l.model = projectSettings.model;
            }),
        ),
    );
    if (l.overrides?.model) fields.append(settingsSelect(tr('段落语音模型'), modelOptions(voiceCatalog, models, l.model), l.model, (v) => {
        set('model', v);
        byId('paragraphSpeechModel')?.focus();
    }, 'paragraphSpeechModel'));
    if ((l.model ?? projectSettings.model) >= 2)
        fields.append(el('p', 'inspector-note', cloudNotice(l.model ?? projectSettings.model)));
    if (Object.values(l.overrides || {}).some(Boolean))
        fields.append(
            button(tr('恢复继承设置'), 'btn', () =>
                editSettings(() => {
                    for (const k of ['volume', 'fadeIn', 'fadeOut', 'kind', 'model']) l[k] = projectSettings[k];
                    delete l.prompt;
                    delete l.voice;
                    delete l.overrides;
                }),
            ),
        );
    const history = el('section', 'settings-group'),
        items = takes.get(regionId(chapter, l)) || [];
    history.append(el('h3', null, tr('生成历史')));
    if (items.length)
        history.append(button(tr('查看 {0} 次生成', items.length), 'btn wide', () => takeDialog(chapter, l), 'history'));
    else {
        const empty = el('div', 'history-empty');
        empty.append(el('strong', null, tr('未找到生成内容')), el('small', null, tr('片段尚未生成。')));
        history.append(empty);
    }
    body.append(history);
}
const toolsButton = document.querySelector('[data-panel="tools"]');
const seenKey = 'studio-tone' + storageSuffix;
let toneReview, toneTimer, toneSeen, badgeTimer;
try {
    toneSeen = localStorage.getItem(seenKey);
} catch {
    // Keep read state for this tab when persistent storage is blocked.
}
const unreadBadge = el('span', 'tone-count');
unreadBadge.setAttribute('aria-hidden', 'true');
unreadBadge.hidden = true;
toolsButton.querySelector('.glyph').append(unreadBadge);
function toneBadge() {
    const count = toneReview?.status === 'ready' && toneReview.run !== toneSeen ? toneMatches().length : 0;
    unreadBadge.hidden = !count;
    unreadBadge.textContent = count ? String(count) : '';
    toolsButton.setAttribute('aria-label', count ? tr('工具，{0} 段对白有新建议', count) : tr('工具'));
}
async function checkToneReview(restart = false) {
    clearTimeout(toneTimer);
    const previous = toneReview;
    try {
        if (restart) {
            if (rawDirty && !applySource()) { renderPanel(); return; }
            await flushDraft();
        }
        toneReview = await api(baseApi() + '/tone-review', restart ? 'POST' : 'GET');
        if (toneReview.status === 'running') toneTimer = setTimeout(checkToneReview, 2500);
    } catch (error) {
        if (restart) sayStatus(error.message);
        toneReview = { status: 'error' };
    }
    if (!restart && previous?.status === 'running' && toneReview.status === 'running') return;
    if (previous?.status === 'running' && toneReview.status === 'ready' && panel !== 'tools' && !dialog.open && toneMatches().length)
        sayStatus(tr('工具，AI 语气分析已完成'));
    toneBadge();
    if (toolPage.dataset.tool === 'tone') renderTonePage();
    if (panel === 'tools') {
        const slot = document.querySelector('#panelBody .tone-slot');
        if (slot) {
            slot.replaceChildren();
            toneTool(slot);
        }
    }
}
function toneMatches() {
    const byLine = new Map(toneReview.suggestions.map((item) => [item.id, item]));
    const matches = [];
    for (const c of chapterOrder) {
        for (const line of draft[c]) {
            const item = byLine.get(line.id);
            if (!item || line.text.length + item.tags.join('').length > 100000 || line.locked || line.heading || line.prompt || line.take || line.recording || line.cuts?.length ||
                line.text !== item.text || scriptTag(line) !== item.tag) continue;
            matches.push({ line, item, c });
        }
    }
    return matches;
}
function previewTones(body, matches) {
    const chosen = new Set(matches.map(({ line }) => line));
    const list = el('div', 'tone-list'), controls = el('div', 'tone-controls');
    let page = 0;
    const size = 50;
    const all = button('', 'btn', () => {
        if (chosen.size) chosen.clear();
        else for (const { line } of matches) chosen.add(line);
        renderPage();
    });
    const previous = button(tr('上一页'), 'btn', () => { page--; renderPage(); });
    const next = button(tr('下一页'), 'btn', () => { page++; renderPage(); });
    const position = el('span');
    position.setAttribute('aria-live', 'polite');
    controls.append(all, el('span', 'tool-note', tr('仅应用到未修改的对白，可撤销。')));
    if (matches.length > size) controls.append(previous, position, next);
    const columns = el('div', 'tone-columns');
    columns.setAttribute('aria-hidden', 'true');
    for (const heading of ['章节', '角色', '建议标签', '书中对白']) columns.append(el('span', null, tr(heading)));
    body.append(controls, columns, list);
    const apply = toolAction('', () => {
        if (conflict || generating || rawDirty) return;
        const fresh = toneMatches().filter(({ line }) => chosen.has(line));
        if (fresh.length) editSettings(() => {
            for (const { line, item } of fresh) updateLineText(line, item.tags.join('') + line.text);
        });
        backToTools();
    });
    function sync() {
        all.textContent = chosen.size ? tr('取消全选') : tr('全选');
        apply.textContent = tr('应用到 {0} 段', chosen.size);
        apply.disabled = !chosen.size || !!generating || conflict;
    }
    function renderPage() {
        list.replaceChildren();
        previous.disabled = page === 0;
        next.disabled = (page + 1) * size >= matches.length;
        position.textContent = (page + 1) + ' / ' + Math.ceil(matches.length / size);
        for (const { line, item, c } of matches.slice(page * size, (page + 1) * size)) {
            const label = el('label', 'tone-choice'), choice = el('input');
            choice.type = 'checkbox';
            choice.checked = chosen.has(line);
            choice.onchange = () => {
                if (choice.checked) chosen.add(line);
                else chosen.delete(line);
                sync();
            };
            label.append(choice, el('small', null, chapterNames[c]), el('span', 'tone-role', item.tag),
                el('strong', null, item.tags.join(' ')), el('span', 'tone-words', line.text));
            list.append(label);
        }
        list.scrollTop = 0;
        sync();
    }
    renderPage();
}
function toneSummary(count) {
    switch (toneReview?.status) {
        case 'ready': return count ? tr('全书有 {0} 段可优化', count) : tr('分析完成，暂无可应用的建议。');
        case 'running': return tr('正在后台分析全书，可继续编辑。');
        case 'unavailable': return tr('服务器未配置 BGE 模型。');
        case 'failed':
        case 'error': return tr('分析暂不可用，原剧本不受影响。');
        default: return tr('分析全书对白的语气');
    }
}
function markToneRead() {
    if (toneReview?.status !== 'ready' || toneSeen === toneReview.run) return;
    toneSeen = toneReview.run;
    try {
        localStorage.setItem(seenKey, toneSeen);
    } catch {
        // The in-memory read marker remains valid.
    }
    toneBadge();
}
function renderTonePage() {
    markToneRead();
    const state = toneReview?.status;
    const matches = state === 'ready' ? toneMatches() : [];
    const body = byId('toolBody');
    byId('toolActions').replaceChildren();
    const summary = el('p', 'tone-summary', toneSummary(matches.length));
    summary.setAttribute('role', 'status');
    body.replaceChildren();
    if (!matches.length) body.append(summary);
    if (state && state !== 'running' && state !== 'unavailable') {
        const start = toolAction(state === 'ready' ? tr('重新分析') : tr('开始分析'), () => {
            start.disabled = true;
            checkToneReview(true);
        }, !matches.length);
    }
    if (matches.length) previewTones(body, matches);
}
function toneTool(body) {
    markToneRead();
    const count = toneReview?.status === 'ready' ? toneMatches().length : 0;
    const entry = button('', 'tone-tool', () => enterTool('tone'));
    entry.setAttribute('aria-pressed', String(toolPage.dataset.tool === 'tone'));
    entry.append(el('strong', null, tr('AI 语气优化')), el('span', 'tool-note', toneSummary(count)), icon('right'));
    body.append(entry);
}

const toolPage = byId('toolPage');
const toolNames = ['text', 'denoise', 'voice', 'record'];
function toolAction(title, callback, primary = true) {
    const control = button(title, primary ? 'btn primary' : 'btn', callback);
    byId('toolActions').append(control);
    return control;
}
function enterTool(name) {
    if (rawDirty && !applySource()) return;
    const target = name === 'tone' ? name : name + '/' + currentLines()[selected].id;
    if (toolPage.dataset.tool === name) {
        byId('toolTitle').focus();
        return;
    }
    if (toolPage.hidden) history.pushState({ fromTools: true }, '', '#studio/tools/' + target);
    else history.replaceState(history.state, '', '#studio/tools/' + target);
    restoreTool();
}
function backToTools() {
    if (history.state?.fromTools) return history.back();
    history.replaceState(null, '', '#studio');
    restoreTool();
}
byId('toolBack').onclick = backToTools;
function clearTool(keepRoute = false) {
    if (toolPage.hidden) return;
    stopAudio();
    toolPage.dispatchEvent(new Event('leave'));
    toolPage.hidden = true;
    delete toolPage.dataset.tool;
    byId('toolBody').replaceChildren();
    byId('toolActions').replaceChildren();
    if (!keepRoute && location.hash.startsWith('#studio/tools/')) {
        history.replaceState(null, '', '#studio');
        parent.postMessage({ type: 'studio-hash', hash: location.hash }, location.origin);
    }
}
function restoreTool() {
    const previous = toolPage.dataset.tool;
    const [, name, id] = location.hash.match(/^#studio\/tools\/(tone|text|denoise|voice|record)(?:\/([a-z0-9]+))?$/) || [];
    if (!name && !previous) return false;
    clearTool(!!name);
    studioView('editor');
    const index = toolNames.indexOf(name);
    const c = id && chapterOrder.find(k => draft[k].some(row => row.id === id));
    const line = c != null && draft[c].find(row => row.id === id);
    const valid = name === 'tone' || (index >= 0 && line && !line.locked);
    if (name && !valid) history.replaceState(null, '', '#studio');
    parent.postMessage({ type: 'studio-hash', hash: location.hash }, location.origin);
    if (!valid) {
        showPanel('tools');
        const trigger = previous === 'tone' ? document.querySelector('.tone-tool') :
            document.querySelectorAll('.tools-list .tool-row')[toolNames.indexOf(previous)];
        (trigger || toolsButton).focus();
        return true;
    }
    stopAudio();
    if (line && line !== currentLines()[selected]) goTo(c, draft[c].indexOf(line));
    toolPage.dataset.tool = name;
    toolPage.hidden = false;
    showPanel('tools');
    byId('toolTitle').textContent = name === 'tone' ? tr('AI 语气优化') : studioTools[index][0];
    if (name === 'tone') renderTonePage();
    else openTool(index, line);
    byId('toolTitle').focus();
    return true;
}

const studioTools = [
    [tr('优化文本'), tr('整理标点与空格，校对朗读文本'), 'tools', '#e76e24'],
    [tr('去除背景音'), tr('试听并减弱录音中的低频噪声'), 'sound', '#9255d5'],
    [tr('使用变声器'), tr('用不同音色试读当前段落'), 'cast', '#4679d3'],
    [tr('用你的音色直接说话'), tr('录制或导入自己的朗读'), 'mic', '#339868'],
];
function toolsPanel(box) {
    box.append(el('div', 'pane-title', tr('工具')));
    const body = el('div', 'inspector-body'),
        list = el('div', 'tools-list');
    const l = currentLines()[selected];
    const slot = el('div', 'tone-slot');
    slot.setAttribute('aria-live', 'polite');
    body.append(slot);
    toneTool(slot);
    body.append(el('small', 'tool-note', segmentLabel(currentLines(), selected) + ' · ' + speakerLabel(l)), list);
    studioTools.forEach(([title, desc, symbol, color], i) => {
        const item = button('', 'tool-row', () => enterTool(toolNames[i])),
            badge = el('span', 'tool-icon'),
            label = el('span', 'tool-copy');
        badge.style.setProperty('--tool-color', color);
        badge.append(icon(symbol));
        label.append(el('strong', null, title), el('small', null, desc));
        item.append(badge, label);
        item.setAttribute('aria-pressed', String(toolPage.dataset.tool === toolNames[i]));
        item.disabled = !!l.locked;
        if (l.locked) item.title = tr('先解锁当前段落');
        list.append(item);
    });
    box.append(body);
}
function openTool(i, l) {
    const body = byId('toolBody'),
        c = chapter;
    const context = el('p', 'tool-note', segmentLabel(currentLines(), selected) + ' · ' + speakerLabel(l));
    body.append(context, el('blockquote', 'tool-original', l.text));
    function apply(label, change) {
        return toolAction(
            label,
            () => {
                editSettings(change);
                backToTools();
            },
            true,
        );
    }
    function listen(label, getLine) {
        return button(label, 'btn', () => {
            previewLine(getLine(), voices, c).catch((error) => sayStatus(error.message));
        }, 'play');
    }
    if (i === 0) {
        const text = el('textarea', 'tool-text');
        text.setAttribute('aria-label', tr('优化后的文本'));
        text.value = l.text
            .trim()
            .replace(/[ \t]+/g, ' ')
            .replace(/ *([，。！？；：、]) */g, '$1');
        body.append(el('p', 'remain', tr('已在本地整理标点与空格，可继续修改。')), text);
        const save = apply(tr('应用到段落'), () => updateLineText(l, text.value.trim()));
        text.oninput = () => (save.disabled = !text.value.trim());
        save.disabled = !text.value.trim();
        return;
    }
    if (i === 1) {
        body.append(
            el('p', 'remain', tr('离线预览可减弱低频杂音。人声分离需要在线模型。')),
            listen(tr('试听原音'), () => ({ ...l, clean: false })),
            listen(tr('试听处理后'), () => ({ ...l, clean: true })),
        );
        apply(l.clean ? tr('恢复原音') : tr('应用降噪'), () => {
            if (l.clean) delete l.clean;
            else l.clean = true;
        });
        return;
    }
    if (i === 2) {
        let voice = lineVoice(l, voices);
        const select = makeSelect(tr('目标音色'), voiceLabels(), voice, (v) => {
            stopAudio();
            voice = v;
        }, 'toolVoice');
        body.append(el('p', 'remain', tr('按本段文字试听所选音色，应用后仅覆盖本段。')), select,
            listen(tr('试听'), () => ({ ...l, recording: null, voice })));
        apply(tr('应用音色'), () => {
            delete l.recording;
            (l.overrides ??= {}).voice = true;
            l.voice = voice;
        });
        return;
    }
    recordingTool(body, l, apply);
}
function recordingTool(body, l, apply) {
    const input = el('input'),
        player = el('audio', 'export-audio'),
        status = el('p', 'tool-note');
    input.type = 'file';
    input.accept = 'audio/*';
    input.hidden = true;
    player.controls = true;
    player.hidden = true;
    let recorder,
        stream,
        file,
        url,
        active = true;
    function stopMic() {
        stream?.getTracks().forEach((track) => track.stop());
        stream = null;
    }
    function use(value) {
        if (!active) return;
        file = value;
        if (url) URL.revokeObjectURL(url);
        url = URL.createObjectURL(file);
        player.src = url;
        player.hidden = false;
        save.disabled = false;
        status.textContent = file.name;
    }
    const record = button(
        tr('开始录音'),
        'btn',
        async () => {
            if (recorder?.state === 'recording') {
                recorder.stop();
                return;
            }
            record.disabled = true;
            try {
                stream = await navigator.mediaDevices.getUserMedia({ audio: true });
                if (!active) {
                    stopMic();
                    return;
                }
                recorder = new MediaRecorder(stream);
                const chunks = [];
                recorder.ondataavailable = (e) => {
                    if (e.data.size) chunks.push(e.data);
                };
                recorder.onstop = () => {
                    stopMic();
                    if (!active) return;
                    record.textContent = tr('重新录音');
                    const type = recorder.mimeType;
                    use(new File(chunks, tr('段落录音.') + (type.includes('mp4') ? 'm4a' : 'webm'), { type }));
                };
                recorder.start();
                record.textContent = tr('停止录音');
                status.textContent = tr('录音中');
                save.disabled = true;
                player.pause();
            } catch {
                stopMic();
                status.textContent = tr('麦克风不可用，可导入本地录音。');
            } finally {
                record.disabled = false;
            }
        },
        'mic',
    );
    input.onchange = () => {
        if (input.files[0]) use(input.files[0]);
    };
    const upload = button(tr('导入录音'), 'btn', () => {
        if (recorder?.state !== 'recording') input.click();
    });
    body.append(el('p', 'remain', tr('试听后可将录音用于当前段落。')), record, upload, input, status, player);
    const save = toolAction(
        tr('使用这段录音'),
        async () => {
            save.disabled = true;
            try {
                const { key } = await importMedia(file);
                if (!active) return;
                editSettings(() => {
                    l.recording = key;
                    delete l.clean;
                });
                backToTools();
            } catch {
                status.textContent = tr('无法读取音频，请选择可播放的录音文件。');
                save.disabled = false;
            }
        },
        true,
    );
    save.disabled = true;
    if (l.recording) apply(tr('恢复文字配音'), () => delete l.recording);
    toolPage.addEventListener(
        'leave',
        () => {
            active = false;
            if (recorder?.state === 'recording') recorder.stop();
            stopMic();
            player.pause();
            if (url) URL.revokeObjectURL(url);
        },
        { once: true },
    );
}
async function auditionSample(control, stopLabel, load, level, speed) {
    const wasPlaying = control && playback?.sampleButton === control;
    stopAudio();
    if (wasPlaying) return;
    const token = playToken;
    playback = { kind: 'sample', sampleButton: control };
    if (control) {
        control.setAttribute('aria-pressed', 'true');
        control.replaceChildren(icon('stop'), control.dataset.sample ? '' : tr('停止'));
        control.setAttribute('aria-label', stopLabel);
    }
    try {
        await unlockAudio();
        if (token !== playToken) return;
        await load(previewOutput(token, speed, level));
    } catch (e) {
        if (playToken === token) {
            stopAudio();
            sayStatus(e.message);
        }
    }
}

let effectQuery = '', effectCategory = 0;
function effectsPanel(box) {
    const categories = [...new Set(effects.map((item) => item.category))];
    const count = el('span');
    count.setAttribute('role', 'status');
    const title = el('div', 'pane-title', tr('音效库'));
    title.append(count);
    const filters = el('div', 'effect-filters');
    const search = el('input');
    search.type = 'search';
    search.placeholder = tr('搜索音效');
    search.setAttribute('aria-label', search.placeholder);
    search.value = effectQuery;
    const category = makeSelect(tr('分类'), [tr('全部分类'), ...categories.map((c) => tr(c))], effectCategory, (i) => {
        effectCategory = i;
        show();
    }, 'effectCategory');
    const list = el('div', 'effect-list');
    search.oninput = () => {
        effectQuery = search.value;
        show();
    };
    filters.append(search, category);
    box.append(title, filters, list);
    function show() {
        if (playback?.sampleButton) stopAudio(false);
        list.replaceChildren();
        const query = effectQuery.trim().toLowerCase();
        const matches = effects.filter((item) =>
            (!effectCategory || item.category === categories[effectCategory - 1]) &&
            [tr(item.label), item.label, item.id].some((value) => value.toLowerCase().includes(query)));
        count.textContent = matches.length + ' / ' + effects.length;
        if (!matches.length) list.append(el('p', 'remain', tr('没有匹配的音效')));
        for (const { id, label, duration } of matches) {
            const name = tr(label);
            const load = () => decodeUrl('./effects/' + id + '.wav');
            const row = el('div', 'effect-row');
            const play = button('', 'icon-btn', () =>
                auditionSample(play, tr('停止') + ' ' + name, async (output) => {
                    output.push(await load());
                    output.finish();
                }, 0.45, 1), 'play');
            play.dataset.sample = name;
            play.setAttribute('aria-label', tr('试听') + (locale === 'zh-CN' ? '' : ' ') + name);
            play.setAttribute('aria-pressed', 'false');
            const add = button('', 'icon-btn', async () => {
                if (trackLimit()) return;
                const start = cursor;
                add.disabled = true;
                try {
                    const buffer = await load();
                    if (!add.isConnected || dialog.open) return;
                    const key = 'effect:' + id;
                    if (!mediaNames.has(key)) mediaNames.set(key, uniqueMediaName(id + '.wav'));
                    appendTrack('sfx', key, buffer, name, start);
                    byId('effect-' + id)?.focus({ preventScroll: true });
                    sayStatus(tr('已添加音效「{0}」', name));
                } catch {
                    sayStatus(tr('音频无法读取'));
                } finally {
                    add.disabled = false;
                }
            }, 'plus');
            add.id = 'effect-' + id;
            add.title = tr('在播放头添加「{0}」', name);
            add.setAttribute('aria-label', add.title);
            row.append(play, el('span', null, name), el('small', null, duration.toFixed(2) + ' s'), add);
            list.append(row);
        }
    }
    show();
}
function renderPanel() {
    if (playback?.sampleButton) stopAudio(false);
    if (byId('roleMenu').matches(':popover-open')) byId('roleMenu').hidePopover();
    const box = byId('panelBody');
    box.replaceChildren();
    if (panel === 'cover') {
        coverPanel(box);
        return;
    }
    if (panel === 'project') {
        projectPanel(box);
        return;
    }
    if (panel === 'paragraph') {
        paragraphPanel(box);
        return;
    }
    if (panel === 'tools') {
        toolsPanel(box);
        return;
    }
    if (panel === 'roles') {
        if (detailRole === null) roleList(box);
        else roleDetail(box, detailRole);
        return;
    }
    if (panel === 'sfx') return effectsPanel(box);
    const title = el('div', 'pane-title', tr('音乐库'));
    title.append(el('span', null, tr('待开发')));
    const section = el('section', 'panel-section');
    section.append(
        el(
            'p',
            'remain',
            tr('可在时间轴添加{0}，导入本地音频或使用示例素材。', tr('音乐轨')),
        ),
    );
    box.append(title, section);
}
function clipSelected(i) {
    return selectedRoleClips.size ? selectedRoleClips.has(currentLines()[i]?.id) : i === selected;
}
function paintSelection() {
    [...byId('script').children].forEach((r, i) => r.classList.toggle('selected', clipSelected(i)));
    renderEditorStatus();
}
function selectLine(i, follow = true) {
    if (toolPage.dataset.tool && toolPage.dataset.tool !== 'tone') clearTool();
    if (follow) {
        stopAudio(false);
        cursor = positions(currentLines(), voices, chapter)[i].start;
    }
    selectedRoleClips.clear();
    selected = i;
    cast = currentLines()[i].role;
    caret = 0;
    selectionEnd = 0;
    paintSelection();
    renderPanel();
    renderTrack();
}
function updateLineText(line, newText) {
    const old = line.text,
        marks = line.breaks || [];
    let p = 0,
        s = 0;
    while (p < old.length && p < newText.length && old[p] === newText[p]) p++;
    while (s < old.length - p && s < newText.length - p && old[old.length - 1 - s] === newText[newText.length - 1 - s])
        s++;
    line.breaks = marks
        .filter((b) => b.at <= p || b.at >= old.length - s)
        .map((b) => ({ ...b, at: b.at <= p ? b.at : b.at + newText.length - old.length }));
    delete line.cuts;
    delete line.recording;
    delete line.take;
    line.text = newText;
}
const scriptBox = byId('script');
let typingLine = null;
function editVoiceTag(anchor, index, target, literal = false) {
    const line = currentLines()[index];
    if (!line || line.locked) return;
    if (selected !== index || selectedRoleClips.size) selectLine(index, false);
    const start = target?.start ?? caret;
    const rect = literal ? document.getSelection().getRangeAt(0).getBoundingClientRect() : anchor.getBoundingClientRect();
    showTagPicker({
        anchor, rect, current: target?.tag, literal,
        engine: engines[line.model ?? projectSettings.model],
        cancel: () => focusLine(index, start),
        apply(token) {
            if (currentLines()[index] !== line || line.locked) return;
            let offset = start;
            editSettings(() => {
                if (target?.inferred) delete line.tagState;
                if (target?.inferred && deliveryCue('@' + token.slice(1, -1))) {
                    line.tagState = '@' + token.slice(1, -1);
                } else {
                    updateLineText(line, line.text.slice(0, start) + token + line.text.slice(target?.end ?? start));
                    offset += token.length;
                }
                delete line.take;
            });
            focusLine(index, offset);
        },
    });
}
const insertTag = byId('insertTag');
insertTag.onpointerdown = selectionChanged;
insertTag.onclick = () => editVoiceTag(insertTag, selected);
function voiceChip(index, item) {
    const node = button(item.token, 'voice-tag', () => editVoiceTag(node, index, item));
    node.contentEditable = 'false';
    node.disabled = !!currentLines()[index].locked;
    node.dataset.kind = item.tag.kind;
    if (!item.inferred && !node.disabled) {
        node.draggable = true;
        node.dataset.start = String(item.start);
    }
    if ((currentLines()[index].model ?? projectSettings.model) < 2) node.classList.add('skipped');
    node.title = tr('编辑语音标签 {0}', item.token);
    node.setAttribute('aria-label', node.title);
    node.setAttribute('aria-haspopup', 'dialog');
    node.setAttribute('aria-controls', 'voiceTagMenu');
    node.setAttribute('aria-expanded', 'false');
    return node;
}
function paintVoiceText(field, index, text) {
    field.replaceChildren();
    let pos = 0;
    for (const item of inlineTags(text)) {
        if (pos < item.start) field.append(text.slice(pos, item.start));
        field.append(voiceChip(index, item));
        pos = item.end;
    }
    if (pos < text.length) field.append(text.slice(pos));
    if (!text) field.append(el('br'));
}
function selectionChanged() {
    if (markdownMode || screenName !== 'studio' || document.activeElement !== scriptBox) return;
    const range = readSelection(scriptBox);
    if (!range) return;
    const { start, end } = range, lines = currentLines();
    if (!lines[start.index] || !lines[end.index]) return;
    const multiple = end.index !== start.index;
    if (start.index !== selected || (!multiple && selectedRoleClips.size)) {
        selectLine(start.index);
        if (lines[selected].heading && panel !== 'paragraph') {
            clearRoleRoute();
            showPanel('roles');
        } else if (panel !== 'paragraph' && !(panel === 'roles' && detailRole === null)) showPanel('paragraph');
    }
    caret = start.offset;
    selectionEnd = multiple ? caret : end.offset;
    if (multiple) {
        const ids = lines.slice(start.index, end.index + 1).map((line) => line.id);
        if (ids.length !== selectedRoleClips.size || ids.some((id) => !selectedRoleClips.has(id))) {
            selectedRoleClips = new Set(ids);
            paintSelection();
            if (panel === 'roles' && detailRole === null) renderPanel();
            renderTrack();
        }
    } else renderEditorStatus();
}
document.addEventListener('selectionchange', selectionChanged);
scriptBox.onblur = () => { typingLine = null; };
scriptBox.onpointerdown = () => { typingLine = null; };
// Only an explicit speech cue can move, and only within its own paragraph.
// Native text drags remain disabled so multi-paragraph ranges stay intact.
let movingTag = null;
scriptBox.ondragstart = (event) => {
    movingTag = event.target.closest?.('.voice-tag[draggable=true]');
    if (!movingTag) return event.preventDefault();
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', movingTag.textContent);
};
scriptBox.ondragend = () => { movingTag = null; };
scriptBox.ondragover = (event) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = movingTag?.parentElement?.contains(event.target) ? 'move' : 'none';
};
scriptBox.ondrop = (event) => {
    event.preventDefault();
    const field = movingTag?.parentElement;
    if (!field?.contains(event.target) || event.target.closest('.voice-tag')) return;
    const point = document.caretPositionFromPoint?.(event.clientX, event.clientY);
    const fallback = !point && document.caretRangeFromPoint?.(event.clientX, event.clientY);
    const node = point?.offsetNode ?? fallback?.startContainer;
    if (!node || !field.contains(node)) return;
    const prefix = document.createRange();
    prefix.selectNodeContents(field);
    prefix.setEnd(node, point?.offset ?? fallback.startOffset);
    const at = prefix.toString().length;
    const index = Number(field.closest('.line').dataset.index);
    const line = currentLines()[index];
    const token = movingTag.textContent, start = Number(movingTag.dataset.start), end = start + token.length;
    if (line.locked || (at >= start && at <= end)) return;
    const offset = at > end ? at - token.length : at;
    selectLine(index, false);
    editSettings(() => {
        updateLineText(line, line.text.slice(0, start) + line.text.slice(end));
        updateLineText(line, line.text.slice(0, offset) + token + line.text.slice(offset));
    });
    movingTag = null;
    focusLine(index, offset + token.length);
};
function replaceScriptRange({ start, end }, value, join = false) {
    const lines = currentLines(), first = lines[start.index], last = lines[end.index];
    const affected = lines.slice(start.index, end.index + 1);
    if (affected.some((line) => line.locked)) return sayStatus(tr('选区包含锁定段落，解锁后再修改。'));
    if (first !== last && affected.some((line) => line.heading)) return sayStatus(tr('书名和章名请单独编辑。'));
    const parts = value.replace(/\r\n?/g, '\n').split('\n');
    const left = first.text.slice(0, start.offset);
    const right = last.text.slice(end.offset);
    const head = (first.breaks || []).filter((b) => b.at <= start.offset);
    const tail = (last.breaks || []).filter((b) => b.at > end.offset);
    remember();
    typingLine = null;
    const rows = parts.map((part, i) => {
        if (i === 0) return first;
        if (i === parts.length - 1 && last !== first) return last;
        const defaultRole = !right || !!first.heading;
        const role = defaultRole ? projectSettings.role : first.role;
        const row = {
            id: crypto.randomUUID().replaceAll('-', ''), role, defaultRole,
            ...paragraphDefaults(), ...deliveryFor(role),
        };
        if (!defaultRole && first.specialTag) row.specialTag = first.specialTag;
        if (!defaultRole && first.tagState) row.tagState = first.tagState;
        if (!defaultRole && first.prompt) row.prompt = first.prompt;
        return row;
    });
    const offset = (parts.length === 1 ? left.length : 0) + parts.at(-1).length;
    rows.forEach((row, i) => {
        row.text = (i === 0 ? left : '') + parts[i] + (i === parts.length - 1 ? right : '');
        row.breaks = i === 0 ? head : [];
        delete row.recording;
        delete row.cuts;
        delete row.take;
    });
    if (join && last.gap) first.breaks.push({ at: left.length, seconds: last.gap });
    rows.at(-1).breaks.push(...tail.map((b) => ({ ...b, at: offset + b.at - end.offset })));
    lines.splice(start.index, affected.length, ...rows);
    selected = start.index + rows.length - 1;
    cast = lines[selected].role;
    selectedRoleClips.clear();
    caret = selectionEnd = offset;
    refreshDraft();
    renderLines();
    focusLine(selected, offset);
}
function transferText(event) {
    const range = readSelection(scriptBox);
    if (!range || document.getSelection().isCollapsed) return;
    event.preventDefault();
    event.clipboardData.setData('text/plain', selectedText(currentLines(), range));
    if (event.type === 'cut') replaceScriptRange(range, '');
}
scriptBox.oncopy = scriptBox.oncut = transferText;
scriptBox.onpaste = (event) => {
    event.preventDefault();
    const range = readSelection(scriptBox);
    const text = event.clipboardData.getData('text/plain');
    if (range && text) replaceScriptRange(range, text);
};
scriptBox.onkeydown = (event) => {
    if (event.isComposing || event.target !== scriptBox) return;
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'a') {
        event.preventDefault();
        const lines = currentLines();
        restoreSelection(scriptBox, {
            start: { index: 0, offset: 0 },
            end: { index: lines.length - 1, offset: lines.at(-1).text.length },
        });
    }
};
scriptBox.onbeforeinput = (event) => {
    const range = readSelection(scriptBox);
    const type = event.inputType;
    if (!range || !/^(insert|delete)/.test(type)) return event.preventDefault();
    const { start, end } = range;
    const lines = currentLines(), first = lines[start.index];
    const newline = type === 'insertParagraph' || type === 'insertLineBreak';
    const deleting = type.startsWith('delete');
    if (type === 'insertText' && event.data === '[' && !event.isComposing && !first.locked &&
        start.index === end.index && start.offset === end.offset && first.text[start.offset - 1] !== '\\') {
        event.preventDefault();
        caret = start.offset;
        editVoiceTag(insertTag, start.index, null, true);
        return;
    }
    // Chromium may remove the entire .line-copy when replacing its last text node.
    const wholeLine = !event.isComposing && !start.offset && end.offset && end.offset === first.text.length;
    if (first.locked || start.index !== end.index || wholeLine || newline || event.data?.includes('\n')) {
        event.preventDefault();
        if (!event.isComposing) replaceScriptRange(range, newline ? '\n' : deleting ? '' : event.data || '');
        return;
    }
    if (deleting && start.offset === end.offset) {
        const tag = [...inlineTags(first.text)].find((item) =>
            type === 'deleteContentBackward' ? item.end === start.offset :
                type === 'deleteContentForward' && item.start === start.offset);
        if (tag) {
            event.preventDefault();
            replaceScriptRange({ start: { ...start, offset: tag.start }, end: { ...end, offset: tag.end } }, '');
            return;
        }
        if (type.endsWith('Backward') && !start.offset) {
            event.preventDefault();
            if (start.index) replaceScriptRange({
                start: { index: start.index - 1, offset: lines[start.index - 1].text.length }, end,
            }, '', true);
            return;
        }
        if (type.endsWith('Forward') && end.offset === first.text.length) {
            event.preventDefault();
            if (lines[end.index + 1]) replaceScriptRange({
                start, end: { index: end.index + 1, offset: 0 },
            }, '', true);
            return;
        }
    }
    if (typingLine !== first) {
        remember();
        typingLine = first;
    }
};
scriptBox.oninput = (event) => {
    const range = readSelection(scriptBox);
    if (!range) return;
    const { index, offset } = range.start;
    const line = currentLines()[index];
    const field = scriptBox.children[index]?.querySelector('.line-copy');
    if (!line || !field || line.locked || scriptBox.children.length !== currentLines().length) {
        renderLines();
        return;
    }
    updateLineText(line, field.textContent);
    if (!event.isComposing && (line.text.includes('[') || field.querySelector('.voice-tag'))) {
        paintVoiceText(field, index, line.text);
        restoreSelection(scriptBox, range);
    }
    if (line.heading) field.setAttribute('aria-label', line.text);
    caret = selectionEnd = offset;
    if (!event.isComposing) refreshDraft();
};
scriptBox.oncompositionend = refreshDraft;
function renderLines() {
    const box = byId('script');
    typingLine = null;
    box.replaceChildren();
    showOpeningLink();
    let dialogue = 0;
    currentLines().forEach((l, i) => {
        const heading = l.heading === 'book' ? tr('书名') : l.heading === 'chapter' ? tr('章名') : null;
        const label = heading || tr('第{0}段', ++dialogue);
        const row = el('section', 'line');
        row.dataset.index = String(i);
        row.classList.toggle('locked', !!l.locked);
        if (heading) row.dataset.heading = l.heading;
        row.classList.toggle('selected', clipSelected(i));
        row.dataset.kind = l.kind || 0;
        const [wash, ink] = rolePalette(l.specialTag ? 0 : l.role);
        row.style.setProperty('--speaker-ink', ink);
        row.style.setProperty('--speaker-wash', l.role && !l.specialTag ? wash : 'transparent');
        row.style.setProperty(
            '--speaker-active',
            l.role && !l.specialTag ? 'color-mix(in srgb,' + ink + ' 16%, ' + wash + ')' : '#e4e4e4',
        );

        const role = button('', 'marker', () => {
            selectLine(i);
            if (l.specialTag || l.locked) {
                showPanel('paragraph');
                return;
            }
            if (heading) {
                clearRoleRoute();
                showPanel('roles');
                focusLine(i);
                return;
            }
            showPanel('roles');
            openRole(l.role);
        });
        role.append(l.specialTag || roleAvatar(l.role));
        if (!l.specialTag && !profiles[l.role]?.avatar && Array.from(nameCharacters.segment(roleNames[l.role])).length > 2)
            role.firstElementChild.append('…');
        role.title = l.specialTag || l.locked ? tr('编辑当前段落') : tr('编辑角色 ') + speakerLabel(l);
        role.setAttribute('aria-label', label + tr('说话人 ') + speakerLabel(l));
        if (heading) role.title = tr('选择{0}的配音角色', heading);
        if (l.locked) role.title = tr('已锁定 · ') + speakerLabel(l);
        const gap = el('button', 'gap-handle');
        gap.append(el('span', 'gap-label'));
        gap.setAttribute('role', 'separator');
        gap.setAttribute('aria-orientation', 'horizontal');
        gap.setAttribute('aria-label', tr('{0}前的间隔', label));
        gap.setAttribute('aria-valuemin', '0');
        gap.setAttribute('aria-valuemax', String(maxGapSeconds));
        gap.setAttribute('aria-description', tr('上下拖动调整，方向键微调，Home 清零'));
        bindGap(gap, l);
        paintGap(row, gap, l.gap || 0);
        role.contentEditable = gap.contentEditable = 'false';
        const textBox = el(heading ? (l.heading === 'book' ? 'h1' : 'h2') : 'div', 'line-copy');
        textBox.setAttribute('aria-label', heading ? heading + tr('朗读文本') : label + tr('对白'));
        paintVoiceText(textBox, i, l.text);
        row.append(role, gap);
        const cue = deliveryCue(l.tagState);
        if (cue) {
            row.append(voiceChip(i, { token: '[' + cue + ']', tag: voiceTag(cue), inferred: true, start: 0, end: 0 }));
        }
        row.append(textBox);
        (l.breaks || []).forEach((br, k) => {
            const b = button(tr('停顿 ') + br.seconds + ' s', 'break-chip', () => {
                selectLine(i);
                breakDialog(k);
            });
            b.title = tr('位于第 {0} 字后', br.at);
            b.contentEditable = 'false';
            row.append(b);
        });
        box.append(row);
    });
    renderEditorStatus();
}
function renderEditorStatus() {
    const l = currentLines()[selected];
    if (!l) return;
    const done = isReady(chapter, l, voices),
        range = selectionEnd > caret;
    byId('generateLine').lastElementChild.textContent = selectedRoleClips.size
        ? tr('生成 ') + selectedRoleClips.size + tr(' 个片段')
        : range
          ? tr('生成选区')
          : done
            ? tr('重新生成')
            : tr('生成');
    byId('generateLine').disabled = selectedRoleClips.size
        ? currentLines().every((line) => !selectedRoleClips.has(line.id) || line.locked)
        : !!l.locked;
    byId('insertBreak').disabled = !!l.locked || selectedRoleClips.size > 0;
    insertTag.disabled = !!l.locked || selectedRoleClips.size > 0;
    byId('lockLine').setAttribute('aria-pressed', String(!!l.locked));
    byId('lockLine').title = l.locked ? tr('解锁段落') : tr('锁定段落');
    [...byId('script').children].forEach((r, i) => {
        const line = currentLines()[i];
        if (line) r.classList.toggle('generated', isReady(chapter, line, voices));
    });
}
function updateHeader() {
    byId('timelineGrip').setAttribute('aria-valuenow', String(byId('trackDrawer').clientHeight));
    byId('timelineGrip').setAttribute('aria-valuemax', String(Math.floor(innerHeight * 0.56)));
    byId('generate').textContent = generating ? tr('生成中…') : tr('生成版本');
    byId('chapterJump').querySelector('strong').textContent = metadata.title || bookName;
    byId('edition').textContent = tr('编辑草稿');
    syncUndo();
}
function render() {
    updateHeader();
    byId('crumbTitle').textContent = chapterNames[chapter];
    showPanel(panel);
    renderChapters();
    renderLines();
    renderTrack();
    syncSource();
}
function fieldNumber(label, value, min, max, step) {
    const wrap = el('label', 'config-row'),
        txt = el('span', null, label),
        input = el('input');
    input.type = 'number';
    input.min = min;
    if (max != null) input.max = max;
    input.step = step;
    input.value = value;
    wrap.append(txt, input);
    return { wrap, input };
}
const gapPixelsPerSecond = 16;
const maxGapSeconds = Math.floor((0xffffffff / RATE) * 1000) / 1000;
function paintGap(row, b, seconds) {
    row.style.setProperty('--gap-space', seconds * gapPixelsPerSecond + 'px');
    b.classList.toggle('has-gap', seconds > 0);
    b.firstElementChild.textContent = seconds ? tr('间隔 ') + seconds + tr('秒') : tr('拖动添加间隔');
    b.setAttribute('aria-valuenow', String(seconds));
    b.setAttribute('aria-valuetext', seconds + tr(' 秒'));
}
function bindGap(b, line) {
    let originY, original;
    const draw = () => paintGap(b.parentElement, b, line.gap || 0);
    const clamp = (value) => Math.min(maxGapSeconds, Math.max(0, Math.round(value * 10) / 10));
    b.onpointerdown = (e) => {
        if (e.button !== 0 || !e.isPrimary) return;
        e.preventDefault();
        originY = e.clientY;
        original = line.gap;
        b.setPointerCapture(e.pointerId);
    };
    b.onpointermove = (e) => {
        if (!b.hasPointerCapture(e.pointerId)) return;
        const dy = e.clientY - originY;
        if (!b.classList.contains('dragging') && Math.abs(dy) < 3) return;
        // The handle sits halfway between paragraphs, so it travels half the added space.
        const seconds = clamp((original || 0) + (dy * 2) / gapPixelsPerSecond);
        if (seconds === (line.gap || 0)) return;
        if (!b.classList.contains('dragging')) stopAudio(false);
        line.gap = seconds;
        b.classList.add('dragging');
        draw();
        renderTrack();
    };
    function finish(commit) {
        if (!b.classList.contains('dragging')) return;
        const seconds = line.gap;
        line.gap = original;
        b.classList.remove('dragging');
        if (commit && seconds !== (original || 0)) {
            remember();
            line.gap = seconds;
            refreshDraft();
        } else renderTrack();
        draw();
    }
    b.onpointerup = (e) => {
        if (b.hasPointerCapture(e.pointerId)) {
            finish(true);
            b.releasePointerCapture(e.pointerId);
        }
    };
    b.onlostpointercapture = () => finish(false);
    b.onkeydown = (e) => {
        const start = line.gap || 0;
        if (!['ArrowUp', 'ArrowDown', 'Home'].includes(e.key)) return;
        e.preventDefault();
        const seconds = e.key === 'Home' ? 0 : clamp(start + (e.key === 'ArrowDown' ? 0.1 : -0.1));
        if (seconds === start) return;
        remember();
        line.gap = seconds;
        draw();
        refreshDraft();
    };
}
function breakDialog(k = null) {
    const l = currentLines()[selected];
    if (l.locked) return;
    const at = k === null ? caret : l.breaks[k].at,
        body = modal(tr('段内停顿'));
    body.append(el('p', null, tr('在第 ') + at + tr(' 字后插入停顿。')));
    const n = fieldNumber(tr('停顿时长（秒）'), k === null ? 1 : l.breaks[k].seconds, 0.1, 3, 0.1);
    body.append(n.wrap);
    if (k !== null)
        action(tr('移除'), () => {
            remember();
            l.breaks.splice(k, 1);
            closeModal();
            refreshDraft();
            renderLines();
        });
    action(
        tr('应用'),
        () => {
            if (!n.input.value || !n.input.reportValidity()) return;
            remember();
            l.breaks ??= [];
            const br = { at, seconds: Number(n.input.value) };
            if (k === null) l.breaks.push(br);
            else l.breaks[k] = br;
            closeModal();
            refreshDraft();
            renderLines();
        },
        true,
    );
}
function downloadLink(name, blob) {
    const a = el('a', 'btn download', tr('下载 ') + name.split('.').pop().toUpperCase());
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.addEventListener('click', () => sayStatus(tr('已请求下载 ') + name));
    return a;
}
async function previewLine(line, vm, c, level = 1) {
    stopAudio();
    const token = playToken;
    playback = { kind: 'take' };
    try {
        await unlockAudio();
        if (token !== playToken) return;
        const output = previewOutput(token, 1, level);
        const buffer = await spoken(line, vm, c, output);
        if (token !== playToken) return;
        output.finish();
        return buffer;
    } catch (error) {
        if (token !== playToken) return;
        stopAudio();
        throw error;
    }
}
async function listenBuffer(buffer) {
    stopAudio();
    const token = playToken;
    playback = { kind: 'take' };
    try {
        await unlockAudio();
        if (token !== playToken) return;
        const output = previewOutput(token);
        output.push(buffer);
        output.finish();
    } catch (error) {
        if (token === playToken) {
            stopAudio();
            sayStatus(error.message);
        }
    }
}
function takeDialog(c, l) {
    const body = modal(tr('段落生成历史')),
        arr = takes.get(regionId(c, l)) || [];
    for (const item of [...arr].reverse()) {
        const card = el('div', 'history-entry'),
            buttons = el('div', 'small-actions');
        card.append(
            el('strong', null, tr('第 {0} 次生成', item.n)),
            el(
                'small',
                null,
                item.when.toLocaleTimeString(locale) +
                    ' · ' +
                    roleLabel(item.line.role) +
                    ' · ' +
                    models[item.line.model || 0] +
                    ' · ' +
                    item.buffer.duration.toFixed(1) +
                    tr(' 秒') +
                    (item.range ? tr(' · 选区生成') : ''),
            ),
            el('p', null, item.line.text),
        );
        if (item.prompt) card.append(el('small', 'history-prompt', tr('朗读提示词（Prompt）') + ' · ' + item.prompt));
        buttons.append(
            button(tr('试听'), 'btn', () => listenBuffer(item.buffer), 'play'),
            button(tr('下载'), 'btn', async () => {
                const link = downloadLink(tr('段落-') + item.n + '.wav', await encodeFile(item.buffer, 'wav'));
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            }),
        );
        const restore = button(tr('恢复此版'), 'btn', () => {
            remember();
            const restored = copy(item.line);
            if (profiles[restored.role]?.removed) setSpeaker(restored, 0);
            restored.voice = item.voice;
            restored.gap = l.gap;
            if (item.prompt && linePrompt(restored) !== item.prompt) restored.prompt = item.prompt;
            Object.keys(l).forEach((k) => delete l[k]);
            Object.assign(l, restored);
            if (item.asset && item.sig === signature(l, voices)) {
                l.processedAsset = item.asset;
                l.processedSignature = item.sig;
            }
            chosenTake.set(regionId(c, l), item);
            ready.add(regionId(c, l) + '/' + item.sig);
            closeModal();
            refreshDraft();
            renderLines();
        });
        restore.disabled = !!l.locked;
        buttons.append(restore);
        if (chosenTake.get(regionId(c, l)) !== item) {
            buttons.append(
                button(tr('移除'), 'btn', () => {
                    const note = modal(tr('移除第 {0} 次生成？', item.n));
                    note.append(el('p', null, tr('这条录音将从段落生成历史中移除。')));
                    action(tr('返回'), () => takeDialog(c, l));
                    action(
                        tr('移除记录'),
                        () => {
                            arr.splice(arr.indexOf(item), 1);
                            if (!arr.some((t) => t.sig === item.sig)) ready.delete(regionId(c, l) + '/' + item.sig);
                            checkpoint();
                            renderPanel();
                            renderTrack();
                            takeDialog(c, l);
                        },
                        true,
                    );
                }),
            );
        }
        card.append(buttons);
        body.append(card);
    }
}
async function generateSelected() {
    const l = currentLines()[selected],
        c = chapter,
        label = segmentLabel(currentLines(), selected);
    if (!l.text.trim()) {
        sayStatus(tr('请先填写这段对白。'));
        return;
    }
    try {
        if (selectedRoleClips.size) {
            const items = copy(currentLines().filter((line) => selectedRoleClips.has(line.id) && !line.locked)),
                vm = [...voices];
            for (const line of items) snapshotTake(c, line, vm, await spoken(line, vm, c));
            renderPanel();
            renderTrack();
            renderEditorStatus();
            sayStatus(tr('已生成 ') + items.length + tr(' 个片段'));
            return;
        }
        if (selectionEnd > caret) {
            const start = caret,
                end = selectionEnd,
                vm = [...voices],
                snap = copy(l);
            snap.cuts = [...new Set([...(l.cuts || []), start, end])]
                .filter((n) => n > 0 && n < l.text.length)
                .sort((a, b) => a - b);
            const fragment = {
                role: l.role,
                prompt: l.prompt,
                tagState: l.tagState,
                stability: l.stability,
                model: l.model,
                clean: l.clean,
                text: l.text.slice(start, end),
                voice: lineVoice(l, vm),
                breaks: (l.breaks || [])
                    .filter((b) => b.at > start && b.at < end)
                    .map((b) => ({ ...b, at: b.at - start })),
            };
            if (!await previewLine(fragment, vm, c, l.roleVolume ?? 1)) return;
            const whole = await spoken(snap, vm, c);
            if (screenName !== 'studio' || chapter !== c || currentLines()[selected] !== l || l.text !== snap.text)
                return;
            remember();
            l.cuts = snap.cuts;
            const take = snapshotTake(c, l, vm, whole);
            take.range = [start, end];
            refreshDraft();
            sayStatus(tr('选区已生成，完整段落已保存到生成历史。'));
            return;
        }
        const snapshot = copy(l),
            vm = [...voices],
            b = await previewLine(snapshot, vm, c, l.roleVolume ?? 1);
        if (!b) return;
        snapshotTake(c, snapshot, vm, b);
        if (screenName === 'studio') {
            renderPanel();
            renderTrack();
            renderEditorStatus();
        }
        sayStatus(tr('已生成') + label);
    } catch (e) {
        sayStatus(e.message);
    }
}

function makeSelect(label, options, value, action, id) {
    const wrap = el('div', 'field'),
        lbl = el('label', null, label),
        select = el('select');
    select.id = id;
    lbl.htmlFor = id;
    options.forEach((s, i) => {
        if (s != null) select.add(new Option(s, String(i)));
    });
    select.value = String(value);
    select.onchange = () => action(Number(select.value));
    wrap.append(lbl, select);
    return wrap;
}
function updateCursor() {
    const head = byId('playhead'),
        grid = byId('trackGrid');
    if (!grid) return;
    const offset = parseFloat(getComputedStyle(document.querySelector('.timeline')).getPropertyValue('--label')) || 126;
    head.style.left = offset + cursor * zoomScale + 'px';
    head.firstElementChild.textContent = formatTime(cursor);
    const status = byId('playStatus');
    const waiting = playback?.preparing ? tr('正在生成试听…') : '';
    if (status.textContent !== waiting) status.textContent = waiting;
    byId('clock').textContent = waiting ? '' : formatTime(cursor) + ' / ' + formatTime(spanSeconds);
    byId('play').replaceChildren(icon(playback?.kind === 'draft' ? 'stop' : 'play'));
    byId('play').setAttribute('aria-label', playback?.kind === 'draft' ? tr('停止混音试听') : tr('从播放头试听多轨混音'));
}
function drawWave(clip, buf, peaks) {
    const wave = el('span', 'wave');
    if (!peaks) {
        const d = buf.getChannelData(0);
        peaks = Array.from({ length: 50 }, (_, i) => {
            const start = Math.floor((i * d.length) / 50),
                end = Math.floor(((i + 1) * d.length) / 50);
            let max = 0;
            for (let j = start; j < end; j += Math.max(1, Math.floor((end - start) / 35)))
                max = Math.max(max, Math.abs(d[j]));
            return Math.max(1, Math.sqrt(max) * 18);
        });
    }
    for (const p of peaks) {
        const bar = el('i');
        bar.style.height = Math.min(18, p) + 'px';
        wave.append(bar);
    }
    clip.append(wave);
}
function bindNarrationDrag(button, line, index) {
    let originX,
        oldGap,
        dragging = false;
    button.onpointerdown = (e) => {
        if (e.button !== 0) return;
        originX = e.clientX;
        oldGap = line.gap || 0;
        dragging = false;
        button.setPointerCapture(e.pointerId);
    };
    button.onpointermove = (e) => {
        if (!button.hasPointerCapture(e.pointerId)) return;
        const delta = e.clientX - originX;
        if (!dragging && Math.abs(delta) < 4) return;
        if (!dragging) {
            remember();
            stopAudio(false);
            dragging = true;
        }
        line.gap = Math.max(0, Math.round((oldGap + delta / zoomScale) * 10) / 10);
        const row = byId('script').children[index];
        paintGap(row, row.querySelector('.gap-handle'), line.gap);
        const pos = positions(currentLines(), voices, chapter),
            nodes = button.parentElement.children;
        for (let i = index; i < pos.length; i++) nodes[i].style.left = pos[i].start * zoomScale + 'px';
    };
    button.onpointerup = (e) => {
        button.releasePointerCapture(e.pointerId);
        if (dragging) {
            refreshDraft();
            renderLines();
        }
    };
    button.onpointercancel = () => {
        if (dragging) {
            line.gap = oldGap;
            refreshDraft();
            renderLines();
        }
    };
    button.onclick = () => {
        if (!dragging) {
            selectLine(index);
            focusLine(index);
        }
        dragging = false;
    };
    button.title = line.text + tr(' · 拖动调整段前间隔');
}
function renderTrack() {
    if (screenName !== 'studio') return;
    const lines = currentLines(),
        cfg = mix[chapter],
        grid = byId('trackGrid'),
        container = byId('trackDrawer');
    currentLayout = positions(lines, voices, chapter);
    spanSeconds = Math.max(currentLayout.at(-1)?.end || 0, ...cfg.tracks.map((t) => t.start + t.length));
    const width = Math.max(container.clientWidth - 126, Math.ceil((spanSeconds + 2) * zoomScale));
    grid.style.width = 126 + width + 'px';
    grid.style.setProperty('--sec', zoomScale + 'px');
    const ruler = byId('timeRuler');
    ruler.className = 'ruler-row';
    ruler.replaceChildren();
    const s = el('div', 'ruler-scale');
    for (let t = 0; t <= width / zoomScale; t += 5) {
        const b = el('span', null, formatTime(t));
        b.style.left = t * zoomScale + 'px';
        s.append(b);
    }
    s.onclick = (e) => {
        stopAudio(false);
        cursor = Math.min(spanSeconds, Math.max(0, (e.clientX - s.getBoundingClientRect().left) / zoomScale));
        const i = currentLayout.findLastIndex((v) => v.start <= cursor);
        selectLine(Math.max(0, i), false);
        updateCursor();
    };
    ruler.append(el('div', 'lane-label', tr('时间')), s);
    const rows = byId('lanes');
    rows.replaceChildren();
    function lane(name, t, main) {
        const row = el('div', 'track-row' + (main ? ' main-lane' : '')),
            label = el('div', 'lane-label'),
            area = el('div', 'lane');
        const settings = button(
            name,
            '',
            () => editTrack(t, main),
            main ? 'sound' : t.type === 'music' ? 'music' : 'spark',
        );
        settings.title = tr('设置') + name;
        const mute = button(
            '',
            'icon-btn',
            () => {
                remember();
                t.muted = !t.muted;
                invalidateMix();
            },
            t.muted ? 'mute' : 'speaker',
        );
        mute.setAttribute('aria-label', (t.muted ? tr('取消静音 ') : tr('静音 ')) + name);
        mute.setAttribute('aria-pressed', String(t.muted));
        label.append(settings, mute);
        row.append(label, area);
        rows.append(row);
        return area;
    }
    function region(area, start, length, label, cls) {
        const b = el('button', 'audio-region ' + cls);
        b.style.left = start * zoomScale + 'px';
        b.style.width = Math.max(4, length * zoomScale - 1) + 'px';
        b.title = label;
        b.setAttribute('aria-label', label);
        b.append(el('span', 'caption', label));
        area.append(b);
        return b;
    }
    const main = lane(tr('有声书'), cfg, true);
    lines.forEach((line, i) => {
        const p = currentLayout[i],
            done = isReady(chapter, line, voices);
        const b = region(
            main,
            p.start,
            p.duration,
            spokenText(line.text) || line.text,
            (done ? '' : 'pending') + (clipSelected(i) ? ' active' : ''),
        );
        b.setAttribute('aria-disabled', String(cfg.muted));
        if (done) {
            const t = (takes.get(regionId(chapter, line)) || []).findLast((t) => t.sig === signature(line, voices));
            if (t) drawWave(b, t.buffer);
        }
        bindNarrationDrag(b, line, i);
    });
    for (const t of cfg.tracks) {
        const area = lane(trackName(t), t, false),
            b = region(area, t.start, t.length, trackLabel(t), t.type);
        b.setAttribute('aria-disabled', String(t.muted));
        drawWave(b, files.get(t.asset));
        trackDrag(b, t);
    }
    byId('prev').disabled = selected === 0;
    byId('next').disabled = selected === lines.length - 1;
    updateCursor();
}
function invalidateMix() {
    stopAudio(false);
    refreshDraft();
}
function trackName(track) {
    return track.name.replace(/^(音乐|音效)(?= \d)/, (type) => tr(type)).replaceAll(' 副本', tr(' 副本'));
}
function trackLabel(track) {
    return ['港口钟声', '夜航旋律'].includes(track.label) ? tr(track.label) : track.label;
}
function trackDrag(b, t) {
    let from,
        origin,
        drag = false;
    b.title = trackLabel(t) + tr(' · 拖动定位，点击设置');
    b.onpointerdown = (e) => {
        if (e.button !== 0) return;
        from = e.clientX;
        origin = t.start;
        drag = false;
        b.setPointerCapture(e.pointerId);
    };
    b.onpointermove = (e) => {
        if (!b.hasPointerCapture(e.pointerId)) return;
        const dx = e.clientX - from;
        if (!drag && Math.abs(dx) < 4) return;
        if (!drag) {
            remember();
            stopAudio(false);
            drag = true;
        }
        t.start = Math.max(0, Math.round((origin + dx / zoomScale) * 10) / 10);
        b.style.left = t.start * zoomScale + 'px';
        b.classList.add('dragging');
    };
    b.onpointerup = (e) => {
        b.releasePointerCapture(e.pointerId);
        if (drag) invalidateMix();
    };
    b.onpointercancel = () => {
        if (drag) {
            t.start = origin;
            invalidateMix();
        }
    };
    b.onclick = () => {
        if (!drag) editTrack(t, false);
        drag = false;
    };
    b.onkeydown = (e) => {
        if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
            e.preventDefault();
            remember();
            t.start = Math.max(
                0,
                Math.round((t.start + (e.key === 'ArrowRight' ? 1 : -1) * (e.shiftKey ? 1 : 0.1)) * 10) / 10,
            );
            invalidateMix();
        }
    };
}
function uniqueMediaName(name) {
    const names = new Set(mediaNames.values()),
        dot = name.lastIndexOf('.');
    const stem = dot > 0 ? name.slice(0, dot) : name,
        extension = dot > 0 ? name.slice(dot) : '';
    let alias = name;
    for (let n = 2; names.has(alias); n++) alias = stem + ' (' + n + ')' + extension;
    return alias;
}
async function importMedia(file) {
    const buffer = await decoder.decodeAudioData(await file.arrayBuffer());
    const key = 'file-' + crypto.randomUUID(),
        name = uniqueMediaName(file.name);
    assets[name] = await uploadBuffer(buffer);
    mediaNames.set(key, name);
    files.set(key, buffer);
    return { key, buffer };
}
function trackLimit() {
    if (mix[chapter].tracks.length < 32) return false;
    sayStatus(tr('每章最多支持 32 个附加片段'));
    return true;
}
function appendTrack(kind, asset, buf, label, start) {
    if (trackLimit()) return;
    const root = kind === 'sfx' ? '音效' : '音乐',
        id = nextId++;
    remember();
    files.set(asset, buf);
    const n = mix[chapter].tracks.filter((t) => t.type === kind).length + 1;
    mix[chapter].tracks.push({
        id,
        type: kind,
        name: root + ' ' + n,
        asset,
        label,
        start,
        offset: 0,
        length: buf.duration,
        volume: kind === 'music' ? 0.22 : 0.45,
        muted: false,
    });
    if (dialog.open) closeModal();
    invalidateMix();
}
function addTrack() {
    if (trackLimit()) return;
    const body = modal(tr('添加音轨')),
        type = makeSelect(tr('类型'), [tr('音效轨'), tr('音乐轨')], 0, () => setDefaults(), 'trackType'),
        choice = el('div', 'chooser');
    const input = el('input');
    input.type = 'file';
    input.accept = 'audio/*';
    input.hidden = true;
    function append(asset, buf, label) {
        const kind = byId('trackType').value === '0' ? 'sfx' : 'music';
        appendTrack(kind, asset, buf, label, Math.round(cursor * 10) / 10);
    }
    const demo = button(
        '',
        'btn',
        async () => {
            const key = byId('trackType').value === '0' ? 'sfx' : 'music';
            try {
                const buf = demoAsset(key);
                assets[mediaNames.get(key)] = await uploadBuffer(buf);
                append(key, buf, key === 'sfx' ? '港口钟声' : '夜航旋律');
            } catch (e) {
                sayStatus(e.message);
            }
        },
        'plus',
    );
    function setDefaults() {
        demo.replaceChildren(
            icon('plus'),
            byId('trackType').value === '0' ? tr('使用示例 · 港口钟声') : tr('使用示例 · 夜航旋律'),
        );
    }
    input.onchange = async () => {
        const f = input.files[0];
        if (!f) return;
        try {
            const { key, buffer } = await importMedia(f);
            if (dialog.open && byId('trackType')) append(key, buffer, f.name);
        } catch {
            sayStatus(tr('不能解码这个音频，请选一个可播放的音频文件。'));
        }
    };
    choice.append(
        demo,
        button(tr('导入本地音频…'), 'btn', () => input.click(), 'music'),
        input,
    );
    body.append(type, el('p', 'remain', tr('新片段从播放头开始，可以在时间轴上拖动。')), choice);
    setDefaults();
}
function editTrack(t, main) {
    const body = modal(main ? tr('有声书主音轨') : trackName(t) + ' · ' + trackLabel(t));
    const gain = fieldNumber(tr('音量（%）'), Math.round(t.volume * 100), 0, 150, 1);
    body.append(gain.wrap);
    let start, trim, len;
    if (!main) {
        start = fieldNumber(tr('时间轴起点（秒）'), t.start.toFixed(2), 0, null, 'any');
        trim = fieldNumber(tr('素材起点（秒）'), t.offset.toFixed(3), 0, files.get(t.asset).duration, 'any');
        len = fieldNumber(tr('片段时长（秒）'), t.length, 0.01, files.get(t.asset).duration, 'any');
        body.append(start.wrap, trim.wrap, len.wrap);
        action(tr('移除轨道'), () => {
            remember();
            mix[chapter].tracks = mix[chapter].tracks.filter((v) => v.id !== t.id);
            closeModal();
            invalidateMix();
        });
        action(tr('复制轨道'), () => {
            if (trackLimit()) return;
            remember();
            mix[chapter].tracks.push({ ...t, id: nextId++, name: t.name + ' 副本', start: t.start + t.length });
            closeModal();
            invalidateMix();
        });
    }
    action(
        tr('应用'),
        () => {
            if ([gain, start, trim, len].filter(Boolean).some((v) => !v.input.value || !v.input.reportValidity()))
                return;
            if (!main && Number(trim.input.value) + Number(len.input.value) > files.get(t.asset).duration + 0.001) {
                sayStatus(tr('素材起点和时长之和超出了音频长度。'));
                return;
            }
            remember();
            t.volume = Number(gain.input.value) / 100;
            if (!main) {
                t.start = Number(start.input.value);
                t.offset = Number(trim.input.value);
                t.length = Math.min(Number(len.input.value), files.get(t.asset).duration - t.offset);
            }
            closeModal();
            invalidateMix();
        },
        true,
    );
}

function modal(title) {
    stopAudio();
    byId('dialogTitle').textContent = title;
    byId('dialogBody').replaceChildren();
    byId('audioMsg').textContent = '';
    byId('dialogActions').replaceChildren();
    if (!dialog.open) dialog.showModal();
    return byId('dialogBody');
}
function action(label, callback, primary = false) {
    const b = button(label, primary ? 'btn primary' : 'btn', callback);
    byId('dialogActions').append(b);
    return b;
}
function closeModal() {
    stopAudio();
    dialog.close();
}
function coverArt(meta, cls = 'mini-art') {
    const art = el('span', cls);
    art.setAttribute('role', 'img');
    art.setAttribute('aria-label', meta.title + tr('封面'));
    const cover = meta.cover || source?.img || source?.thumb;
    if (cover) art.style.backgroundImage = 'url(' + JSON.stringify(cover) + ')';
    return art;
}
function coverPanel(box) {
    box.append(el('div', 'pane-title', tr('封面')));
    const form = el('div', 'cover-form'),
        stage = el('div', 'cover-stage'),
        controls = el('div', 'cover-buttons');
    stage.append(coverArt(metadata));
    const upload = el('input');
    upload.type = 'file';
    upload.accept = 'image/png,image/jpeg,image/webp';
    upload.hidden = true;
    upload.setAttribute('aria-label', tr('选择封面文件'));
    controls.append(
        button(tr('更换封面'), 'btn', () => upload.click()),
        upload,
    );
    if (metadata.cover)
        controls.append(
            button(tr('恢复原封面'), 'btn', () => {
                metadata.cover = '';
                markDraft();
                renderPanel();
            }),
        );
    upload.onchange = async () => {
        const file = upload.files[0];
        if (!file) return;
        try {
            const bitmap = await createImageBitmap(file),
                scale = Math.min(1, 720 / Math.max(bitmap.width, bitmap.height));
            const canvas = document.createElement('canvas');
            canvas.width = Math.max(1, Math.round(bitmap.width * scale));
            canvas.height = Math.max(1, Math.round(bitmap.height * scale));
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = '#fff';
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
            bitmap.close();
            if (!form.isConnected || generating) return;
            metadata.cover = canvas.toDataURL('image/jpeg', 0.88);
            markDraft();
            renderPanel();
        } catch {
            sayStatus(tr('无法读取这张图片，请选择 PNG、JPEG 或 WebP 封面。'));
        }
    };
    form.append(stage, controls);
    for (const [key, label] of [
        ['title', tr('有声书名称')],
        ['author', tr('作者')],
        ['summary', tr('简介')],
    ]) {
        const wrap = el('label', null, label),
            field = el(key === 'summary' ? 'textarea' : 'input');
        field.value = metadata[key];
        field.maxLength = key === 'summary' ? 3000 : 100;
        field.required = key === 'title';
        field.oninput = () => {
            metadata[key] = field.value;
            markDraft();
            byId('chapterJump').querySelector('strong').textContent = metadata.title || bookName;
        };
        wrap.append(field);
        form.append(wrap);
    }
    box.append(form);
}
function markDraft() {
    byId('saveStatus').textContent = tr('未保存');
    checkpoint();
}
async function saveDraft() {
    if (!metadata.title.trim()) {
        studioView('editor');
        showPanel('cover');
        byId('panelBody').querySelector('input[required]').focus();
        sayStatus(tr('请填写有声书名称'));
        return;
    }
    if (rawDirty && !applySource()) return;
    const previous = savedAt;
    savedAt = Date.now();
    try {
        await flushDraft(true);
    } catch (e) {
        savedAt = previous;
        sayStatus(e.message);
        return;
    }
    byId('saveStatus').textContent = tr('草稿已保存');
    sayStatus(tr('草稿已保存'));
}
function studioMenu() {
    const menu = byId('studioMenu'),
        anchor = byId('backToBook');
    if (menu.matches(':popover-open')) {
        menu.hidePopover();
        return;
    }
    menu.replaceChildren();
    const item = (label, run) => {
        const b = button(label, '', () => {
            menu.hidePopover();
            run();
        });
        b.setAttribute('role', 'menuitem');
        menu.append(b);
    };
    item(tr('返回有声书工作室'), () => leaveProject('/audio-studio'));
    item(tr('返回书籍详情'), () => leaveProject('/book/' + projectId));
    menu.append(el('hr'));
    item(tr('项目设置'), () => {
        studioView('editor');
        showPanel('project');
    });
    item(tr('版本历史'), () => studioView('releases', true));
    item(tr('导出音频'), () => outputPanel());
    menu.append(el('hr'));
    item(tr('快捷键'), () => {
        const d = modal(tr('快捷键'));
        d.append(
            el('p', null, tr('⌘ / Ctrl + S　保存草稿')),
            el('p', null, tr('⌘ / Ctrl + Z　撤销')),
            el('p', null, tr('空格　播放或暂停')),
        );
        action(tr('关闭'), closeModal, true);
    });
    const r = anchor.getBoundingClientRect();
    menu.style.left = r.left + 'px';
    menu.style.top = r.bottom + 5 + 'px';
    menu.showPopover();
    menu.querySelector('button').focus();
    menu.ontoggle = () => anchor.setAttribute('aria-expanded', String(menu.matches(':popover-open')));
    menu.onkeydown = (e) => {
        const items = [...menu.querySelectorAll('button')],
            i = items.indexOf(document.activeElement);
        if (e.key === 'ArrowUp' || e.key === 'ArrowDown') {
            e.preventDefault();
            items[(i + items.length + (e.key === 'ArrowDown' ? 1 : -1)) % items.length].focus();
        }
    };
}
async function leaveProject(path) {
    if (rawDirty && !applySource()) return;
    try {
        if (savePending) await flushDraft();
        navigate(path);
    } catch (error) {
        sayStatus(error.message);
    }
}
const jobRuns = [],
    releaseHistory = [];
let studioTab = 'editor',
    viewedRelease = null;
const tabs = [...document.querySelectorAll('.studio-tabs [role=tab]')];
function studioView(tab, focus = false) {
    if (tab !== 'editor' && !toolPage.hidden) { clearTool(); renderPanel(); }
    if (tab !== studioTab) stopAudio();
    studioTab = tab;
    for (const b of tabs) {
        const active = b.id === 'tab-' + tab;
        b.setAttribute('aria-selected', String(active));
        b.tabIndex = active ? 0 : -1;
        if (focus && active) b.focus();
    }
    byId('jobsPage').hidden = tab !== 'jobs';
    byId('releasesPage').hidden = tab !== 'releases';
    if (tab === 'jobs') drawJobs();
    else if (tab === 'releases') drawReleases();
    else if (screenName === 'studio') {
        renderTrack();
    }
}
tabs.forEach((b, i) => {
    b.onclick = () => studioView(b.id.slice(4));
    b.onkeydown = (e) => {
        const next = { ArrowRight: (i + 1) % 3, ArrowLeft: (i + 2) % 3, Home: 0, End: 2 }[e.key];
        if (next !== undefined) {
            e.preventDefault();
            studioView(tabs[next].id.slice(4), true);
        }
    };
});
function deskCard(parent, heading) {
    const card = el('section', 'desk-card');
    card.append(el('h2', null, heading));
    parent.append(card);
    return card;
}
function localTime(time) {
    return time ? new Date(time).toLocaleString(locale, { hour12: false }) : tr('早期记录');
}
function jobCounts(job) {
    return job.rows.reduce(
        (n, row) => ({
            chapters: n.chapters + Number(row.done === row.total),
            done: n.done + row.done,
            total: n.total + row.total,
        }),
        { chapters: 0, done: 0, total: 0 },
    );
}
function updateJobCard(job) {
    const card = byId('job-' + job.id);
    if (!card) return;
    const n = jobCounts(job);
    card.querySelector('[data-count]').textContent =
        tr('章节 ') +
        n.chapters +
        ' / ' +
        job.rows.length +
        tr('　·　音频分段 ') +
        n.done +
        ' / ' +
        n.total +
        tr('　·　缓存命中 ') +
        job.cached;
    const bar = card.querySelector('progress');
    bar.max = n.total || 1;
    bar.value = n.done;
    const labels = card.querySelectorAll('[data-chapter-count]');
    job.rows.forEach((row, i) => {
        const label = labels[i];
        if (label)
            label.textContent =
                (row.done === row.total
                    ? tr('已完成')
                    : job.status === 'generating' && i === n.chapters
                      ? tr('生成中')
                      : tr('待生成')) +
                '　' +
                row.done +
                ' / ' +
                row.total +
                tr(' 段');
    });
}
function drawJobs() {
    const desk = byId('jobsDesk');
    const heading = el('div', 'desk-heading calls-heading');
    heading.append(el('h1', null, tr('执行记录')), callLog.trigger(null));
    desk.replaceChildren(heading);
    if (!jobRuns.length) {
        const card = deskCard(desk, tr('尚无音频生成任务'));
        card.append(
            el('p', null, tr('当前剧本共 ') + chapterOrder.length + tr(' 章。发起生成后，可在这里查看每章已完成的语音分段。')),
            button(tr('选择生成范围'), 'btn', generate),
        );
        return;
    }
    for (const job of [...jobRuns].reverse()) {
        const card = deskCard(
            desk,
            tr('任务 #') +
                job.id +
                ' · ' +
                job.scope +
                ' · ' +
                (statusNames[job.status] || job.status) +
                (job.targetVersion ? ' · v' + job.targetVersion : ''),
        );
        card.id = 'job-' + job.id;
        const title = el('div', 'desk-heading');
        title.append(card.firstChild, callLog.trigger(job));
        card.append(title);
        const engine = el(
            'p',
            null,
            job.mode +
                ' · ' +
                job.engine +
                ' · ' +
                localTime(job.at) +
                (job.finished ? tr(' 至 ') + localTime(job.finished) : ''),
        );
        const count = el('p');
        count.dataset.count = '';
        const bar = el('progress');
        bar.setAttribute('aria-label', tr('已生成音频分段'));
        const details = el('details');
        details.open = job === jobRuns.at(-1);
        details.append(el('summary', null, tr('逐章生成明细')));
        for (const row of job.rows) {
            const item = el('div', 'desk-chapter'),
                amount = el('span');
            amount.dataset.chapterCount = '';
            item.append(el('span', null, row.place + '　' + row.name), amount);
            details.append(item);
        }
        card.append(engine, count, bar, details);
        updateJobCard(job);
        if (job.error) card.append(el('p', null, job.error));
        if (['generating', 'pending', 'queued', 'inspecting', 'finalizing'].includes(job.status) && !job.cancelRequested)
            card.append(button(tr('取消任务'), 'btn', () => jobAction(job, 'cancel')));
        if (job.version)
            card.append(
                button(tr('查看版本 v') + job.version, 'btn', () => {
                    viewedRelease = job.version;
                    studioView('releases', true);
                }),
            );
        else if (
            ['failed', 'cancelled'].includes(job.status) &&
            !generating &&
            (job.whole || chapterOrder.includes(job.chapter))
        ) {
            card.append(button(tr('按当前草稿重试'), 'btn', () => jobAction(job, 'retry')));
        }
    }
}
function nextVersion() {
    return Math.max(0, ...releaseHistory.map((v) => v.version), ...jobRuns.map((j) => j.targetVersion || 0)) + 1;
}
function editionVoices(edition, c) {
    return edition.chapterVoices?.[c] || edition.voices;
}
function editionRoles(edition, c) {
    return edition.chapterRoles?.[c] || JSON.parse(edition.cast)[0];
}
function selectPublished(edition) {
    if (!remote.can_publish) return;
    const body = modal(tr('将 v') + edition.version + tr(' 设为已发布？'));
    body.append(
        el(
            'p',
            null,
            tr('书库将提供此版本的 ') +
                edition.order.length +
                tr(' 章音频。同书其他项目的发布状态保持不变。') +
                (edition.statusAtServer === 'partial' ? tr('此版本仅包含已生成的章节。') : '') +
                (version ? tr('本项目当前发布的是 v') + version + tr('。') : ''),
        ),
    );
    action(tr('取消'), closeModal);
    const submit = action(
        tr('确认发布'),
        async () => {
            submit.disabled = true;
            try {
                await api('/audio/' + edition.id, 'PATCH', {
                    action: edition.statusAtServer === 'historical' ? 'rollback' : 'publish',
                    allow_partial: edition.statusAtServer === 'partial',
                });
                await syncServer();
                closeModal();
                drawReleases();
            } catch (e) {
                sayStatus(e.message);
                submit.disabled = false;
            }
        },
        true,
    );
}
function compareEdition(edition) {
    const baseline = releaseHistory.find((v) => v.version === version);
    if (!baseline) return;
    const body = modal(tr('对比已发布 v') + version + tr(' 与 v') + edition.version),
        controls = el('div', 'compare-controls');
    let c = edition.order[0];
    body.append(
        makeSelect(
            tr('试听章节'),
            edition.order.map((k) => edition.titles[k]),
            0,
            (n) => {
                stopAudio();
                c = edition.order[n];
                draw();
            },
            'compareChapter',
        ),
        controls,
    );
    function draw() {
        controls.replaceChildren();
        for (const e of [baseline, edition]) {
            const b = button(
                tr('试听 v') + e.version,
                'btn',
                () => {
                    if (b.getAttribute('aria-pressed') === 'true') {
                        stopAudio();
                        return;
                    }
                    playVersion(e, c);
                    b.setAttribute('aria-pressed', 'true');
                },
                'play',
            );
            b.setAttribute('aria-pressed', 'false');
            b.disabled = !e.order.includes(c);
            controls.append(b);
        }
    }
    draw();
    action(tr('关闭'), closeModal);
}
function drawReleases() {
    const desk = byId('releasesDesk');
    desk.replaceChildren(el('h1', null, tr('发布管理')));
    const history = deskCard(desk, tr('版本历史'));
    history.append(el('p', null, version ? tr('本项目已发布 v') + version + tr('。') : tr('尚未选择已发布版本。')));
    const edition = releaseHistory.find((v) => v.version === viewedRelease) || releaseHistory.at(-1);
    const records = [
        ...releaseHistory,
        ...jobRuns
            .filter((j) => j.targetVersion && !releaseHistory.some((v) => v.version === j.targetVersion))
            .map((j) => ({ version: j.targetVersion, status: statusNames[j.status] || j.status, at: j.at })),
    ].sort((a, b) => b.version - a.version);
    for (const item of records) {
        const title = 'v' + item.version + ' · ' + (item.status || (item.version === version ? tr('已发布') : tr('未发布')));
        const b = button('', 'edition-item', () => {
            if (item.status) {
                studioView('jobs', true);
                byId('job-' + jobRuns.find((j) => j.targetVersion === item.version).id)?.scrollIntoView({
                    block: 'nearest',
                });
                return;
            }
            stopAudio();
            viewedRelease = item.version;
            drawReleases();
            byId('release-' + item.version).focus();
        });
        b.id = 'release-' + item.version;
        b.append(el('span', null, title + '　' + (item.reason || tr('执行记录'))), el('small', null, localTime(item.at)));
        b.setAttribute('aria-pressed', String(edition === item));
        history.append(b);
    }
    if (!edition) {
        if (!records.length)
            history.append(
                el('p', null, tr('生成草稿后，可在这里试听版本并发布。')),
                button(tr('选择生成范围'), 'btn', generate),
            );
        return;
    }
    const card = deskCard(desk, 'v' + edition.version + tr(' · 版本详情')),
        meta = edition.metadata || defaultMetadata,
        info = el('div', 'version-meta'),
        text = el('div');
    text.append(el('strong', null, meta.title), el('small', null, meta.author), el('p', null, meta.summary));
    info.append(coverArt(meta), text);
    card.append(
        info,
        el(
            'p',
            null,
            edition.order.length +
                tr(' 章 · ') +
                edition.order.reduce((n, c) => n + edition.lines[c].length, 0) +
                tr(' 个语音分段') +
                (edition.jobId ? tr(' · 执行记录 #') + edition.jobId : ''),
        ),
    );
    if (edition.version !== version && remote.can_publish) {
        const buttons = el('div', 'cover-buttons');
        buttons.append(button(tr('设为已发布'), 'btn primary', () => selectPublished(edition)));
        if (version) buttons.append(button(tr('对比已发布版本'), 'btn', () => compareEdition(edition)));
        card.append(buttons);
    }
    for (const [i, c] of edition.order.entries()) {
        const details = el('details');
        details.append(el('summary', null, i + 1 + '　' + edition.titles[c]));
        const listen = button(
            tr('试听本章'),
            'btn',
            () => {
                if (playback?.kind === 'edition' && listen.getAttribute('aria-pressed') === 'true') {
                    stopAudio();
                    return;
                }
                playVersion(edition, c);
                listen.setAttribute('aria-pressed', 'true');
            },
            'play',
        );
        listen.setAttribute('aria-pressed', 'false');
        details.append(listen);
        const names = editionRoles(edition, c);
        for (const line of edition.lines[c])
            details.append(
                el('p', null, formatScriptRow((line.specialTag || names[line.role]) + (line.tagState || ''), line.text)),
            );
        card.append(details);
    }
}

function selectedScope(c, whole) {
    return whole ? [...chapterOrder] : [c];
}
function pendingInfo(chapters) {
    const counts = roleNames.map(() => 0);
    for (const c of chapters) for (const l of draft[c]) if (!isReady(c, l, voices)) counts[l.role]++;
    const total = counts.reduce((a, b) => a + b, 0),
        p = el('div', 'edition-box');
    p.append(el('strong', null, tr('待生成 {0} 个段落', total)));
    if (total)
        p.append(el('p', 'remain', counts.flatMap((n, r) => (n ? [roleLabel(r) + ' ' + n + tr(' 段')] : [])).join('　')));
    else p.append(el('p', 'remain', tr('可直接使用已生成的人声。')));
    return p;
}
function setEditing(lock) {
    byId('openingLink').inert = lock;
    byId('script').inert = lock;
    byId('sidebar').inert = lock;
    byId('chapterNav').inert = lock;
    document.querySelector('.rail').inert = lock;
    document.querySelector('.timeline').inert = lock;
    document.querySelector('.editbar').inert = lock;
    byId('rawEditor').inert = lock;
    for (const id of ['backToBook', 'chapterJump', 'export', 'closeStudio', 'saveDraft']) byId(id).disabled = lock;
}
function validateText(chapters) {
    for (const c of chapters) {
        const i = draft[c].findIndex((l) => !l.text.trim());
        if (i !== -1) throw Error(tr('「{0}」的{1}为空，请先填写朗读文本。', chapterNames[c], segmentLabel(draft[c], i)));
    }
}
async function runGeneration(c, whole) {
    if (generating) return;
    validateText(selectedScope(c, whole));
    if (rawDirty && !applySource()) return;
    await flushDraft(true);
    await materialize(c, whole);
    await flushDraft(true);
    const created = await api('/book/' + projectId + '/audio-studio/versions', 'POST', {
        revision,
        engine: engines[projectSettings.model],
        ...(whole ? {} : { chapter_number: chapterOrder.indexOf(c) + 1 }),
    });
    revision = created.revision;
    if (dialog.open) closeModal();
    await syncServer();
    studioView('jobs', true);
}
function generate() {
    if (generating) {
        studioView('jobs', true);
        return;
    }
    const body = modal(tr('生成版本 v') + nextVersion());
    const changed = releaseHistory.length ? dirtyChapters() : [];
    const def = changed.length === 1 && changed[0] === chapter ? 1 : 0;
    const scope = makeSelect(
        tr('生成范围'),
        [tr('完整项目'), tr('当前章节 · ') + chapterNames[chapter]],
        def,
        update,
        'batchScope',
    );
    const note = el('p', 'remain');
    const billing = el('p', 'inspector-note');
    billing.setAttribute('role', 'status');
    body.append(scope, note, billing);
    const go = action(
        tr('生成项目'),
        async () => {
            try {
                await runGeneration(chapter, byId('batchScope').value === '0');
            } catch (e) {
                sayStatus(e.message);
            }
        },
        true,
    );
    function update() {
        const whole = byId('batchScope').value === '0';
        note.textContent = whole
            ? tr('保存整本草稿的音频快照，生成后可在发布管理中选择发布。')
            : releaseHistory.length
              ? tr('生成本章，其余章节沿用上一生成版本的音频。')
              : tr('首个版本将只包含当前章节。');
        const used = new Set([projectSettings.model]);
        for (const k of selectedScope(chapter, whole))
            for (const line of draft[k]) if (line.model >= 2) used.add(line.model);
        const cloud = [...used].filter((index) => index >= 2);
        const unavailable = cloud.find((index) => !voiceCatalog.some((v) => v.engine === engines[index]));
        billing.hidden = cloud.length === 0;
        billing.textContent = cloud.length ? cloud.map((index) => models[index]).join(' · ') + ' — ' + cloudNotice(unavailable ?? cloud[0]) : '';
        go.disabled = unavailable != null;
        go.textContent = whole ? tr('生成项目') : tr('生成当前章节');
    }
    update();
}
let exportBusy = false;
function outputPanel(tab = 'export') {
    const body = modal(tr('作品输出')),
        tabs = el('div', 'tabs');
    tabs.setAttribute('role', 'tablist');
    for (const [key, label] of [['export', tr('导出')], ['history', tr('导出记录')]]) {
        const b = button(label, '', () => outputPanel(key));
        b.setAttribute('role', 'tab');
        b.setAttribute('aria-selected', String(key === tab));
        tabs.append(b);
    }
    body.append(tabs);
    if (tab === 'history') {
        if (!exportsLog.length) {
            body.append(el('p', 'remain', exportBusy ? tr('正在合成，完成后可以在这里下载。') : tr('暂无导出记录。')));
            return;
        }
        for (const run of [...exportsLog].reverse()) {
            const card = el('div', 'history-entry');
            card.append(
                el('strong', null, run.name),
                el(
                    'small',
                    null,
                    run.when.toLocaleTimeString(locale) +
                        ' · ' +
                        run.seconds.toFixed(1) +
                        tr(' 秒 · ') +
                        Math.ceil(run.blob.size / 1024) +
                        ' KB',
                ),
            );
            if (run.blob.type.startsWith('audio/')) {
                const player = el('audio', 'export-audio');
                player.controls = true;
                player.preload = 'none';
                player.src = run.url;
                card.append(player);
            }
            const a = el('a', 'btn download', tr('下载 ') + run.name.split('.').pop().toUpperCase());
            a.href = run.url;
            a.download = run.name;
            card.append(a);
            body.append(card);
        }
        return;
    }
    const scope = makeSelect(tr('导出范围'), [tr('完整项目'), tr('当前章节 · ') + chapterNames[chapter]], 0, update, 'exportScope');
    const structure = makeSelect(tr('文件结构'), [tr('单个文件'), tr('章节 ZIP')], 0, update, 'exportStructure');
    const format = makeSelect(tr('音频格式'), ['MP3', 'WAV'], 0, () => {}, 'exportFormat'),
        info = el('div');
    body.append(scope, el('small', null, tr('媒体类型 · 音频')), structure, format, info);
    const go = action(
        tr('生成并导出'),
        async () => {
            if (exportBusy) return;
            const whole = byId('exportScope').value === '0',
                zip = whole && byId('exportStructure').value === '1',
                fmt = byId('exportFormat').value === '0' ? 'mp3' : 'wav';
            const c = chapter,
                chapters = selectedScope(c, whole),
                ls = copy(draft),
                vm = [...voices],
                layers = copy(mix);
            try {
                validateText(chapters);
            } catch (e) {
                sayStatus(e.message);
                return;
            }
            exportBusy = true;
            go.disabled = true;
            go.textContent = tr('正在合成…');
            for (const field of [scope, structure, format]) field.querySelector('select').disabled = true;
            try {
                const buffers = [],
                    parts = [];
                let seconds = 0;
                for (const k of chapters) {
                    await prepareLines(ls[k], vm, k);
                    const { out } = await renderAudio(ls[k], vm, k, layers[k]);
                    seconds += out.duration;
                    if (zip)
                        parts.push({
                            name: String(chapterOrder.indexOf(k) + 1).padStart(4, '0') + '-' + chapterNames[k].replace(/[\\/:*?"<>|]/g, '_') + '.' + fmt,
                            blob: await encodeFile(out, fmt),
                        });
                    else buffers.push(out);
                }
                const blob = zip
                    ? await zipFiles(parts)
                    : await encodeFile(buffers.length === 1 ? buffers[0] : joinBuffers(buffers, true), fmt);
                const name =
                    (metadata.title || bookName) +
                    '-' +
                    (whole ? tr('全书') : chapterNames[c]) +
                    '-' +
                    (exportsLog.length + 1) +
                    '.' +
                    (zip ? 'zip' : fmt);
                const entry = { name, blob, seconds, when: new Date() };
                exportsLog.push({ ...entry, url: URL.createObjectURL(blob) });
                putExport(entry).catch((e) => sayStatus(e.message));
                if (dialog.open && go.isConnected) outputPanel('history');
                else sayStatus(tr('合成完成，可在导出历史中下载。'));
                renderTrack();
                renderEditorStatus();
                renderPanel();
            } catch (e) {
                sayStatus(e.message);
                if (dialog.open && go.isConnected) action(tr('重新设置'), () => outputPanel(), true);
            } finally {
                exportBusy = false;
                if (studioTab === 'releases') drawReleases();
            }
        },
        true,
    );
    function update() {
        const whole = byId('exportScope').value === '0';
        structure.querySelector('select').disabled = !whole;
        const chapters = selectedScope(chapter, whole),
            tracks = chapters.reduce((n, k) => n + mix[k].tracks.length, 0);
        info.replaceChildren(
            pendingInfo(chapters),
            el('p', 'remain', tr('混音包含有声书主音轨和 ') + tracks + tr(' 条附加音轨。静音轨不参与合成。')),
        );
    }
    update();
    go.disabled = exportBusy;
}
function refreshSelection() {
    selectionChanged();
}
byId('generateLine').onpointerdown = (e) => e.preventDefault();
byId('generateLine').onclick = () => {
    refreshSelection();
    generateSelected();
};
byId('lockLine').onclick = () => {
    remember();
    const l = currentLines()[selected];
    if (l.locked) {
        delete l.locked;
        delete l.lockedVoice;
    } else {
        l.lockedVoice = lineVoice(l, voices);
        l.locked = true;
    }
    refreshDraft();
    renderLines();
};
byId('insertBreak').onpointerdown = (e) => e.preventDefault();
byId('insertBreak').onclick = () => {
    refreshSelection();
    breakDialog();
};
byId('generate').onclick = generate;
byId('export').onclick = () => outputPanel();
byId('closeStudio').onclick = () => leaveProject('/audio-studio');
byId('closeDialog').onclick = closeModal;
dialog.addEventListener('cancel', () => stopAudio());
dialog.addEventListener('close', () => {
    if (!dialog.open) {
        byId('dialogBody').className = '';
    }
});
function scriptTag(line) {
    return (line.specialTag || roleNames[line.role]) + (line.tagState || '');
}
function scriptText(line) {
    return line.text.replace(/\r/g, '').replace(/\n/g, ' ').trim();
}
const fence = '```';
function cueStamp(seconds) {
    const ms = Math.round(seconds * 1000),
        time = Math.floor(ms / 1000);
    const fraction = String(ms % 1000)
        .padStart(3, '0')
        .replace(/0+$/, '');
    return (
        String(Math.floor(time / 60)).padStart(2, '0') +
        ':' +
        String(time % 60).padStart(2, '0') +
        (fraction ? '.' + fraction : '')
    );
}
function cueField(value) {
    return value.replace(/[\\)\]\r\n]/g, (c) => (c === '\r' ? '\\r' : c === '\n' ? '\\n' : '\\' + c));
}
function encodeTracks(tracks) {
    const blocks = [];
    let kind;
    for (const t of tracks) {
        if (t.type !== kind) {
            kind = t.type;
            blocks.push([fence + (kind === 'music' ? '音乐' : '音效')]);
        }
        blocks
            .at(-1)
            .push('[' + cueStamp(t.start) + '] (' + cueField(t.label) + ')[' + cueField(mediaNames.get(t.asset)) + ']');
    }
    return blocks.map((lines) => lines.concat(fence).join('\n')).join('\n\n');
}
function withGap(text, seconds) {
    return seconds ? '[#空白 ' + seconds + 's]\n' + text : text;
}
function encodeChapter(c) {
    const body = draft[c].map((line) => withGap(formatScriptRow(scriptTag(line), scriptText(line)), line.gap)).join('\n');
    return chapterHeader + [body, encodeTracks(mix[c].tracks)].filter(Boolean).join('\n\n');
}
function readCues(source) {
    const body = [],
        cues = [],
        assets = new Map([...mediaNames].map(([key, name]) => [name, key]));
    let type = '',
        atEnd = false;
    const unescape = (value) => value.replace(/\\(.)/g, (_, v) => (v === 'n' ? '\n' : v === 'r' ? '\r' : v));
    for (const [i, raw] of source.replace(/\r\n?/g, '\n').split('\n').entries()) {
        const value = raw.trim(),
            where = tr('第 ') + (i + 1) + tr(' 行');
        if (type && value === fence) {
            type = '';
            continue;
        }
        if (!type && (value === fence + '音效' || value === fence + '音乐')) {
            type = value === fence + '音效' ? 'sfx' : 'music';
            atEnd = true;
            continue;
        }
        if (!atEnd) {
            body.push(raw);
            continue;
        }
        if (!value) continue;
        if (!type) throw Error(where + tr('需要使用音效或音乐代码块，正文应放在代码块之前。'));
        const m = value.match(/^\[(\d+):([0-5]\d(?:\.\d{1,3})?)\]\s+\(((?:\\.|[^)\\])+)\)\[((?:\\.|[^\]\\])+)\]$/u);
        if (!m) throw Error(where + tr('应写成 [00:11] (爆炸音)[boom.mp3]。'));
        const start = Number(m[1]) * 60 + Number(m[2]),
            label = unescape(m[3]),
            file = unescape(m[4]),
            asset = assets.get(file);
        if (!Number.isSafeInteger(Math.round(start * 1000))) throw Error(where + tr('的起点超出范围。'));
        if (!asset) throw Object.assign(Error(where + tr('找不到音频文件「') + file + tr('」，请导入同名文件。')), { file });
        cues.push({ type, start, label, asset });
    }
    if (type) throw Error(tr('末尾的音轨代码块缺少结束标记 ') + fence + tr('。'));
    return { body: body.join('\n'), cues };
}
function applyCues(cues, old, next) {
    const remaining = new Set(old),
        matches = new Map();
    // Reserve exact matches before matching moved or renamed copies of the same sound.
    for (const fields of [
        ['type', 'asset', 'label', 'start'],
        ['type', 'asset', 'label'],
        ['type', 'asset'],
        ['type', 'label'],
    ]) {
        for (const cue of cues) {
            if (matches.has(cue)) continue;
            const match = Array.from(remaining).find((t) =>
                fields.every((k) => (k === 'start' ? cueStamp(t.start) === cueStamp(cue.start) : t[k] === cue[k])),
            );
            if (match) {
                matches.set(cue, match);
                remaining.delete(match);
            }
        }
    }
    const usedNames = new Set([...matches.values()].map((t) => t.name));
    const tracks = cues.map((cue) => {
        const previous = matches.get(cue);
        if (previous?.asset === cue.asset)
            return {
                ...previous,
                ...cue,
                start: cueStamp(previous.start) === cueStamp(cue.start) ? previous.start : cue.start,
            };
        const music = cue.type === 'music',
            root = music ? '音乐 ' : '音效 ';
        let name = previous?.name;
        if (!name) {
            let n = 1;
            while (usedNames.has(root + n)) n++;
            name = root + n;
            usedNames.add(name);
        }
        return {
            ...cue,
            id: previous?.id ?? next++,
            name,
            offset: 0,
            length: files.get(cue.asset).duration,
            volume: previous?.volume ?? (music ? 0.22 : 0.45),
            muted: previous?.muted ?? false,
        };
    });
    return { tracks, next };
}
// The text editor has no IDs. Match unchanged lines first so their pauses, locks and takes follow them.
function previousParagraphs(rows, old) {
    const matches = Array(rows.length).fill(-1),
        used = new Set();
    function matchKeys(oldKey, newKey) {
        const groups = new Map();
        old.forEach((line, i) => {
            if (used.has(i)) return;
            const key = oldKey(line);
            if (!groups.has(key)) groups.set(key, []);
            groups.get(key).push(i);
        });
        for (const queue of groups.values()) queue.reverse();
        rows.forEach((row, i) => {
            if (matches[i] !== -1) return;
            const j = groups.get(newKey(row))?.pop();
            if (j !== undefined) {
                matches[i] = j;
                used.add(j);
            }
        });
    }
    matchKeys(
        (l) => JSON.stringify([scriptTag(l), scriptText(l)]),
        (r) => JSON.stringify([r.tag, r.text]),
    );
    matchKeys(scriptText, (r) => r.text);
    // Within a same-sized edit between two anchors, retain the paragraph when its text was revised.
    for (let i = 0; i < rows.length;) {
        if (matches[i] !== -1) {
            i++;
            continue;
        }
        const start = i;
        while (i < rows.length && matches[i] === -1) i++;
        const left = start ? matches[start - 1] + 1 : 0,
            right = i < rows.length ? matches[i] : old.length;
        if (right - left !== i - start) continue;
        for (let k = start; k < i; k++) {
            const j = left + k - start;
            if (!used.has(j)) {
                matches[k] = j;
                used.add(j);
            }
        }
    }
    return matches;
}
const gapTag = /^\[#空白(?:\s|\]$)/u;
function decodeChapter(source, c) {
    const rows = [],
        missing = new Set(),
        activeNames = activeRoleNames(),
        knownNames = new Set(activeNames);
    let gapMs = 0,
        gapRow = 0;
    const { version: scriptVersion, lines: body } = readScriptHeader(source);
    body.forEach((raw, i) => {
        const value = raw.trim();
        if (!value) return;
        if (gapTag.test(value)) {
            const time = value.match(/^\[#空白\s+(\d+(?:\.\d{1,3})?)s\]$/u);
            if (!time)
                throw Error(tr('第 ') + (i + 1) + tr(' 行的间隔应单独写成 [#空白 1.5s]，时长用非负秒数，最多三位小数。'));
            gapMs += Math.round(Number(time[1]) * 1000);
            gapRow = i + 1;
            if ((gapMs * RATE) / 1000 > 0xffffffff) throw Error(tr('第 ') + gapRow + tr(' 行的间隔超出音频可表示的时长。'));
            return;
        }
        const row = parseScriptRow(value, knownNames, scriptVersion);
        if (!row) throw Error(tr('第 ') + (i + 1) + tr(' 行请写成 [@角色] 正文，每行只能指定一个角色。'));
        const { name } = row;
        const special = name === '?' || name === '音';
        if (!special && !knownNames.has(name)) missing.add(name);
        rows.push({ ...row, special, gap: gapMs / 1000, number: i + 1 });
        gapMs = 0;
        gapRow = 0;
    });
    if (gapRow) throw Error(tr('第 ') + gapRow + tr(' 行的间隔后需要一段正文。'));
    if (!rows.length) throw Error(tr('本章至少需要一行 [@角色] 正文。'));
    const names = [...activeNames, ...missing],
        old = draft[c],
        matches = previousParagraphs(rows, old);
    let next = nextId;
    const lines = rows.map((r, i) => {
        const prev = old[matches[i]],
            role = r.special ? 0 : names.indexOf(r.name);
        if (prev?.locked && (r.tag !== scriptTag(prev) || r.text !== scriptText(prev)))
            throw Error(tr('第 ') + r.number + tr(' 行已锁定，请先在可视化中解锁。'));
        const l = prev
            ? copy(prev)
            : { id: crypto.randomUUID().replaceAll('-', ''), role, text: r.text, ...paragraphDefaults() };
        if (r.gap) l.gap = r.gap;
        else delete l.gap;
        if (!prev || l.role !== role || l.specialTag !== (r.special ? r.name : undefined)) {
            l.role = role;
            delete l.defaultRole;
            delete l.voice;
            Object.assign(l, profiles[role] ? deliveryFor(role) : { roleVolume: 1, stability: 50 });
        }
        if (r.special) l.specialTag = r.name;
        else delete l.specialTag;
        if (r.suffix) l.tagState = r.suffix;
        else delete l.tagState;
        if (prev && r.tag !== scriptTag(prev)) delete l.take;
        if (prev && r.text !== scriptText(prev)) updateLineText(l, r.text);
        return l;
    });
    const kept = new Set(matches);
    if (old.some((l, i) => l.locked && !kept.has(i))) throw Error(tr('请先在可视化中解锁要移除的段落。'));
    return { lines, next, missing: [...missing], firstMissing: rows.find((r) => missing.has(r.name))?.number };
}
const rawKey = 'talebook-studio-markdown' + storageSuffix;
function keepRaw(value) {
    rawBackup = value;
    // A reload can precede the pending IndexedDB transaction. Keep the open tab's editor text synchronously.
    try {
        sessionStorage.setItem(rawKey, JSON.stringify(value));
    } catch {
        storageIssue();
    }
}
function restoreRaw() {
    try {
        const text = sessionStorage.getItem(rawKey);
        if (text !== null) rawBackup = JSON.parse(text);
    } catch {
        storageIssue();
    }
    if (rawBackup && !chapterOrder.includes(rawBackup.chapter)) keepRaw(null);
    if (rawBackup && /^# .+\n+## 有声书(?:\n|$)/.test(rawBackup.text.replaceAll('\r', ''))) {
        try {
            sessionStorage.setItem(rawKey + '-legacy', JSON.stringify(rawBackup));
        } catch {
            storageIssue();
            return;
        }
        keepRaw(null);
    }
    if (rawBackup && !rawBackup.format) {
        const tracks = encodeTracks(mix[rawBackup.chapter].tracks);
        keepRaw({ ...rawBackup, format: 2, text: tracks ? rawBackup.text + '\n\n' + tracks : rawBackup.text });
    }
    if (rawBackup?.format === 2) {
            const old = draft[rawBackup.chapter],
                names = new Set(activeRoleNames()),
            lines = rawBackup.text.split('\n'),
            rows = [];
        // Older drafts kept gaps only on the visual paragraphs. Preserve even unfinished source edits.
        if (old.some((l) => l.gap)) {
            let explicit = false;
            for (const [index, line] of lines.entries()) {
                const value = line.trim();
                if (value.startsWith(fence)) break;
                if (gapTag.test(value)) {
                    explicit = true;
                    continue;
                }
                const match = parseScriptRow(value, names);
                if (match) {
                    rows.push({ index, tag: match.tag, text: match.text, explicit });
                    explicit = false;
                }
            }
            previousParagraphs(rows, old).forEach((j, i) => {
                const { index, explicit } = rows[i];
                if (!explicit) lines[index] = withGap(lines[index], old[j]?.gap);
            });
        }
        keepRaw({ ...rawBackup, format: 3, text: lines.join('\n') });
    }
}
function setSourceDirty(changed) {
    rawDirty = changed;
    const frozen = changed || !!generating;
    for (const element of [
        byId('sidebar'),
        byId('chapterNav'),
        document.querySelector('.rail'),
        document.querySelector('.timeline'),
        byId('generate'),
        byId('export'),
        document.querySelector('.app-tools'),
        byId('chapterJump'),
    ])
        element.inert = frozen;
    byId('applySource').disabled = !changed;
    byId('resetSource').disabled = !changed;
}
function sourceError(message = '') {
    byId('sourceError').textContent = message;
    byId('sourceText').setAttribute('aria-invalid', String(!!message));
}
function syncSource() {
    if (!markdownMode || rawDirty) return;
    byId('rawChapterTitle').textContent = chapterNames[chapter];
    byId('sourceText').value = encodeChapter(chapter);
    sourceError();
    byId('addSourceRoles').hidden = true;
    setSourceDirty(false);
    byId('importReference').hidden = true;
    try {
        const old = JSON.parse(sessionStorage.getItem(rawKey + '-legacy') || 'null');
        byId('legacyRaw').hidden = old?.chapter !== chapter;
        if (old?.chapter === chapter) byId('legacyText').value = old.text;
    } catch {
        byId('legacyRaw').hidden = true;
    }
}
function applySource(addMissing = false) {
    if (!rawDirty) return true;
    const field = byId('sourceText');
    try {
        const { body, cues } = readCues(field.value);
        const result = decodeChapter(body, chapter),
            id = currentLines()[selected]?.id;
        const mixEdit = applyCues(cues, mix[chapter].tracks, result.next);
        if (result.missing.length && addMissing !== true) {
            byId('addSourceRoles').hidden = false;
            throw Error(tr('第 ') + result.firstMissing + tr(' 行引用了角色表中尚未定义的角色：') + result.missing.join(locale === 'zh-CN' ? '、' : ', '));
        }
        remember();
        for (const name of result.missing) {
            roleNames.push(name);
            voices.push(defaultVoice());
            profiles.push(roleProfile());
        }
        draft[chapter] = result.lines;
        mix[chapter].tracks = mixEdit.tracks;
        nextId = mixEdit.next;
        selected = Math.max(
            0,
            result.lines.findIndex((l) => l.id === id),
        );
        cast = currentLines()[selected].role;
        setSourceDirty(false);
        keepRaw(null);
        refreshDraft();
        render();
        checkpoint();
        sayStatus(tr('本章剧本已应用'));
        return true;
    } catch (e) {
        sourceError(tr(e.message));
        const importer = byId('importReference');
        importer.hidden = !e.file;
        importer.dataset.file = e.file || '';
        field.focus();
        return false;
    }
}
function setEditorMode(raw) {
    if (!raw && !applySource()) return;
    selectedRoleClips.clear();
    markdownMode = raw;
    stopAudio();
    document.querySelector('.paper').hidden = raw;
    byId('rawEditor').hidden = !raw;
    byId('visualTools').hidden = raw;
    byId('modeVisual').setAttribute('aria-pressed', String(!raw));
    byId('modeMarkdown').setAttribute('aria-pressed', String(raw));
    if (raw) {
        syncSource();
        byId('sourceText').focus();
    } else {
        renderLines();
        byId('modeVisual').focus();
    }
    syncSpeakerCheck();
}
byId('modeVisual').onclick = () => setEditorMode(false);
byId('modeMarkdown').onclick = () => setEditorMode(true);
byId('addSourceRoles').onclick = () => applySource(true);
byId('applySource').onclick = () => applySource();
byId('resetSource').onclick = () => {
    if (!rawDirty) return;
    const body = modal(tr('放弃本章的修改？'));
    body.append(el('p', null, tr('将恢复到上次应用的剧本，未应用的修改会丢失。')));
    action(tr('取消'), closeModal).focus();
    action(tr('放弃修改'), () => {
        closeModal();
        keepRaw(null);
        setSourceDirty(false);
        syncSource();
        checkpoint();
        byId('sourceText').focus();
    }, true);
};
byId('importReference').onclick = () => byId('referenceFile').click();
byId('referenceFile').onchange = async (e) => {
    const file = e.target.files[0],
        expected = byId('importReference').dataset.file;
    e.target.value = '';
    if (!file) return;
    if (file.name !== expected) {
        sourceError(tr('请选择引用的文件「{0}」。', expected));
        return;
    }
    try {
        await importMedia(file);
        applySource();
    } catch {
        sourceError(tr('不能解码这个音频，请选择可播放的文件。'));
    }
};
byId('sourceText').oninput = (e) => {
    byId('importReference').hidden = true;
    byId('addSourceRoles').hidden = true;
    const edited = e.target.value !== encodeChapter(chapter);
    setSourceDirty(edited);
    syncSpeakerCheck();
    keepRaw(edited ? { chapter, text: e.target.value, format: 4 } : null);
    sourceError();
    checkpoint();
};
byId('sourceText').onkeydown = (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault();
        applySource();
    }
};

byId('paragraphSettings').onclick = () => showPanel('paragraph');
byId('newChapter').onclick = () => chapterTitleForm();
byId('navMenu').onclick = (e) => chapterMenu(chapter, e.currentTarget);
const resizeGrip = byId('timelineGrip'),
    drawer = byId('trackDrawer');
function drawerHeight(h) {
    drawer.hidden = false;
    const max = Math.max(
        70,
        Math.min(
            Math.floor(innerHeight * 0.56),
            byId('trackGrid').offsetHeight + drawer.offsetHeight - drawer.clientHeight,
        ),
    );
    const value = Math.max(70, Math.min(max, Math.round(h)));
    drawer.style.setProperty('--track-limit', value + 'px');
    resizeGrip.setAttribute('aria-valuenow', value);
    resizeGrip.setAttribute('aria-valuemax', max);
}
let resizeY, resizeH;
resizeGrip.onpointerdown = (e) => {
    if (e.button !== 0) return;
    resizeY = e.clientY;
    resizeH = drawer.offsetHeight;
    resizeGrip.setPointerCapture(e.pointerId);
};
resizeGrip.onpointermove = (e) => {
    if (resizeGrip.hasPointerCapture(e.pointerId)) drawerHeight(resizeH + resizeY - e.clientY);
};
resizeGrip.onkeydown = (e) => {
    if (['ArrowUp', 'ArrowDown'].includes(e.key)) {
        e.preventDefault();
        drawerHeight(drawer.offsetHeight + (e.key === 'ArrowUp' ? 16 : -16));
    }
};
const chapterPref = 'talebook-studio-chapters' + storageSuffix;
function setChaptersOpen(open) {
    byId('chapterNav').hidden = !open;
    byId('openChapters').hidden = open;
    for (const id of ['chapterJump', 'openChapters', 'closeChapters'])
        byId(id).setAttribute('aria-expanded', String(open));
}
function toggleChapters(open) {
    setChaptersOpen(open);
    try {
        localStorage.setItem(chapterPref, open ? 'open' : 'closed');
    } catch {}
    if (open) byId('chapterList').querySelector('[aria-current=true]')?.focus({ preventScroll: true });
    else byId('openChapters').focus({ preventScroll: true });
}
try {
    setChaptersOpen(localStorage.getItem(chapterPref) !== 'closed');
} catch {
    setChaptersOpen(true);
}
byId('openChapters').onclick = () => toggleChapters(true);
byId('chapterJump').onclick = () => {
    clearTool();
    if (studioTab !== 'editor') studioView('editor', true);
    if (panel === 'tools') showPanel('tools');
    toggleChapters(true);
};
byId('closeChapters').onclick = () => toggleChapters(false);
byId('undo').onclick = () => undoMove(undoStack, redoStack);
byId('redo').onclick = () => undoMove(redoStack, undoStack);
document
    .querySelectorAll('[data-panel]')
    .forEach(
        (b) =>
            (b.onclick = () =>
                b.dataset.panel === 'roles' && detailRole !== null ? backToRoles() : showPanel(b.dataset.panel)),
    );
document.querySelectorAll('[data-symbol]').forEach((n) => n.append(icon(n.dataset.symbol)));
byId('play').onclick = () => {
    if (playback?.kind === 'draft') stopAudio();
    else {
        if (cursor >= spanSeconds - 0.01) cursor = 0;
        playDraft();
    }
};
byId('prev').onclick = () => {
    selectLine(selected - 1);
    focusLine(selected);
};
byId('next').onclick = () => {
    selectLine(selected + 1);
    focusLine(selected);
};
byId('playOptions').onclick = playbackOptions;
byId('speed').onclick = () => {
    stopAudio();
    const rates = [1, 1.25, 1.5, 0.75];
    rate = rates[(rates.indexOf(rate) + 1) % rates.length];
    byId('speed').textContent = (rate === 1 ? '1.0' : rate) + '×';
};
byId('addTrack').onclick = addTrack;
byId('zoom').oninput = (e) => {
    zoomScale = +e.target.value;
    renderTrack();
};
for (const [id, delta] of [
    ['zoomIn', 12],
    ['zoomOut', -12],
])
    byId(id).onclick = () => {
        const z = byId('zoom');
        z.value = zoomScale + delta;
        zoomScale = +z.value;
        renderTrack();
    };
byId('collapse').onclick = () => {
    const a = byId('trackDrawer');
    a.hidden = !a.hidden;
    byId('collapse').setAttribute('aria-label', a.hidden ? tr('展开时间轴') : tr('收起时间轴'));
    if (!a.hidden) renderTrack();
};
document.addEventListener('keydown', (e) => {
    if (
        screenName !== 'studio' ||
        studioTab !== 'editor' ||
        !toolPage.hidden || dialog.open || byId('callLog').open ||
        generating ||
        e.target.closest('#rawEditor,#voiceTagMenu,.role-form,.role-search,.prompt-field')
    )
        return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
        e.preventDefault();
        e.shiftKey ? byId('redo').click() : byId('undo').click();
    }
    if (e.code === 'Space' && !e.target.isContentEditable && !e.repeat && !['TEXTAREA', 'INPUT', 'SELECT', 'BUTTON', 'A'].includes(e.target.tagName)) {
        e.preventDefault();
        byId('play').click();
    }
});
window.addEventListener('resize', () => {
    if (screenName === 'studio') {
        renderTrack();
    }
});

let screenName = 'detail',
    firstPhase = 'new',
    creationMode = 'advanced';
function entryPage(screen) {
    stopAudio();
    screenName = screen;
    window.frameElement?.dispatchEvent(new CustomEvent('studio-view', { detail: screen }));
    byId('entry').dataset.screen = screen;
    byId('entry').hidden = false;
    document.querySelector('.shell').hidden = true;
    const body = byId('entryBody');
    const nav = el('div', 'wizard-nav');
    const leave = fromStudio ? () => leaveProject('/audio-studio') : returnToBook;
    const back = button(fromStudio ? tr('有声书工作室') : tr('书籍详情'), 'back', leave, 'right');
    const close = button('', 'icon-btn', leave, 'x');
    close.setAttribute('aria-label', tr('关闭'));
    close.title = tr('关闭');
    nav.append(back, close);
    body.replaceChildren(nav);
    body.classList.add('wizard');
    window.scrollTo(0, 0);
    return body;
}
function stepBar(labels, active, changeMode) {
    const nav = el('div', 'steps');
    labels.forEach((label, i) => {
        if (i) nav.append(icon('right'));
        const editable = i === 0 && changeMode;
        const step = el(editable ? 'button' : 'span', i === active ? 'now' : '');
        step.append(el('b', null, i + 1), label);
        if (editable) {
            step.title = tr('修改制作方式');
            step.setAttribute('aria-label', step.title);
            step.onclick = changeMode;
        }
        nav.append(step);
    });
    return nav;
}
function sourceBook() {
    const row = el('div', 'source-book'),
        text = el('div');
    text.append(
        el('strong', null, bookName),
        el(
            'small',
            null,
            [
                metadata.author,
                (source?.available_formats || source?.files?.map((f) => f.format) || []).join(' / '),
                originalTitles.length ? tr('原书 ') + originalTitles.length + tr(' 章') : '',
            ]
                .filter(Boolean)
                .join(' · '),
        ),
    );
    row.append(coverArt({ title: bookName, cover: source?.img || source?.thumb }), text, icon('check'));
    return row;
}
function returnToBook() {
    return leaveProject('/book/' + projectId);
}
function creationFooter(...actions) {
    const foot = el('div', 'wizard-foot');
    foot.append(...actions);
    return foot;
}
function showUnavailable(reason) {
    const body = entryPage('setup');
    const messages = {
        'format.not_supported': tr('这本书需要先转换为 EPUB，才能创建有声书。'),
        'disk.low': tr('可用磁盘空间不足，请清理空间后重试。'),
        disabled: tr('有声书功能当前未启用。'),
        permission: tr('当前账号不能创建这本书的有声书。'),
    };
    body.append(el('h1', null, tr('创建有声书')), sourceBook());
    body.append(el('p', 'intro', messages[reason] || tr('当前状态暂不能创建有声书。')));
    if (reason === 'format.not_supported')
        body.append(creationFooter(button(tr('转换为 EPUB 后创建'), 'btn primary', () => navigate('/book/' + projectId + '?convert=epub'))));
}
function setup() {
    firstPhase = 'setup';
    checkpoint();
    const body = entryPage('setup');
    body.append(el('h1', null, tr('创建有声书')), sourceBook());
    const form = el('fieldset', 'mode-options');
    form.append(el('legend', null, tr('制作方式')));
    const modes = [
        ['advanced', tr('高级制作'), tr('确认角色与音色，逐段校对后生成。')],
        ['quick', tr('快速制作'), tr('使用默认配音，直接生成整本。')],
    ];
    for (const [id, name, desc] of modes) {
        const label = el('label', 'mode-option'),
            radio = el('input');
        radio.type = 'radio';
        radio.name = 'mode';
        radio.value = id;
        radio.checked = creationMode === id;
        radio.onchange = () => {
            creationMode = id;
            const submit = byId('createJob');
            submit.textContent = id === 'advanced' ? tr('开始识别角色') : tr('开始生成整本');
        };
        label.append(radio, el('strong', null, name), el('small', null, desc));
        form.append(label);
    }
    const submit = button(creationMode === 'advanced' ? tr('开始识别角色') : tr('开始生成整本'), 'btn primary', () => {
        submit.disabled = true;
        beginCreation().catch((e) => {
            submit.disabled = false;
            sayStatus(e.message);
        });
    });
    submit.id = 'createJob';
    body.append(form);
    if (voiceCatalog.some((v) => modelIndex(v.engine) >= 2)) {
        const billing = el('p', 'inspector-note');
        billing.setAttribute('role', 'status');
        const select = settingsSelect(tr('项目语音模型'), modelOptions(voiceCatalog, models), projectSettings.model, (value) => {
            projectSettings.model = value;
            billing.textContent = cloudNotice(value);
        });
        select.classList.add('creation-model');
        billing.textContent = cloudNotice(projectSettings.model);
        body.append(select, billing);
    }
    body.append(creationFooter(submit));
}
function inspection() {
    const body = entryPage('inspection');
    body.append(
        stepBar([tr('制作方式'), tr('确认角色'), tr('校对剧本')], 1),
        el('h1', null, tr('正在识别角色')),
        sourceBook(),
    );
    const card = el('div', 'job-progress'),
        p = el('div', 'progress-host');
    p.setAttribute('aria-label', tr('识别角色中'));
    card.append(el('p', 'intro', tr('正在按章节整理旁白与对白。')), p);
    body.append(card);
    window.frameElement?.dispatchEvent(new CustomEvent('studio-progress', { detail: p }));
}
let previewJob = null;
const previewVoices = new Map();
const previewProfiles = new Map();
function casting(preview) {
    firstPhase = 'cast';
    if (preview) {
        previewJob = remote.jobs[0].id;
        castAnchor = null;
        previewVoices.clear();
        previewProfiles.clear();
        baseCharacters = preview.characters;
        roleNames = baseCharacters.map((r) => r.name);
        profiles = baseCharacters.map((r) => roleProfile(r));
        projectSettings.model = modelIndex(engineForJob());
        installVoices({}, preview.language);
        cast = Math.min(1, roleNames.length - 1);
    }
    const body = entryPage('cast');
    body.append(
        stepBar([tr('制作方式'), tr('确认角色'), tr('校对剧本')], 1, preview ? null : setup),
        el('h1', null, tr('确认角色与音色')),
        el(
            'p',
            'intro',
            tr('已从《{0}》的 {1} 章中识别出 {2} 位角色。', bookName,
                preview?.chapter_count ?? chapterOrder.length, activeRoleNames().filter(Boolean).length),
        ),
    );
    const box = el('div', 'casting'),
        list = el('div', 'cast-list'),
        info = el('section', 'cast-detail');
    const sidebar = el('div', 'cast-picker');
    const shared = profiles.map((profile) => profile.description?.startsWith('共用音色'));
    const sharedCount = shared.filter(Boolean).length;
    if (roleNames.length > 8 || sharedCount) {
        const search = el('input', 'cast-search');
        search.type = 'search';
        search.placeholder = tr('搜索角色');
        search.setAttribute('aria-label', tr('搜索角色'));
        sidebar.append(search);
        const filter = button(tr('共用音色 · ') + sharedCount, 'cast-filter', () => {
            filter.setAttribute('aria-pressed', String(filter.getAttribute('aria-pressed') !== 'true'));
            applyFilter();
        });
        filter.setAttribute('aria-pressed', 'false');
        if (sharedCount) sidebar.append(filter);
        const empty = el('p', 'cast-empty', tr('没有匹配的角色'));
        empty.hidden = true;
        sidebar.append(empty);
        const applyFilter = () => {
            const term = search.value.trim().toLowerCase();
            const sharedOnly = filter.getAttribute('aria-pressed') === 'true';
            let first;
            for (const row of list.children) {
                const i = Number(row.dataset.role);
                row.hidden = (sharedOnly && !shared[i]) || !roleLabel(i).toLowerCase().includes(term);
                if (!row.hidden) first ??= i;
            }
            list.scrollTop = 0;
            empty.hidden = first !== undefined;
            info.hidden = first === undefined;
            stopAudio();
            if (first !== undefined) show(first);
        };
        search.oninput = applyFilter;
    }
    sidebar.append(list);
    box.append(sidebar, info);
    body.append(box);
    roleNames.forEach((name, i) => {
        if (profiles[i].removed) return;
        const b = button('', 'item', () => {
            stopAudio();
            show(i);
        });
        b.dataset.role = String(i);
        b.setAttribute('aria-current', 'false');
        b.title = roleLabel(i);
        b.append(roleAvatar(i), el('span', 'cast-name', roleLabel(i)));
        list.append(b);
    });
    function show(r) {
        cast = r;
        info.replaceChildren();
        info.scrollTop = 0;
        list.querySelector('[aria-current="true"]')?.setAttribute('aria-current', 'false');
        const entry = list.querySelector('[data-role="' + r + '"]');
        if (!entry) return;
        entry.setAttribute('aria-current', 'true');
        function change(property, value) {
            profiles[r][property] = value;
            if (preview) {
                const name = roleNames[r];
                previewProfiles.set(name, { ...previewProfiles.get(name), [property]: value });
            } else checkpoint();
        }
        const identity = el('div', 'role-identity');
        const details = el('details', 'cast-attributes');
        const summary = el('summary');
        function describe() {
            const p = profiles[r];
            summary.textContent = [p.position, p.gender, p.age_group, p.region === '未知' ? tr('地域未知') : p.region]
                .filter(Boolean).map((value) => tr(value)).join(' · ');
        }
        describe();
        summary.setAttribute('aria-label', tr('编辑角色资料'));
        const traits = roleAttributes(r);
        traits.onchange = (event) => {
            change(event.target.name, event.target.value);
            describe();
        };
        details.append(summary, traits);
        const heading = el('div');
        heading.append(el('h2', null, roleLabel(r)), details);
        identity.append(avatarPicker(r, (id) => {
            change('avatar', id);
            entry.firstElementChild.replaceWith(roleAvatar(r));
        }), heading);
        const delivery = el('div', 'cast-delivery');
        const speed = roleChoice('speed', tr('语速'), speedChoices, profiles[r].speed);
        speed.onchange = (event) => {
            stopAudio();
            change('speed', event.target.value);
        };
        delivery.append(
            makeSelect(
                tr('全书音色'),
                voiceLabels(),
                voices[r],
                (v) => {
                    voices[r] = v;
                    if (preview) previewVoices.set(roleNames[r], voiceOptions[v]);
                    else checkpoint();
                    stopAudio();
                },
                'firstVoice',
            ),
            speed,
        );
        const samples = preview ? (preview.samples[roleNames[r]] || []).filter(([, text]) => text.trim()).slice(0, 2) : [];
        if (!preview) {
            for (const n of chapterOrder) {
                const line = draft[n].find((l) => !l.heading && l.role === r && l.text.trim());
                if (line) samples.push([chapterNames[n], line.text]);
                if (samples.length === 2) break;
            }
        }
        info.append(
            identity, delivery,
            ...(projectSettings.model >= 2 ? [promptField('role', { role: r, castChange: change })] : []),
            castPreviewButton(r, samples),
            el('p', null, profiles[r].description?.startsWith('共用音色')
                ? profileDescription(profiles[r].description) + tr('。单独更换不会影响其他角色。')
                : tr('这个音色用于该角色在全书中的所有段落。')),
            el('h3', 'section-label', tr('书中对白')),
        );
        for (const [title, text] of samples) {
            const quote = el('div', 'quote');
            quote.append(el('small', null, title), el('span', null, text));
            info.append(quote);
        }
        if (!samples.length) info.append(el('p', null, tr('暂无对白示例')));
    }
    show(Math.min(cast, roleNames.length - 1));
    const next = button(tr('继续校对剧本'), 'btn primary', async () => {
        stopAudio();
        if (preview) {
            next.disabled = true;
            note.textContent = tr('正在载入剧本…');
            try {
                const state = await api(baseApi());
                if (state.jobs[0]?.id !== previewJob || !state.draft || state.revision !== remote.revision)
                    throw Error(tr('项目已更新，请重新载入'));
                await showProject(state, true);
            } catch (e) {
                next.disabled = false;
                note.textContent = e.message;
            }
            return;
        }
        firstPhase = 'script';
        checkpoint();
        openStudio(chapterOrder[0], 0);
        flushDraft(true).catch((e) => sayStatus(e.message));
    }, 'right');
    const note = el('span', 'intro', '');
    if (preview) {
        next.id = 'castContinue';
        next.disabled = !!generating;
        note.id = 'castProgress';
        note.setAttribute('role', 'status');
        if (generating) note.textContent = tr('正在整理剧本，可先试听和选择音色。');
    }
    body.append(creationFooter(note, next));
}
function openStudio(c = chapter, i = selected) {
    if (!/^#(?:studio|editor)(?:$|\/(?:roles|tools)\/)/.test(location.hash))
        history.replaceState(null, '', '#studio');
    if (rawBackup && chapterOrder.includes(rawBackup.chapter)) c = rawBackup.chapter;
    if (!chapterOrder.includes(c)) c = chapterOrder[0];
    document.title = (metadata.title || bookName) + tr(' · 有声书工作室');
    parent.postMessage({ type: 'studio-title', title: document.title }, location.origin);
    screenName = 'studio';
    window.frameElement?.dispatchEvent(new CustomEvent('studio-view', { detail: 'editor' }));
    byId('entry').hidden = true;
    byId('entryBody').replaceChildren();
    document.querySelector('.shell').hidden = false;
    studioView('editor');
    roleScope = 'chapter';
    roleQuery = '';
    detailRole = null;
    goTo(c, i);
    if (rawBackup) {
        setEditorMode(true);
        byId('sourceText').value = rawBackup.text;
        setSourceDirty(true);
    }
    if (!version) byId('edition').textContent = tr('首次制作 · 全书');
}
let pendingAuditions = new Map(),
    pollTimer,
    exportStore;
const baseApi = () => '/book/' + projectId + '/audio-studio';
const statusNames = {
    pending: tr('排队中'),
    queued: tr('排队中'),
    inspecting: tr('识别中'),
    awaiting_review: tr('待校对'),
    generating: tr('生成中'),
    finalizing: tr('正在整理成品'),
    completed: tr('已完成'),
    failed: tr('失败'),
    cancelled: tr('已中断'),
    cancelling: tr('正在取消'),
    paused: tr('已暂停'),
};
const isWorking = (j) =>
    j && ['pending', 'queued', 'inspecting', 'generating', 'finalizing', 'cancelling'].includes(j.status);
const engineForJob = () => remote?.jobs?.[0]?.config?.engine || 'edgetts';
function showError(error) {
    const body = modal(tr('有声书工作室'));
    body.append(el('p', null, error.message || tr('无法打开工作室。')));
    action(tr('返回工作室'), () => navigate('/audio-studio'));
    action(tr('重新载入'), () => location.reload(), true);
}
function storageIssue() {
    sayStatus(tr('浏览器无法暂存当前操作。'));
}
async function uploadBuffer(buffer) {
    return (await api(baseApi() + '/assets', 'POST', await encodeFile(buffer, 'wav'))).asset;
}
function historyState() {
    return Array.from(takes, ([key, items]) => [
        key,
        items.filter((item) => item.asset).map(({ buffer, when, ...item }) => ({ ...item, when: +when })),
    ]);
}
function serialize() {
    return toDocument(remote.draft, {
        names: roleNames,
        profiles,
        characters: baseCharacters,
        voices,
        voiceOptions,
        settings: projectSettings,
        meta: metadata,
        assets,
        order: chapterOrder,
        titles: chapterNames,
        lines: draft,
        mixes: mix,
        sources,
        mediaNames,
        history: historyState(),
        savedAt,
        engine: engines[projectSettings.model],
        phase: firstPhase,
        signature,
    });
}
function checkpoint() {
    if (toneReview?.status === 'ready' && toneReview.run !== toneSeen) {
        clearTimeout(badgeTimer);
        badgeTimer = setTimeout(toneBadge, 250);
    }
    if (!hasDraft || conflict) return;
    savePending = true;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => flushDraft().catch((e) => sayStatus(e.message)), 650);
}
async function persist() {
    if (pendingAuditions.size) await Promise.all([...pendingAuditions.values()]);
    if (!hasDraft || conflict) {
        if (conflict) throw Error(tr('草稿已被另一窗口修改，请保留当前修改后重新载入。'));
        return;
    }
    for (const k of chapterOrder)
        for (const track of mix[k].tracks) {
            const name = mediaNames.get(track.asset) || track.asset;
            if (!assets[name] && files.has(track.asset)) assets[name] = await uploadBuffer(files.get(track.asset));
        }
    const doc = serialize(),
        fingerprint = JSON.stringify(doc);
    if (fingerprint !== lastSaved) {
        try {
            const result = await api(baseApi(), 'PATCH', { revision, draft: doc });
            revision = result.revision;
            lastSaved = fingerprint;
        } catch (error) {
            if (error.code === 'revision.conflict') conflict = true;
            byId('saveStatus').textContent = tr('未保存');
            throw error;
        }
    }
    savePending = JSON.stringify(serialize()) !== lastSaved;
    if (!savePending) byId('saveStatus').textContent = tr('草稿已保存');
}
function flushDraft() {
    clearTimeout(saveTimer);
    saveTask = saveTask.catch(() => {}).then(persist);
    return saveTask;
}
async function materialize(c, whole) {
    const vm = [...voices];
    for (const k of selectedScope(c, whole))
        for (const row of draft[k]) {
            const needs =
                row.recording ||
                row.clean ||
                row.breaks?.length ||
                row.cuts?.length ||
                row.voice != null ||
                row.lockedVoice != null ||
                (row.model != null && row.model !== projectSettings.model) ||
                (row.stability ?? 50) !== 50 ||
                (row.volume ?? 1) !== 1 ||
                (row.roleVolume ?? 1) !== 1 ||
                row.fadeIn ||
                row.fadeOut;
            const sig = signature(row, vm);
            if (!needs || (row.processedAsset && row.processedSignature === sig)) continue;
            let b = await spoken(row, vm, k);
            const volume = (row.volume ?? 1) * (row.roleVolume ?? 1);
            if (volume !== 1 || row.fadeIn || row.fadeOut) {
                const offline = new OfflineAudioContext(b.numberOfChannels, b.length, b.sampleRate);
                const node = offline.createBufferSource(),
                    gain = offline.createGain();
                node.buffer = b;
                node.connect(gain).connect(offline.destination);
                const attack = Math.min(row.fadeIn || 0, b.duration),
                    release = Math.min(row.fadeOut || 0, b.duration - attack);
                gain.gain.setValueAtTime(attack ? 0 : volume, 0);
                if (attack) gain.gain.linearRampToValueAtTime(volume, attack);
                if (release) {
                    gain.gain.setValueAtTime(volume, b.duration - release);
                    gain.gain.linearRampToValueAtTime(0, b.duration);
                }
                node.start();
                b = await offline.startRendering();
            }
            const asset = await uploadBuffer(b);
            if (signature(row, vm) !== sig) throw Error(tr('朗读设置已更改，请重新生成。'));
            row.processedAsset = asset;
            row.processedSignature = sig;
        }
}
function setBook(book) {
    source = book;
    bookName = book?.title || remote?.title || '';
    metadata.title = bookName;
    metadata.author = book?.author || book?.authors?.join?.('、') || '';
    originalTitles = [];
    Object.assign(defaultMetadata, metadata);
}
function voiceName(id, model = projectSettings.model) {
    return voiceTitle(voiceOptions[id], model) || tr('自动选角');
}
function voiceLabels(model = projectSettings.model) {
    return voiceOptions.map((option, id) => {
        if (!matchesVoice(option, model, voiceLanguage.code)) return null;
        const title = voiceName(id, model);
        return model !== 0 ? title : localeLabel(option.locale) + ' · ' + title;
    });
}
function defaultVoice(gender, deep = false, model = projectSettings.model, role = 0) {
    const candidates = voiceOptions.filter((v) => matchesVoice(v, model, voiceLanguage.code));
    if (model >= 2) {
        const matching = candidates.filter((v) => v.gender === gender);
        const pool = matching.length ? matching : candidates;
        return pool.length ? voiceOptions.indexOf(pool[role % pool.length]) : -1;
    }
    const preferred = model === 1
        ? (gender === '女' ? 'Vivian' : deep ? 'Dylan' : 'Ryan')
        : (gender === '女' ? 'zh-CN-XiaoxiaoNeural' : deep ? 'zh-CN-YunjianNeural' : 'zh-CN-YunyangNeural');
    const best = candidates.find((v) => v[engines[model]] === preferred)
        || candidates.find((v) => v.gender === gender) || candidates[0];
    return voiceOptions.indexOf(best);
}
function installVoices(settings, language) {
    const engine = engines[projectSettings.model];
    const { items, ...info } = bookVoices(voiceCatalog, language || source?.language, settings.voiceOptions);
    voiceOptions = items;
    voiceLanguage = info;
    for (const r of baseCharacters)
        for (const [key, id] of Object.entries(r.voice_overrides || {})) {
            if (id && !voiceOptions.some((o) => o[key] === id))
                voiceOptions.push({ name: id, [key]: id, locale: id.split('-').slice(0, -1).join('-') });
        }
    voices = roleNames.map((name, i) => {
        const saved = settings.voices?.[i];
        if (voiceOptions[saved] && matchesVoice(voiceOptions[saved], projectSettings.model, info.code)) return saved;
        const id = baseCharacters[i]?.voice_overrides?.[engine];
        const match = id ? voiceOptions.findIndex((v) => v[engine] === id && matchesVoice(v, projectSettings.model, info.code)) : -1;
        return match >= 0 ? match : defaultVoice(baseCharacters[i]?.gender, i !== 0, projectSettings.model, i);
    });
}
function installDraft(doc) {
    const e = toEditor(doc);
    savedAt = e.settings.savedAt || null;
    roleNames = e.names;
    profiles = e.profiles;
    baseCharacters = e.characters;
    chapterOrder = e.order;
    chapterNames = e.titles;
    originalTitles = [...chapterNames];
    sources = e.sources;
    draft = e.lines;
    mix = e.mixes;
    assets = { ...doc.assets };
    metadata = e.metadata;
    Object.assign(defaultMetadata, metadata);
    const engine = engineForJob();
    projectSettings = { ...initialSettings, model: modelIndex(engine), ...e.settings.settings };
    installVoices(e.settings, doc.language);
    releasedOrder = [...chapterOrder];
    releasedTitles = [...chapterNames];
    publishedAudio = draft.map((lines) => chapterAudioState(lines));
    releasedMix = copy(mix);

    chapter = chapterOrder[0];
    selected = 0;
    cast = Math.min(roleNames.length - 1, 1);
    const ids = mix.filter(Boolean).flatMap((m) => m?.tracks.map((t) => Number(t.id) || 0) || []);
    nextId = Math.max(0, ...ids) + 1;
    for (const name of Object.keys(assets)) mediaNames.set(name, name);
    return e;
}
async function restoreAssets(e) {
    demoAsset('sfx');
    demoAsset('music');
    files.set('boom', await decodeUrl(new URL('./boom.mp3', location.href).href));
    const needed = new Set([
        ...mix.flatMap((m) => m?.tracks.map((t) => t.asset) || []),
        ...draft.flatMap((rows) => (rows || []).map((l) => l.recording).filter(Boolean)),
    ]);
    await Promise.all(
        [...needed].map(async (name) => {
            if (assets[name]) files.set(name, await decodeUrl(assetUrl(projectId, assets[name])));
        }),
    );
    for (const [key, items] of e.settings.history || []) {
        const records = [];
        for (const item of items) {
            const buffer = await decodeUrl(assetUrl(projectId, item.asset));
            const record = { ...item, buffer, when: new Date(item.when) };
            records.push(record);
            ready.add(key + '/' + record.sig);
            if (
                record.sig ===
                signature(draft[Number(key.split('/')[0])]?.find((l) => key.endsWith('/' + l.id)) || {}, voices)
            )
                chosenTake.set(key, record);
        }
        takes.set(key, records);
    }
}
function makeRemoteEdition(v, detail) {
    const e = toEditor(detail.snapshot);
    return {
        id: v.id,
        version: v.revision_number,
        jobId: remote.jobs.find((j) => j.edition_id === v.id)?.id,
        reason: selectedChapter(remote.jobs.find((j) => j.edition_id === v.id)) ? tr('单章生成') : tr('整本生成'),
        statusAtServer: v.status,
        at: v.updated_at,
        order: e.order,
        titles: e.titles,
        lines: e.lines,
        mix: e.mixes,
        voices: e.settings.voices || voices,
        cast: JSON.stringify([e.names, e.profiles]),
        metadata: e.metadata,
        settings: e.settings.settings || {},
        files: detail.chapters,
        download: detail.download_url,
    };
}
function selectedChapter(job) {
    return Number(job?.data?.revision?.chapter_number || job?.chapter_selection) || null;
}
async function syncServer(state) {
    state = state || (await api(baseApi() + '?status=1'));
    if (!state.draft && remote) state.draft = remote.draft;
    remote = state;
    const versions = state.versions
        .filter((v) => ['ready', 'published', 'historical', 'partial'].includes(v.status))
        .reverse();
    const entries = await Promise.all(
        versions.map(async (v) => {
            if (!editionCache.has(v.id)) editionCache.set(v.id, await api('/audio/' + v.id + '/studio-version'));
            return makeRemoteEdition(v, editionCache.get(v.id));
        }),
    );
    releaseHistory.splice(0, releaseHistory.length, ...entries);
    const active = entries.find((e) => e.statusAtServer === 'published');
    version = active?.version || 0;
    if (active) {
        const castProfiles = JSON.parse(active.cast)[1];
        publishedAudio = active.lines.map((lines) => chapterAudioState(lines, castProfiles, active.settings));
        releasedMix = active.mix;
        releasedOrder = active.order;
        releasedTitles = active.titles;
    }
    const jobs = [...state.jobs].reverse().map((j) => {
        const v = state.versions.find((v) => v.id === j.edition_id),
            g = j.generation?.snapshot || j.data?.generation || {},
            chapterNumber = selectedChapter(j),
            details = j.plan?.chapters || [];
        const rows =
            Array.isArray(details) && details.length
                ? details.map((r, i) => ({
                      chapter: i,
                      // A single-chapter snapshot numbers its only chapter as 1 internally.
                      place: (details.length === 1 && chapterNumber) || r.number || i + 1,
                      name: r.title || chapterNames[chapterOrder[i]],
                      done: r.completed_segments ?? r.completed ?? 0,
                      total: r.total_segments ?? r.total ?? 0,
                  }))
                : chapterOrder.map((k, i) => ({
                      chapter: k,
                      place: i + 1,
                      name: chapterNames[k],
                      total: draft[k].length,
                      done: j.status === 'completed' ? draft[k].length : 0,
                  }));
        return {
            id: j.id,
            at: j.created_at,
            finished: isWorking(j) ? null : j.updated_at,
            status: j.status,
            cancelRequested: j.cancel_requested,
            version: j.status === 'completed' ? v?.revision_number : null,
            targetVersion: j.status === 'awaiting_review' ? null : v?.revision_number,
            whole: !chapterNumber,
            chapterNumber,
            chapter: chapterOrder[(chapterNumber || 1) - 1],
            scope: chapterNumber ? tr('单章') : tr('整本'),
            rows,
            cached: g.cache_hits || 0,
            error: j.error_message && studioError(j.error_message, 'generation'),
            mode: j.mode === 'quick' ? tr('快速制作') : tr('高级制作'),
            engine: models[modelIndex(j.config?.engine)],
        };
    });
    jobRuns.splice(0, jobRuns.length, ...jobs);
    generating = isWorking(state.jobs[0]) ? { jobId: state.jobs[0].id } : null;
    if (hasDraft) setEditing(!!generating);
    if (screenName === 'studio') {
        updateHeader();
        if (studioTab === 'jobs') drawJobs();
        if (studioTab === 'releases') drawReleases();
    }
    clearTimeout(pollTimer);
    if (generating) schedulePoll();
}
function schedulePoll() {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => {
        try {
            const state = await api(baseApi() + (hasDraft || previewJob ? '?status=1' : '?status=1&casting=1'));
            await syncServer(state);
            if (hasDraft) return;
            const job = state.jobs[0];
            if (previewJob && (previewJob !== job?.id || job.cancel_requested))
                return showError(Error(tr('识别任务已变更，请重新载入')));
            if (state.casting && !previewJob) casting(state.casting);
            if (previewJob && job?.status === 'awaiting_review') {
                if (!playback?.resetCast && document.querySelector('.cast-detail .quote'))
                    byId('castPreview').replaceChildren(icon('play'), tr('试听书中对白'));
                byId('castContinue').disabled = false;
                byId('castProgress').textContent = '';
            } else if (!previewJob && state.revision) {
                await showProject(await api(baseApi()));
            } else if (!generating) {
                showError(Error(job?.error_message ? studioError(job.error_message, 'generation') : (job?.status === 'cancelled' ? tr('角色识别已取消') : tr('角色识别失败'))));
            }
        } catch (e) {
            sayStatus(e.message);
            schedulePoll();
        }
    }, 900);
}
async function jobAction(job, action) {
    try {
        await api('/audio-job/' + job.id, 'PATCH', { action });
        await syncServer();
    } catch (e) {
        sayStatus(e.message);
    }
}
function playVersion(edition, c, kind = 'edition') {
    if (!edition) return;
    stopAudio(false);
    const file = edition.files[edition.order.indexOf(c)];
    if (!file) return;
    playback = { kind };
    audio.src = file.url;
    audio.onended = () => stopAudio();
    audio.play().catch((e) => sayStatus(e.message));
}
async function beginCreation() {
    await api('/book/' + projectId + '/audio-jobs', 'POST', {
        mode: creationMode,
        studio: true,
        engine: engines[projectSettings.model],
    });
    if (projectKey) sessionStorage.removeItem('studio-new-' + projectKey);
    firstPhase = 'inspecting';
    inspection();
    await showProject(await api(baseApi()));
}
async function showProject(state, fromPreview = false) {
    revision = state.revision;
    remote = state;
    creationMode = state.jobs[0]?.mode || 'advanced';
    if (state.casting && !state.draft && !fromPreview) {
        await syncServer(state);
        casting(state.casting);
        return;
    }
    if (state.draft) {
        const e = installDraft(state.draft);
        hasDraft = true;
        checkToneReview();
        await restoreAssets(e);
        await syncServer(state);
        restoreRaw();
        firstPhase = e.settings.phase || (creationMode === 'advanced' && state.jobs[0]?.status === 'awaiting_review' ? 'cast' : 'script');
        if (fromPreview) {
            for (const [name, changes] of previewProfiles) {
                const r = roleNames.indexOf(name);
                if (r >= 0) Object.assign(profiles[r], changes);
            }
            for (const [name, option] of previewVoices) {
                const r = roleNames.indexOf(name);
                const key = engines[projectSettings.model];
                const v = voiceOptions.findIndex((item) => item[key] === option[key]);
                if (r >= 0 && v >= 0) voices[r] = v;
            }
            previewJob = null;
            firstPhase = 'script';
            if (previewVoices.size || previewProfiles.size) checkpoint();
            previewVoices.clear();
            previewProfiles.clear();
        } else {
            lastSaved = JSON.stringify(serialize());
        }
        if (firstPhase === 'cast' && state.jobs[0]?.status === 'awaiting_review') {
            casting();
            return;
        }
        if (!chapterOrder.length) throw Error(tr('没有可编辑的章节'));
        openStudio(chapter, selected);
        if (!restoreTool()) restoreRoleRoute();
        if (generating || (creationMode === 'quick' && !releaseHistory.length)) studioView('jobs');
    } else {
        await syncServer(state);
        if (generating) {
            firstPhase = 'inspecting';
            inspection();
            return;
        }
        showError(Error(state.jobs[0]?.error_message ? studioError(state.jobs[0].error_message, 'generation') : tr('制作任务尚无可编辑的剧本')));
    }
}
async function putExport(entry) {
    const db = await exportDatabase();
    await new Promise((done, fail) => {
        const tx = db.transaction('files', 'readwrite');
        tx.objectStore('files').put({ ...entry, book: projectId }, [projectId, entry.name]);
        tx.oncomplete = done;
        tx.onerror = () => fail(tx.error);
    });
}
function exportDatabase() {
    if (!exportStore)
        exportStore = new Promise((done, fail) => {
            const op = indexedDB.open('talebook-studio-export-' + storageSuffix, 1);
            op.onupgradeneeded = () => op.result.createObjectStore('files');
            op.onsuccess = () => done(op.result);
            op.onerror = () => fail(op.error);
        });
    return exportStore;
}
async function initStudio() {
    if (!projectId) return navigate('/audio-studio');
    const { book, generation } = await api('/book/' + projectId + '/audios');
    setBook(book);
    voiceCatalog = await realVoices().catch(() => []);
    let state;
    try {
        state = await api(baseApi() + '?status=1&casting=1');
        if (state.revision && !state.casting) state = await api(baseApi());
    } catch (e) {
        if (e.code !== 'not_found' || initialScreen !== 'setup') throw e;
    }
    if (state) await showProject(state);
    else if (generation && !generation.can_generate) showUnavailable(generation.reason);
    else setup();
    if (location.hash.endsWith('/book')) returnToBook();
    if (state?.draft) {
        try {
            const db = await exportDatabase();
            const entries = await new Promise((done, fail) => {
                const op = db.transaction('files').objectStore('files').getAll();
                op.onsuccess = () => done(op.result);
                op.onerror = () => fail(op.error);
            });
            for (const entry of entries.filter((e) => e.book === projectId))
                exportsLog.push({ ...entry, url: URL.createObjectURL(entry.blob) });
        } catch {
            /* Browser storage is optional for downloaded exports. */
        }
    }
}
window.addEventListener('pagehide', () => {
    clearTimeout(pollTimer);
    clearTimeout(toneTimer);
    toolPage.dispatchEvent(new Event('leave'));
    clearTimeout(saveTimer);
    stopAudio(false);
});
window.addEventListener('beforeunload', (event) => {
    if (savePending || rawDirty) {
        event.preventDefault();
        event.returnValue = '';
    }
});

byId('backToBook').onclick = studioMenu;
byId('saveDraft').onclick = saveDraft;
document.addEventListener('keydown', (e) => {
    if (
        screenName === 'studio' &&
        studioTab === 'editor' &&
        toolPage.hidden && !dialog.open && !byId('callLog').open &&
        !generating &&
        (e.metaKey || e.ctrlKey) &&
        e.key.toLowerCase() === 's'
    ) {
        e.preventDefault();
        saveDraft();
    }
});

initStudio().catch(showError);
