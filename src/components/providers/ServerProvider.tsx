'use client';

import { useEffect } from 'react';
import { useRouter, usePathname } from 'next/navigation';
import { fetchCurrentUser, fetchServerInfo, checkWelcomeRequirement, discoverServerCapabilities } from '@/lib/api';
import { useServerStore } from '@/lib/store/server';

export function ServerProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const { serverUrl, hasHydrated, setServerTitle, setUser, setServerCapabilities } = useServerStore();

  const publicPaths = ['/welcome', '/login', '/register', '/access', '/settings/developer'];

  // 拓展管理页面是本地功能，不需要连接服务器
  const isExtensionPath = pathname.startsWith('/extensions');

  useEffect(() => {
    // 持久化连接尚未恢复时，空地址只是初始值，不能据此跳到欢迎页。
    if (!hasHydrated) return;
    if (publicPaths.includes(pathname) || isExtensionPath) return;
    if (!serverUrl) {
      router.replace('/welcome');
    }
  }, [hasHydrated, pathname, serverUrl, router]);

  useEffect(() => {
    if (!hasHydrated) return;
    if (publicPaths.includes(pathname) || isExtensionPath) return;
    if (!serverUrl) return;

    // 切换书库或离开当前页面后，旧请求的结果不能写入当前连接状态。
    let cancelled = false;

    const checkAccess = async () => {
      try {
        const welcome = await checkWelcomeRequirement(serverUrl);
        if (!cancelled && welcome.needsAccessCode) {
          console.log('[ServerProvider] needs access code, redirecting to /access');
          router.replace('/access');
          return;
        }

        const [userData, serverData, capabilities] = await Promise.all([
          fetchCurrentUser(),
          fetchServerInfo(),
          discoverServerCapabilities(serverUrl),
        ]);
        if (!cancelled) {
          setUser(userData.user);
          setServerTitle(serverData.title || '');
          setServerCapabilities(capabilities);
        }
      } catch (e) {
        console.error('[ServerProvider] sync error:', e);
        if (!cancelled) {
          setUser(null);
          setServerTitle('');
        }
      }
    };

    checkAccess();

    return () => {
      cancelled = true;
    };
  }, [hasHydrated, pathname, serverUrl, setServerCapabilities, setServerTitle, setUser]);

  return <>{children}</>;
}
