'use client';

import { useEffect, useRef } from 'react';
import { normalizeReaderProgressEvent, saveReadingProgress, type ReadingProgressPayload } from '@/lib/reading-progress';
import { useServerStore } from '@/lib/store/server';

const SAVE_DELAY_MS = 1200;

export function ReaderProgressProvider({ children }: { children: React.ReactNode }) {
  const serverUrl = useServerStore((s) => s.serverUrl);
  const progressSupported = useServerStore((s) => s.capabilities.readingProgressApi);
  const capabilityChecked = useServerStore((s) => Boolean(s.capabilities.checkedAt));
  const pendingRef = useRef(new Map<string, ReadingProgressPayload>());
  const timersRef = useRef(new Map<string, ReturnType<typeof setTimeout>>());

  useEffect(() => {
    if (process.env.NEXT_PUBLIC_APP_PLATFORM !== 'tauri') return;
    if (!serverUrl) return;
    // 能力检查尚未完成时先监听，收到服务器明确不支持的结果后再停用。
    if (capabilityChecked && !progressSupported) return;

    let unlisten: (() => void) | undefined;

    import('@tauri-apps/api/event')
      .then(({ listen }) => listen<Record<string, unknown>>('reader:page:changed', (event) => {
        const progress = normalizeReaderProgressEvent(event.payload);
        if (!progress) return;

        const bookId = progress.moke_book_id;
        // 按书合并连续翻页事件，多窗口阅读时每本书保留自己的待保存位置。
        pendingRef.current.set(bookId, progress);

        const existingTimer = timersRef.current.get(bookId);
        if (existingTimer) clearTimeout(existingTimer);

        const timer = setTimeout(() => {
          const latest = pendingRef.current.get(bookId);
          pendingRef.current.delete(bookId);
          timersRef.current.delete(bookId);
          if (latest) void saveReadingProgress(bookId, latest);
        }, SAVE_DELAY_MS);

        timersRef.current.set(bookId, timer);
      }))
      .then((cleanup) => {
        unlisten = cleanup;
      })
      .catch((error) => {
        console.warn('[ReaderProgressProvider] could not listen for reader progress:', error);
      });

    return () => {
      unlisten?.();
      for (const timer of timersRef.current.values()) clearTimeout(timer);
      // 清理定时器后仍尝试提交最后的位置，避免丢掉尚未触发保存的进度。
      for (const [bookId, progress] of pendingRef.current.entries()) {
        void saveReadingProgress(bookId, progress);
      }
      timersRef.current.clear();
      pendingRef.current.clear();
    };
  }, [capabilityChecked, progressSupported, serverUrl]);

  return <>{children}</>;
}
