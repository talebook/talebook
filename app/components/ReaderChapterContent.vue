<template>
    <div class="novel-content">
        <h3 v-if="title">{{ title }}</h3>
        <br v-if="title">
        <template v-if="paragraphs">
            <p
                v-for="(paragraph, index) in lines"
                :key="index"
            >{{ paragraph }}</p>
        </template>
        <div
            v-else-if="content"
            class="novel-text"
        >{{ content }}</div>
    </div>
</template>

<script setup>
import { computed } from 'vue';

const props = defineProps({
    title: { type: String, default: '' },
    content: { type: String, default: '' },
    paragraphs: { type: Boolean, default: false },
});

const lines = computed(() => (props.content || '').split(/\r?\n/));
</script>

<style scoped>
.novel-content {
    word-wrap: break-word;
    line-height: 1.8;
}

.novel-text {
    white-space: pre-wrap;
}

.novel-content p {
    overflow-wrap: anywhere;
}
</style>
