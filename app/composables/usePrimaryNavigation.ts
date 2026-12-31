import { computed, inject, ref, type Ref } from 'vue';

export interface PrimaryNavigationItem {
    key: string;
    icon?: string;
    href?: string;
    activePrefix?: string;
    text?: string;
    heading?: string;
    badge?: string;
    count?: number | string;
    target?: string;
    groups?: PrimaryNavigationItem[];
    links?: PrimaryNavigationItem[];
}

export function isPrimaryNavigationItemActive(item: PrimaryNavigationItem, path: string): boolean | undefined {
    if (!item.activePrefix) return undefined;
    if (item.key === 'audio-studio' && path.startsWith('/audio-job/')) return true;
    return path === item.activePrefix || path.startsWith(`${item.activePrefix}/`);
}

export function isManagementNavigationPath(path: string) {
    return path === '/admin' || path.startsWith('/admin/');
}

// The layout sets the initial desktop width. Leaving it discards this local preference.
export function useNavigationDrawer(desktop: Ref<boolean>) {
    const compact = inject('compactNavigation', false);
    const expanded = ref(false);
    const sidebar = ref(desktop.value);
    const rail = computed(() => compact && desktop.value && !expanded.value);
    function toggleDrawer() {
        if (compact && desktop.value) expanded.value = !expanded.value;
        else sidebar.value = !sidebar.value;
    }
    return { sidebar, rail, toggleDrawer };
}

export function usePrimaryNavigation(store: ReturnType<typeof useMainStore>, t: (key: string) => string) {
    return computed<PrimaryNavigationItem[]>(() => {
        const items: PrimaryNavigationItem[] = [
            { key: 'home', icon: 'mdi-home', href: '/', text: t('navigation.home') },
        ];

        if (store.user.is_login) {
            items.push({
                key: 'my-reading',
                icon: 'mdi-bookshelf',
                href: '/me/shelf',
                activePrefix: '/me',
                text: t('navigation.myReading'),
            });
        }

        items.push({ key: 'library', icon: 'mdi-book-open-page-variant', href: '/library/local', activePrefix: '/library', text: t('navigation.libraryBrowse') });
        if (store.user.can_use_audio_studio) {
            items.push({ key: 'audio-studio', icon: 'mdi-playlist-music', href: '/audio-studio', activePrefix: '/audio-studio', text: t('studio.name') });
        }

        if (store.user.is_admin) {
            items.push({
                key: 'admin',
                icon: 'mdi-cog',
                text: t('navigation.admin'),
                groups: [
                    { key: 'settings', icon: 'mdi-cog', href: '/admin/settings/general', activePrefix: '/admin/settings', text: t('navigation.settings') },
                    { key: 'users', icon: 'mdi-human-greeting', href: '/admin/users', text: t('navigation.users') },
                    { key: 'reviews', icon: 'mdi-comment-check-outline', href: '/admin/reviews', text: t('navigation.reviewModeration') },
                    { key: 'books', icon: 'mdi-library-shelves', href: '/admin/books', text: t('navigation.books') },
                    { key: 'trash', icon: 'mdi-backup-restore', href: '/admin/trash', text: t('navigation.trash') },
                    { key: 'shares', icon: 'mdi-share-variant-outline', href: '/admin/shares', text: t('navigation.shares') },
                    { key: 'imports', icon: 'mdi-import', href: '/admin/imports', text: t('navigation.import') },
                    { key: 'logs', icon: 'mdi-text-box-outline', href: '/admin/logs', text: t('navigation.systemLogs') },
                ],
            });
        }

        items.push(
            { key: 'categories', heading: t('navigation.categories') },
            { key: 'nav', icon: 'mdi-widgets', href: '/nav', text: t('navigation.browse'), count: store.sys.books },
            { key: 'publisher', icon: 'mdi-home-group', href: '/publisher', text: t('navigation.publishers'), count: store.sys.publishers },
            { key: 'author', icon: 'mdi-human-greeting', href: '/author', text: t('navigation.authors'), count: store.sys.authors },
            { key: 'tag', icon: 'mdi-tag-heart', href: '/tag', text: t('navigation.tags'), count: store.sys.tags },
            { key: 'format', icon: 'mdi-file', href: '/format', text: t('navigation.formats'), count: store.sys.formats },
            {
                key: 'secondary-categories',
                target: '',
                links: [
                    { key: 'series', icon: 'mdi-library-shelves', href: '/series', text: t('navigation.series'), count: store.sys.series },
                    { key: 'rating', icon: 'mdi-star-half', href: '/rating', text: t('navigation.ratings') },
                    { key: 'hot', icon: 'mdi-trending-up', href: '/hot', text: t('navigation.hot') },
                    { key: 'recent', icon: 'mdi-history', href: '/recent', text: t('navigation.recent') },
                ],
            },
        );

        if (store.sys.friends?.length) {
            items.push(
                { key: 'friends', heading: t('messages.friendshipLinks') },
                {
                    key: 'friend-links',
                    target: '_blank',
                    links: store.sys.friends.map((friend: PrimaryNavigationItem, index: number) => ({
                        key: `friend-${index}`,
                        icon: friend.icon || 'mdi-open-in-new',
                        href: friend.href,
                        text: friend.text,
                    })),
                },
            );
        }

        return items;
    });
}
