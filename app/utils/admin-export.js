import { withBasePath } from '@/utils/base-path';

// 管理后台数据导出的 URL 与下载辅助函数。单独成模块以便组件测试。
export function buildExportUrl(format) {
    return withBasePath('/api/admin/export?format=' + encodeURIComponent(format));
}

export function filenameFromDisposition(header, fallback) {
    if (!header) return fallback;
    const match = /filename="?([^";]+)"?/i.exec(header);
    return match ? match[1] : fallback;
}

export function triggerBlobDownload(blob, filename) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.style.display = 'none';
    document.body.appendChild(link);
    link.click();
    link.remove();
    if (typeof URL.revokeObjectURL === 'function') {
        setTimeout(() => URL.revokeObjectURL(url), 0);
    }
}
