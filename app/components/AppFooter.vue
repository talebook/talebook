<template>
    <v-row tag="footer">
        <v-col
            cols="12"
            class="text-center"
        >
            <v-divider class="mt-10 mb-3" />
            <p
                v-if="footer_extra_html"
                class="mb-0 text-center footer-text press-content"
                v-html="footer_extra_html"
            />
            <p
                class="mb-0 text-center footer-text press-content"
                v-html="footer_text"
            />
            <p class="footer-links">
                <v-btn
                    small
                    variant="text"
                    target="_blank"
                    href="https://github.com/talebook/talebook"
                >
                    Github
                </v-btn>
                <span aria-hidden="true">|</span>
                <v-btn
                    small
                    variant="text"
                    target="_blank"
                    href="https://hub.docker.com/r/talebook/talebook"
                >
                    Docker
                </v-btn>
                <span aria-hidden="true">|</span>
                <v-btn
                    small
                    variant="text"
                    target="_blank"
                    href="http://talebook.org"
                >
                    Project
                </v-btn>
                <span aria-hidden="true">|</span>
                <WapModeLink />
            </p>
        </v-col>
    </v-row>
</template>

<script setup>
import WapModeLink from '@/components/WapModeLink.vue';
import { useMainStore } from '@/stores/main';

const store = useMainStore();
const footer_text = computed(() => store.sys.footer || '');
const footer_extra_html = computed(() => store.sys.footer_extra_html || '');
</script>

<style scoped>
.footer-links {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: 0 4px;
}

@media (max-width: 400px) {
    .footer-links {
        column-gap: 2px;
    }

    .footer-links :deep(.v-btn) {
        min-width: 0;
        padding-inline: 3px;
    }
}
</style>
