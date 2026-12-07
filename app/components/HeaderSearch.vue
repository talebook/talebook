<template>
    <form
        ref="form"
        class="header-search"
        @submit.prevent="submit(highlightedItem)"
        @focusin="onFocus"
        @focusout="onBlur"
        @input="onInput"
        @keydown="onKeydown"
        @compositionstart="onCompositionStart"
        @compositionend="onCompositionEnd"
    >
        <slot
            :input-props="inputProps"
            :submit-original="submitOriginal"
        />
        <ul
            v-show="isOpen"
            :id="listId"
            class="header-search__list"
            :class="{ 'header-search__list--open': isOpen }"
            role="listbox"
            :aria-label="label"
        >
            <li
                v-for="(item, index) in suggestions"
                :id="optionId(index)"
                :key="item.query"
                class="header-search__option"
                role="option"
                :aria-selected="index === activeIndex"
                @mousedown.prevent
                @click="submit(item)"
            >
                {{ item.name }}
            </li>
        </ul>
    </form>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue';
import { useNuxtApp } from '#app';

const props = defineProps({
    label: { type: String, required: true },
    field: { type: String, default: 'all' },
    mobile: Boolean,
});
const keyword = defineModel({ type: String, required: true });
const router = useRouter();
const { $backend } = useNuxtApp();
const form = ref(null);
const suggestions = ref([]);
const activeIndex = ref(-1);
const isOpen = computed(() => suggestions.value.length > 0);
const highlightedItem = computed(() => suggestions.value[activeIndex.value]);
const listId = useId();
const optionId = index => listId + '-option-' + index;
const inputProps = computed(() => ({
    'aria-label': props.label,
    'aria-autocomplete': 'list',
    'aria-controls': listId,
    'aria-expanded': isOpen.value,
    'aria-activedescendant': highlightedItem.value ? optionId(activeIndex.value) : undefined,
    autocomplete: 'off',
    enterkeyhint: 'search',
}));
let input = null;
let focused = false;
let composing = false;
let compositionEndTimer = null;
let requestTimer = null;
let pendingRequest = null;

onMounted(() => {
    input = form.value.querySelector('input');
    // Vuetify applies its role prop to both the text field wrapper and the input.
    input?.setAttribute('role', 'combobox');
});

function focus() {
    input?.focus();
}

defineExpose({ focus });

function closeSuggestions() {
    clearTimeout(requestTimer);
    pendingRequest?.abort();
    pendingRequest = null;
    suggestions.value = [];
    activeIndex.value = -1;
}

function scheduleSuggestions() {
    closeSuggestions();
    const name = input?.value.trim();
    const field = props.field;
    if (!focused || composing || !name || !['all', 'title', 'author'].includes(field)) return;

    const request = new AbortController();
    pendingRequest = request;
    requestTimer = setTimeout(async () => {
        try {
            const query = new URLSearchParams({ name, field });
            const response = await $backend('/search/suggestions?' + query, {
                signal: request.signal,
                silent: true,
            });
            if (pendingRequest === request && response.err === 'ok') {
                suggestions.value = response.items;
            }
        } catch {
            // The search form remains available if suggestions cannot load.
        } finally {
            if (pendingRequest === request) pendingRequest = null;
        }
    }, 250);
}

function onFocus(event) {
    if (event.target !== input) return;
    focused = true;
    scheduleSuggestions();
}

function onBlur(event) {
    if (event.target !== input) return;
    focused = false;
    closeSuggestions();
}

function onInput(event) {
    if (event.target !== input || event.isComposing) return;
    scheduleSuggestions();
}

function onCompositionStart(event) {
    if (event.target !== input) return;
    composing = true;
    closeSuggestions();
}

function onCompositionEnd(event) {
    if (event.target !== input) return;
    composing = false;
    keyword.value = input.value;
    guardCompositionSubmit();
    scheduleSuggestions();
}

function guardCompositionSubmit() {
    // Some browsers end composition before dispatching the associated form submit.
    clearTimeout(compositionEndTimer);
    compositionEndTimer = setTimeout(() => { compositionEndTimer = null; }, 0);
}

function submit(item) {
    if (composing || compositionEndTimer !== null) return;
    if (item && !suggestions.value.includes(item)) return;
    let name = item?.query ?? (input?.value ?? keyword.value).trim();
    if (!name) {
        focus();
        return;
    }
    if (item) {
        keyword.value = item.name;
    } else if (props.field !== 'all') {
        name = props.field + ':' + name.replace(/^(title:|author:|isbn:|tag:)/i, '').trim();
    }
    closeSuggestions();
    if (props.mobile) input?.blur();
    router.push({ path: '/search', query: { name } });
}

function submitOriginal() {
    submit();
}

function onKeydown(event) {
    if (event.target !== input) return;
    if (composing || event.isComposing || event.keyCode === 229) {
        if (event.key === 'Enter') guardCompositionSubmit();
        return;
    }
    if (event.key === 'Enter') {
        event.preventDefault();
        if (!event.repeat) submit(highlightedItem.value);
    } else if (event.key === 'Escape') {
        event.preventDefault();
        closeSuggestions();
    } else if (isOpen.value && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
        event.preventDefault();
        const last = suggestions.value.length - 1;
        if (event.key === 'ArrowDown') {
            activeIndex.value = Math.min(activeIndex.value + 1, last);
        } else {
            activeIndex.value = activeIndex.value < 0 ? last : Math.max(activeIndex.value - 1, 0);
        }
        nextTick(() => document.getElementById(optionId(activeIndex.value))?.scrollIntoView({ block: 'nearest' }));
    }
}

watch(() => props.field, scheduleSuggestions, { flush: 'sync' });
onBeforeUnmount(() => {
    closeSuggestions();
    clearTimeout(compositionEndTimer);
});
</script>

<style scoped>
:where(.header-search) {
    position: relative;
}

.header-search__list {
    position: absolute;
    z-index: 1;
    inset: calc(100% + 4px) 0 auto;
    max-height: min(55dvh, 22rem);
    overflow-y: auto;
    overscroll-behavior: contain;
    margin: 0;
    padding: 4px;
    border: 1px solid rgba(var(--v-theme-on-surface), 0.2);
    border-radius: 6px;
    background: rgb(var(--v-theme-surface));
    color: rgb(var(--v-theme-on-surface));
    list-style: none;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.2);
}

.header-search__option {
    display: flex;
    align-items: center;
    min-height: 44px;
    padding: 8px 12px;
    line-height: 1.4;
    overflow-wrap: anywhere;
    border-radius: 3px;
    cursor: pointer;
}

.header-search__option:hover {
    background: rgba(var(--v-theme-on-surface), 0.08);
}

.header-search__option[aria-selected="true"] {
    background: rgba(var(--v-theme-on-surface), 0.14);
    outline: 1px solid currentColor;
    outline-offset: -1px;
}
</style>
