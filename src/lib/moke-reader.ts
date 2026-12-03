import type { ReadingProgressPayload } from './reading-progress';

export function buildEmbeddedReaderUrl({
  filePath,
  eink,
  mokeBookId,
  restoreProgress,
}: {
  filePath: string;
  eink: boolean;
  mokeBookId: string;
  restoreProgress: ReadingProgressPayload | null;
}): string {
  // 移动端在现有 WebView 打开随应用打包的阅读器，这些参数是宿主与该入口的约定。
  const params = new URLSearchParams({
    file: filePath,
    moke: '1',
    mokeEink: eink ? '1' : '0',
    mokeBookId,
  });

  // 缺少已保存的进度时省略参数，让阅读器按默认位置打开。
  if (restoreProgress) {
    params.set('mokeRestoreProgress', JSON.stringify(restoreProgress));
  }

  return `/readest/reader?${params.toString()}`;
}
