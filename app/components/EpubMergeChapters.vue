<template>
    <ul class="pl-5">
        <li
            v-for="(chapter, index) in chapters"
            :key="index"
        >
            {{ chapter.title }}
            <EpubMergeChapters
                v-if="chapter.children.length"
                :chapters="chapter.children"
            />
        </li>
    </ul>
</template>

<script setup lang="ts">
type Chapter = { title: string; children: Chapter[] };
defineProps<{ chapters: Chapter[] }>();
</script>
