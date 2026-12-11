export default defineNuxtRouteMiddleware((to) => {
    if (to.path !== '/audios/create' || to.query.studio !== '1') return;
    const book = String(to.query.book || '');
    return navigateTo(/^\d+$/.test(book) ? `/audio-studio/${book}?create=1` : '/audio-studio?create=1', {
        replace: true,
    });
});
