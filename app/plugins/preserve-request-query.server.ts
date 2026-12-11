export default defineNuxtPlugin({
    name: 'talebook:preserve-request-query',
    order: -30, // Run before Nuxt's router reads the SSR URL.
    setup({ ssrContext, payload }) {
        if (!ssrContext || ssrContext.error || ssrContext.islandContext) return;

        // Nuxt decodes the request URL before routing. Keep the escapes in
        // nested query values such as the source address on the login page.
        const requestUrl = ssrContext.event.path;
        if (requestUrl.includes('?')) {
            ssrContext.url = requestUrl;
            payload.path = requestUrl;
        }
    },
});
