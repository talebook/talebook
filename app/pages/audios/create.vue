<script setup lang="ts">
definePageMeta({
    redirect: (to) => {
        const book = String(to.query.book || '');
        const path = /^\d+$/.test(book) ? `/audio-studio/${book}` : '/audio-studio';
        return { path, query: { create: '1' } };
    },
});
</script>
