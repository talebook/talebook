
import { createApp, createRouter, eventHandler, toNodeListener, handleCors, getRouterParam, getQuery, readBody } from 'h3';
import { listen } from 'listhen';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';
import { metadataPage } from './metadata-pagination.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const MOCK_DIR = path.join(__dirname, 'e2e/mocks');

// State
let isInstalled = true;
let isLoggedIn = true;
let unreadMessages = [];
let nextMessageId = 1;
let isAdmin = true;
let allowAudioStudio = true;
let KOBO_SYNC_ENABLED = true;
const canUseAudioStudio = () => isLoggedIn && (isAdmin || allowAudioStudio);
let inviteMode = false;
let isInvited = true;
let demoMode = false;
let showNetworkLibrary = true;
let friendLinks = [];
let mainPageRequireLogin = false;
let downloadQuotaSettings = {
  ENABLE_DOWNLOAD_QUOTA: false,
  GLOBAL_DOWNLOAD_QUOTA: 0,
  ENABLE_GUEST_DOWNLOAD_QUOTA: false,
  GUEST_DOWNLOAD_QUOTA: 10,
};
let userDownloadQuotas = { 1: -1, 2: -1 };
let userDownloadUsed = { 1: 0, 2: 2 };
let networkSourceState = 'ready';
let indexOverride = null;
let readingBooksOverride = null;
let finishedBooksOverride = null;
let historyOverride = null;
let users = [];
let saveStarted = false;
let saveStatusPolls = 0;
let booksourceCheckRunning = false;
let booksourceCheckPolls = 0;
let pluginRuns = [];
let shelfBookIds = new Set();
let readingStateByBookId = new Map();
let annotationsByBookId = new Map();
let annotationPermissionDenied = false;
let annotationPartialRollback = false;
let wereadRunId = 500;
let wereadConfigured = false;
let wereadRuns = new Map();
let brsConfigured = false;
let brsConfig = {};
let comicProgressByBookId = new Map();
let mediaTypeOverrides = new Map();
let activeThemeName = '';
let audiobookPublishedEdition = null;
let audiobookJobs = [];
let audiobookJobPolls = 0;
let audiobookProgress = null;
let audiobookManagedEditions = [];
let audiobookCapacityOk = true;
let audiobookWorkspace = null;
let podcastTokenHint = '';
let koboToken = null;
let trashBooks = [];
let importSettings = {
  scan_upload_path: '/mock/scan/dir',
  import_mode: 'copy',
  auto_watch_enabled: false,
  series_from_folder: false,
  directory_check: {
    status: 'ok',
    path: '/mock/scan/dir',
    readable: true,
    writable: true,
    in_allowed_roots: true,
    supported_file_count: 2,
    msg: '目录可用。发现 2 个支持格式文件。'
  },
  watch_status: { state: 'off', queued: 0, running: 0, failed: 0, last_scan_at: null }
};

const builtinThemes = [
  {
    id: 'builtin-brass',
    name: 'brass',
    display_name: '黄铜主题',
    version: '1.0.0',
    author: 'Talebook',
    description: '暖褐炭灰打底，一线黄铜勾勒轮廓，衬线书名沉静内敛——像台灯下摊开的一册旧书，最宜夜里慢读细品。',
    installed_at: null,
    builtin: true,
    components: {
      AppHeader: 'builtin:brass/AppHeader',
      AppFooter: 'builtin:brass/AppFooter',
    },
  },
  {
    id: 'builtin-graphite',
    name: 'graphite',
    display_name: '石墨主题',
    version: '1.0.0',
    author: 'Talebook',
    description: '冷调蓝灰如石墨般沉着，墨蓝作唯一亮色，选中项亮起一道细边——信息井然有序，久看不觉刺眼。',
    installed_at: null,
    builtin: true,
    components: {
      AppHeader: 'builtin:graphite/AppHeader',
      AppFooter: 'builtin:graphite/AppFooter',
    },
  },
  {
    id: 'builtin-light-gray',
    name: 'light-gray',
    display_name: '浅灰主题',
    version: '1.0.0',
    author: 'Talebook',
    description: '通透的高级浅灰，低饱和配色搭紧凑侧栏，清爽而不喧宾夺主——日常打理书库，久对屏幕也轻松。',
    installed_at: null,
    builtin: true,
    components: {
      AppHeader: 'builtin:light-gray/AppHeader',
      AppFooter: 'builtin:light-gray/AppFooter',
    },
  },
  {
    id: 'builtin-warm-red',
    name: 'warm-red',
    display_name: '暖红主题',
    version: '1.0.0',
    author: 'Talebook',
    description: '微黄纸感的明亮底色，牛血红点题，侧栏以虚线分行如旧时图书馆的索引卡——带着纸页与目录的温度。',
    installed_at: null,
    builtin: true,
    components: {
      AppHeader: 'builtin:warm-red/AppHeader',
      AppFooter: 'builtin:warm-red/AppFooter',
    },
  },
  {
    id: 'builtin-minimal',
    name: 'minimal',
    display_name: '极简主题',
    version: '1.0.0',
    author: 'Talebook',
    description: '去尽多余装饰，只留文字与留白，小字号、高密度——明暗两色皆为一目十行的快速浏览而生。',
    installed_at: null,
    builtin: true,
    components: {
      AppHeader: 'builtin:minimal/AppHeader',
      AppFooter: 'builtin:minimal/AppFooter',
    },
  },
];

const listThemes = () => builtinThemes.map(theme => ({
  ...theme,
  components: { ...theme.components },
  active: activeThemeName === theme.name,
}));

let siteDefaultLocale = '';

const accessControlEnvelope = () => {
  if (!isInstalled) return { err: 'not_installed', msg: 'System not installed' };
  if (inviteMode && !isInvited) return { err: 'not_invited' };
  return null;
};

const app = createApp();
const router = createRouter();

app.use(eventHandler((event) => {
  handleCors(event, {
    origin: '*',
    methods: '*',
    allowHeaders: '*'
  });
}));

// Rebuild mutable fixtures between cases because the browser suite shares one mock server.
router.post('/_test/reset', eventHandler(async (event) => {
  const body = await readBody(event);
  console.log('[Mock] Reset called with:', body);
  if (body && body.installed !== undefined) {
    isInstalled = body.installed;
  } else {
    isInstalled = true;
  }
  isLoggedIn = body?.loggedIn !== false;
  unreadMessages = [];
  nextMessageId = 1;
  isAdmin = body?.admin !== false;
  allowAudioStudio = body?.allowAudioStudio !== false;
  inviteMode = !!body?.inviteMode;
  isInvited = body?.invited !== false;
  siteDefaultLocale = '';
  demoMode = !!(body && body.demoMode);
  showNetworkLibrary = body?.showNetworkLibrary !== false;
  friendLinks = body?.friendLinks ?? [];
  mainPageRequireLogin = body?.mainPageRequireLogin === true;
  downloadQuotaSettings = {
    ENABLE_DOWNLOAD_QUOTA: false,
    GLOBAL_DOWNLOAD_QUOTA: 0,
    ENABLE_GUEST_DOWNLOAD_QUOTA: false,
    GUEST_DOWNLOAD_QUOTA: 10,
  };
  userDownloadQuotas = { 1: -1, 2: -1 };
  userDownloadUsed = { 1: 0, 2: 2 };
  networkSourceState = body?.networkSourceState || 'ready';
  indexOverride = body?.indexData || null;
  readingBooksOverride = body?.readingBooks ?? null;
  finishedBooksOverride = body?.finishedBooks ?? null;
  historyOverride = body?.history ?? null;
  console.log('[Mock] isInstalled set to:', isInstalled);
  users = [];
  saveStarted = false;
  saveStatusPolls = 0;
  booksourceCheckRunning = false;
  booksourceCheckPolls = 0;
  pluginRuns = [];
  opdsServiceEnabled = true;
  pluginInstallations = pluginInstallations.map(item => ({ ...item, enabled: true }));
  pluginConnections = pluginInstallations
    .filter(item => item.definition.connection_owners.includes('instance'))
    .map(installation => mockPluginConnection(installation));
  shelfBookIds = new Set();
  readingStateByBookId = new Map();
  annotationsByBookId = body?.annotationsEmpty ? new Map() : new Map([[1, mockAnnotations(1)]]);
  annotationPermissionDenied = !!body?.annotationPermissionDenied;
  annotationPartialRollback = !!body?.annotationPartialRollback;
  wereadRunId = 500;
  wereadConfigured = false;
  wereadRuns = new Map();
  brsConfigured = false;
  brsConfig = {};
  comicProgressByBookId = new Map([
    [14, { kind: 'comic', version: 1, pageId: 'mock-revision:1', pageIndex: 1, percent: 66.67, completed: false }]
  ]);
  mediaTypeOverrides = new Map();
  activeThemeName = builtinThemes.some(theme => theme.name === body?.activeTheme)
    ? body.activeTheme
    : '';
  audiobookPublishedEdition = null;
  audiobookJobs = [];
  audiobookJobPolls = 0;
  audiobookProgress = null;
  importSettings = {
    scan_upload_path: '/mock/scan/dir',
    import_mode: 'copy',
    auto_watch_enabled: false,
    series_from_folder: false,
    directory_check: {
      status: 'ok',
      path: '/mock/scan/dir',
      readable: true,
      writable: true,
      in_allowed_roots: true,
      supported_file_count: 2,
      msg: '目录可用。发现 2 个支持格式文件。'
    },
    watch_status: { state: 'off', queued: 0, running: 0, failed: 0, last_scan_at: null }
  };
  const backupCount = Number(body?.audiobookBackupCount || 1);
  audiobookManagedEditions = body?.audiobookVersions
    ? [
        {
          ...audiobookEdition(),
          id: 2,
          status: 'ready',
          revision_number: 2,
          created_at: '2026-07-19T10:00:00',
          published_at: null,
        },
        ...Array.from({ length: backupCount }, (_, index) => ({
          ...audiobookEdition(),
          id: 3 + index,
          status: 'historical',
          revision_number: Math.max(1, backupCount - index),
          created_at: `2026-07-${String(17 - index).padStart(2, '0')}T10:00:00`,
        })),
      ]
    : [];
  if (body?.audiobookVersions || body?.audiobookPublished) audiobookPublishedEdition = audiobookEdition();
  if (body?.secondPerformance) {
    audiobookManagedEditions.push({
      ...audiobookEdition(), id: 989, config: { studio: true, studio_title: '第二种演绎' },
      metadata: { title: '百年孤独 · 多人版' },
      chapters: [{ ...audiobookChapters[0], title: '多人版开篇' }],
    });
  }
  audiobookWorkspace = workspacePayload();
  audiobookCapacityOk = body?.audiobookCapacityOk !== false;
  podcastTokenHint = '';
  koboToken = null;
  trashBooks = [
    {
      id: 91,
      title: '被删除的普通书',
      author: '测试作者',
      deleted_at: '2026-08-29T10:00:00Z',
      size: 1572864,
      formats: ['EPUB'],
    },
    {
      id: 92,
      title: '待永久删除的书',
      author: '另一位作者',
      deleted_at: '2026-08-28T09:30:00Z',
      size: 524288,
      formats: ['PDF', 'MOBI'],
    },
  ];
  return { status: 'ok' };
}));

// Helper to read json
const readJson = (filename) => {
  try {
    const filePath = path.join(MOCK_DIR, filename);
    if (fs.existsSync(filePath)) {
      return JSON.parse(fs.readFileSync(filePath, 'utf-8'));
    }
  } catch (e) {
    console.error(`Error reading ${filename}:`, e);
  }
  return null;
};

const mockAnnotations = (bookId) => [
  {
    id: 101,
    book_id: Number(bookId),
    annotation_type: 'highlight',
    is_private: true,
    can_edit: true,
    cfi: null,
    chapter: '第一章 雾中的来客',
    quote_text: '雾把远处的灯塔藏进了清晨。',
    content: '这是从微信读书导入的章节级笔记。',
    created_at: '2026-08-14T10:00:00',
    updated_at: '2026-08-15T11:30:00',
    sources: [{
      source_name: 'weread',
      source_connection_id: 'mock-account',
      source_annotation_id: 'weread-101',
      source_run_id: 'sample-run-1',
      source_position: 'chapter:1',
      source_sync_status: 'synced',
    }],
  },
  {
    id: 102,
    book_id: Number(bookId),
    annotation_type: 'note',
    is_private: true,
    can_edit: true,
    cfi: 'epubcfi(/6/4!/4/2/2)',
    chapter: '第二章 灯塔来信',
    quote_text: '信纸边缘留下了一圈盐粒。',
    content: 'Talebook 原生笔记，拥有精确定位。',
    created_at: '2026-08-15T09:00:00',
    updated_at: '2026-08-15T09:00:00',
    sources: [],
  },
  {
    id: 103,
    book_id: Number(bookId),
    annotation_type: 'chapter_comment',
    is_private: false,
    can_edit: false,
    cfi: null,
    chapter: '第一章 雾中的来客',
    quote_text: '',
    content: '另一位读者留下的公开章评。',
    author_name: '读者甲',
    created_at: '2026-08-15T12:00:00',
    updated_at: '2026-08-15T12:00:00',
    sources: [{
      source_name: 'readest',
      source_connection_id: 'public-feed',
      source_annotation_id: 'readest-103',
      source_run_id: 'public-run',
      source_sync_status: 'synced',
    }],
  },
];

const audiobookChapters = [
  {
    id: 101,
    number: 1,
    source_key: 'Text/chapter-1.xhtml',
    title: '第一章 雾中的来客',
    duration_ms: 4200,
    size_bytes: 8444,
    audio_url: '/media/audio/1/chapter/1.mp3',
    timeline_url: '/api/audio/1/chapter/1/timeline',
  },
  {
    id: 102,
    number: 2,
    source_key: 'Text/chapter-2.xhtml',
    title: '第二章 灯塔来信',
    duration_ms: 4600,
    size_bytes: 9244,
    audio_url: '/media/audio/1/chapter/2.mp3',
    timeline_url: '/api/audio/1/chapter/2/timeline',
  },
];

const audiobookEdition = (bookId = 1) => ({
  id: 1,
  book_id: Number(bookId),
  status: 'published',
  engine: 'edgetts',
  config: { speed: 'x1.0', revision_number: 1 },
  has_script: true,
  revision_number: 1,
  revision_of_edition_id: null,
  chapter_count: 2,
  completed_count: 2,
  duration_ms: 8800,
  size_bytes: 17688,
  created_at: '2026-07-18T10:00:00',
  published_at: '2026-07-18T10:03:00',
  chapters: audiobookChapters,
});

const recentBook = (bookId) => {
  const data = readJson('api_recent.json');
  return (data?.books || []).find(book => Number(book.id) === Number(bookId));
};

const audiobookBook = (bookId = 1) => {
  const numericId = Number(bookId) || 1;
  const recent = recentBook(numericId);
  if (recent) return recent;
  const data = readJson(`api_book_${numericId}.json`);
  const book = data?.book;
  return book || {
    id: numericId,
    title: `Mock Book ${numericId}`,
    author: 'Mock Author',
    authors: ['Mock Author'],
    available_formats: ['epub'],
    files: [{ format: 'epub' }],
    img: `/get/cover/${numericId}.jpg`,
    thumb: `/get/thumb_60x80/${numericId}.jpg`,
  };
};

const audiobookBookFormats = (book) => {
  const values = book.available_formats?.length
    ? book.available_formats
    : (book.files || []).map(item => item.format);
  return new Set((values || []).map(item => String(item).toUpperCase()));
};

const audiobookJobPlan = (job) => {
  const completed = job.status === 'completed';
  const generating = job.status === 'generating' || job.status === 'finalizing';
  const chapters = [
    {
      number: 1,
      title: '第一章 雾中的来客',
      status: completed ? 'completed' : (generating ? 'generating' : 'pending'),
      total_segments: 2,
      completed_segments: completed ? 2 : (generating ? 1 : 0),
      cache_hits: completed ? 1 : 0,
      resumed: false,
      duration_ms: completed ? 4600 : 0,
      size_bytes: completed ? 9216 : 0,
    },
    {
      number: 2,
      title: '第二章 灯塔来信',
      status: completed ? 'completed' : 'pending',
      total_segments: 1,
      completed_segments: completed ? 1 : 0,
      cache_hits: 0,
      resumed: completed,
      duration_ms: completed ? 4200 : 0,
      size_bytes: completed ? 8472 : 0,
    },
  ];
  const chaptersCompleted = completed ? 2 : 0;
  const segmentsCompleted = completed ? 3 : (generating ? 1 : 0);
  const reviewStatus = job.mode === 'quick' ? 'skipped' : (job.data.confirmed ? 'done' : (job.status === 'awaiting_review' ? 'current' : 'pending'));
  const phaseStatus = (key) => {
    if (key === 'queue') return job.status === 'queued' ? 'current' : 'done';
    if (key === 'inspect') return job.status === 'queued' ? 'pending' : 'done';
    if (key === 'review') return reviewStatus;
    if (key === 'generate') return completed ? 'done' : (generating ? 'current' : 'pending');
    if (key === 'finalize') return completed ? 'done' : (job.status === 'finalizing' ? 'current' : 'pending');
    return completed ? 'done' : 'pending';
  };
  const phases = ['queue', 'inspect', 'review', 'generate', 'finalize', 'complete'].map(key => ({
    key,
    status: phaseStatus(key),
    started_at: key === 'queue' || phaseStatus(key) !== 'pending' ? '2026-07-18T10:00:00' : null,
    completed_at: ['done', 'skipped'].includes(phaseStatus(key)) ? '2026-07-18T10:03:00' : null,
    summary: key === 'queue'
      ? { attempts: 1 }
      : key === 'inspect'
        ? { chapters_total: 2 }
        : key === 'review'
          ? { mode: job.mode }
          : key === 'generate'
            ? { chapters_total: 2, chapters_completed: chaptersCompleted, segments_total: 3, segments_completed: segmentsCompleted, cache_hits: completed ? 1 : 0 }
            : { chapters_completed: chaptersCompleted },
  }));
  return {
    version: 1,
    detailed: true,
    overall_percent: Math.round(job.progress * 100),
    phases,
    summary: {
      chapters_total: 2,
      chapters_completed: chaptersCompleted,
      segments_total: 3,
      segments_completed: segmentsCompleted,
      cache_hits: completed ? 1 : 0,
      attempts: 1,
    },
    chapters,
  };
};

const audiobookJobPayload = (job) => {
  const book = audiobookBook(job.book_id);
  return {
    ...job,
    book: {
      id: book.id,
      title: book.title,
      author: book.author || (book.authors || []).join(', '),
      img: book.img,
      thumb: book.thumb || book.img,
    },
    plan: audiobookJobPlan(job),
  };
};

const makeSilentWav = () => {
  const sampleRate = 8000;
  const samples = sampleRate * 5;
  const bytes = Buffer.alloc(44 + samples * 2);
  bytes.write('RIFF', 0);
  bytes.writeUInt32LE(bytes.length - 8, 4);
  bytes.write('WAVEfmt ', 8);
  bytes.writeUInt32LE(16, 16);
  bytes.writeUInt16LE(1, 20);
  bytes.writeUInt16LE(1, 22);
  bytes.writeUInt32LE(sampleRate, 24);
  bytes.writeUInt32LE(sampleRate * 2, 28);
  bytes.writeUInt16LE(2, 32);
  bytes.writeUInt16LE(16, 34);
  bytes.write('data', 36);
  bytes.writeUInt32LE(samples * 2, 40);
  return bytes;
};

const silentWav = makeSilentWav();

router.get('/api/audios/home', eventHandler(() => {
  if (!audiobookPublishedEdition) {
    return { err: 'ok', enabled: true, continue_listening: [], recent: [], completed: [] };
  }
  const book = { ...audiobookBook(), edition: audiobookPublishedEdition, listening_progress: audiobookProgress };
  return {
    err: 'ok',
    enabled: true,
    continue_listening: audiobookProgress ? [book] : [],
    recent: [book],
    completed: [],
  };
}));

router.get('/api/book/:bookId/audios', eventHandler((event) => {
  const bookId = Number(getRouterParam(event, 'bookId'));
  const book = audiobookBook(bookId);
  if (book.media_type === 'comic') {
    return { err: 'media_type.not_supported', msg: '漫画不支持生成有声书' };
  }
  const compatible = ['EPUB', 'TXT'].some(format => audiobookBookFormats(book).has(format));
  const publishedEdition = audiobookPublishedEdition && Number(audiobookPublishedEdition.book_id) === bookId
    ? audiobookPublishedEdition
    : null;
  return {
    err: 'ok',
    book,
    editions: [...(publishedEdition ? [publishedEdition] : []), ...audiobookManagedEditions],
    backup_retention: 3,
    generation: {
      enabled: true,
      compatible,
      permitted: canUseAudioStudio(),
      can_generate: canUseAudioStudio() && audiobookCapacityOk && compatible,
      can_manage: isLoggedIn && isAdmin,
      reason: compatible ? (audiobookCapacityOk ? '' : 'disk.low') : 'format.not_supported',
      health: compatible ? { ok: true, version: 'voicebook-tool 0.4.0', reason: '' } : null,
      capacity: { ok: audiobookCapacityOk, free_bytes: audiobookCapacityOk ? 10737418240 : 1073741824, minimum_bytes: 5368709120 },
      engines: ['edgetts', 'qwen3tts'],
      quality_options: ['standard'],
    },
  };
}));

router.delete('/api/book/:bookId/audios', eventHandler(() => {
  const activeJobs = audiobookJobs.filter(item => ['queued', 'inspecting', 'awaiting_review', 'generating', 'finalizing'].includes(item.status));
  const editions = (audiobookPublishedEdition ? 1 : 0) + audiobookManagedEditions.length;
  const chapters = audiobookPublishedEdition ? audiobookChapters.length : 0;
  const jobs = audiobookJobs.length;
  const progress = audiobookProgress ? 1 : 0;
  audiobookPublishedEdition = null;
  audiobookJobs = [];
  audiobookJobPolls = 0;
  audiobookProgress = null;
  audiobookManagedEditions = [];
  return {
    err: 'ok',
    deleted: {
      editions,
      chapters,
      jobs,
      progress,
      bookmarks: 0,
      sessions: 0,
      daily_stats: 0,
      podcast_audits: 0,
      podcast_preferences: 0,
      active_jobs_cancelled: activeJobs.length,
    },
  };
}));

router.post('/api/book/:bookId/audio-jobs', eventHandler(async (event) => {
  const body = await readBody(event);
  const bookId = Number(getRouterParam(event, 'bookId'));
  const book = audiobookBook(bookId);
  if (book.media_type === 'comic') {
    return { err: 'media_type.not_supported', msg: '漫画不支持生成有声书' };
  }
  if (!['EPUB', 'TXT'].some(format => audiobookBookFormats(book).has(format))) {
    return { err: 'format.not_supported', msg: '生成有声书需要 EPUB 或 TXT 格式' };
  }
  const duplicate = audiobookJobs.find(item => (
    Number(item.book_id) === bookId && ['queued', 'inspecting', 'awaiting_review', 'generating', 'finalizing'].includes(item.status)
  ));
  if (duplicate) return { err: 'ok', job: duplicate, deduplicated: true };
  const job = {
    id: 1,
    book_id: bookId,
    edition_id: 1,
    creator_id: 1,
    mode: body?.mode || 'quick',
    status: 'queued',
    phase: 'QUEUED',
    priority: 0,
    config: { engine: body?.engine || 'edgetts', speed: body?.speed || 'x1.0' },
    chapter_selection: body?.chapters || '',
    progress: 0,
    data: {},
    created_at: '2026-07-18T10:00:00',
    updated_at: '2026-07-18T10:00:00',
  };
  audiobookJobs = [job];
  audiobookJobPolls = 0;
  return { err: 'ok', job, deduplicated: false };
}));

// Set an explicit v2 snapshot for SSR tests; normal legacy fixtures keep auto progression.
router.post('/_test/audiobook-jobs', eventHandler(async (event) => {
  const body = await readBody(event);
  audiobookJobs = body.jobs;
  audiobookJobPolls = 0;
  return { err: 'ok' };
}));

router.get('/api/audio-studios', eventHandler((event) => {
  const ids = getQuery(event).include_legacy === '1'
    ? new Set(audiobookJobs.filter(job => !job.config?.studio).map(job => job.book_id))
    : new Set();
  const projects = [...ids].map(id => {
    const book = audiobookBook(id);
    const published = audiobookPublishedEdition?.book_id === id;
    return {
      book_id: id, title: book.title, book_title: book.title, author: book.author,
      legacy: true, cover: book.img, saved_at: 0, published, versions: published ? 1 : 0, published_version: published ? 1 : 0,
    };
  });
  return { err: 'ok', projects };
}));

router.get('/api/book/:bookId/audio-studio', eventHandler(() => ({ err: 'not_found' })));

router.get('/api/audio-jobs', eventHandler((event) => {
  if (audiobookJobs.length && !audiobookJobs[0].generation) {
    audiobookJobPolls += 1;
    const job = audiobookJobs[0];
    if (job.mode === 'advanced' && audiobookJobPolls >= 2 && !job.data.confirmed) {
      job.status = 'awaiting_review';
      job.phase = 'AWAITING_REVIEW';
      job.progress = 0.2;
      job.script_available = true;
    } else if ((job.mode === 'quick' || job.data.confirmed) && audiobookJobPolls >= 2) {
      job.status = 'completed';
      job.phase = 'COMPLETED';
      job.progress = 1;
      audiobookPublishedEdition ||= audiobookEdition(job.book_id);
      job.script_available = true;
      if (job.data.revision) {
        const candidate = audiobookManagedEditions.find(item => item.id === job.edition_id);
        if (candidate) candidate.status = 'ready';
      }
    } else if (job.status === 'queued') {
      job.status = 'generating';
      job.phase = 'GENERATING';
      job.progress = 0.35;
    }
  }
  const { job_id, legacy_book_id } = getQuery(event);
  const jobs = audiobookJobs.filter(job => (!job_id || String(job.id) === job_id)
    && (!legacy_book_id || (String(job.book_id) === legacy_book_id && !job.config?.studio)));
  return { err: 'ok', jobs: jobs.map(audiobookJobPayload) };
}));

router.patch('/api/audio-job/:jobId', eventHandler(async (event) => {
  const body = await readBody(event);
  const job = audiobookJobs[0];
  if (!job) return { err: 'not_found' };
  if (body?.action === 'cancel') {
    job.status = 'cancelled';
    job.phase = 'CANCELLED';
  } else if (body?.action === 'retry') {
    job.status = 'queued';
    job.phase = 'QUEUED';
    audiobookJobPolls = 0;
  }
  return { err: 'ok', job };
}));

const workspacePayload = () => ({
  revision: `mock-${audiobookJobPolls}`,
  characters: [
    { name: '旁白', position: '旁白', type: '人类', gender: '男', age: '中年', region: '中国', description: '沉稳', speed: 'x1.0', voice_overrides: '' },
    { name: '林夏', position: '女主角', type: '人类', gender: '女', age: '青年', region: '城市', description: '清亮', speed: 'x1.0', voice_overrides: '' },
  ],
  chapters: [
    { number: 1, title: '第一章 雾中的来客', volume: '', lines: ['[旁白] 海雾漫过码头。', '[林夏] 那封信终于来了。'] },
    { number: 2, title: '第二章 灯塔来信', volume: '', lines: ['[旁白] 灯塔在远处亮起。'] },
  ],
  editable: true,
  normalization: {
    version: 1,
    chapters_before: 4,
    chapters_after: 2,
    segments_before: 2,
    segments_after: 4,
    removed_chapter_count: 2,
    renamed_chapter_count: 2,
    removed_noncontent_block_count: 8,
    locator_unmapped_count: 0,
  },
  revision_info: {},
});

router.get('/api/audio-job/:jobId/workspace', eventHandler(() => ({
  err: 'ok',
  workspace: { ...audiobookWorkspace, editable: audiobookJobs[0]?.status === 'awaiting_review' },
  job: audiobookJobs[0],
})));
router.patch('/api/audio-job/:jobId/workspace', eventHandler(async (event) => {
  const body = await readBody(event);
  if (body?.kind === 'chapter' && String(body.text || '').includes('[未知角色]')) {
    return { err: 'script.invalid', msg: '章节脚本校验失败', errors: [{ line: 1, message: '未定义角色：未知角色' }] };
  }
  if (body?.kind === 'chapter') {
    const chapter = audiobookWorkspace.chapters.find(item => item.number === Number(body.chapter_number));
    chapter.lines = String(body.text || '').split('\n').filter(Boolean);
  }
  audiobookWorkspace.revision = `mock-${Date.now()}`;
  return { err: 'ok', workspace: audiobookWorkspace };
}));
router.post('/api/audio-job/:jobId/confirm', eventHandler(async (event) => {
  const body = await readBody(event);
  const job = audiobookJobs[0];
  job.status = 'queued';
  job.phase = 'QUEUED';
  job.data = {
    ...job.data,
    confirmed: true,
    revision: job.data.revision ? { ...job.data.revision, scope: body?.scope || 'book', chapter_number: body?.chapter_number } : undefined,
  };
  job.chapter_selection = body?.scope === 'chapter' ? String(body.chapter_number) : '';
  audiobookJobPolls = 0;
  return { err: 'ok', job };
}));

router.post('/api/audio/:editionId/revisions', eventHandler((event) => {
  const sourceId = Number(getRouterParam(event, 'editionId'));
  const editionId = Math.max(3, ...audiobookManagedEditions.map(item => item.id)) + 1;
  const edition = {
    ...audiobookEdition(),
    id: editionId,
    status: 'draft',
    revision_number: Math.max(
      audiobookPublishedEdition?.revision_number || 1,
      ...audiobookManagedEditions.map(item => item.revision_number || 1),
    ) + 1,
    revision_of_edition_id: sourceId,
    created_at: '2026-08-03T10:00:00',
    published_at: null,
  };
  edition.config = { ...edition.config, revision_number: edition.revision_number, revision_of_edition_id: sourceId };
  audiobookManagedEditions.unshift(edition);
  const job = {
    id: 1,
    book_id: 1,
    edition_id: editionId,
    creator_id: 1,
    mode: 'advanced',
    status: 'awaiting_review',
    phase: 'AWAITING_REVIEW',
    priority: 0,
    config: edition.config,
    chapter_selection: '',
    progress: 0.2,
    script_available: true,
    data: { revision: { source_edition_id: sourceId, structural_changed: false } },
    created_at: '2026-08-03T10:00:00',
    updated_at: '2026-08-03T10:00:00',
  };
  audiobookJobs = [job];
  audiobookJobPolls = 0;
  audiobookWorkspace = {
    ...workspacePayload(),
    normalization: {},
    revision_info: job.data.revision,
  };
  return { err: 'ok', edition, job };
}));

router.delete('/api/book/:bookId/audio-backups', eventHandler(() => {
  const historical = audiobookManagedEditions.filter(item => item.status === 'historical');
  const deleted = historical.slice(3);
  const deletedIds = new Set(deleted.map(item => item.id));
  audiobookManagedEditions = audiobookManagedEditions.filter(item => !deletedIds.has(item.id));
  return { err: 'ok', retention: 3, deleted_count: deleted.length, deleted_edition_ids: [...deletedIds], freed_bytes: deleted.length * 17688 };
}));

router.get('/api/audio/:editionId', eventHandler(() => ({
  err: 'ok',
  manifest: audiobookPublishedEdition || audiobookEdition(),
  progress: audiobookProgress,
})));
router.patch('/api/audio/:editionId', eventHandler(async (event) => {
  const body = await readBody(event);
  if (!['publish', 'rollback', 'delete'].includes(body?.action)) return { err: 'params.invalid' };
  const editionId = Number(getRouterParam(event, 'editionId'));
  const edition = audiobookManagedEditions.find(item => item.id === editionId);
  audiobookManagedEditions = audiobookManagedEditions.filter(item => item.id !== editionId);
  if (edition && body.action !== 'delete') {
    if (audiobookPublishedEdition) audiobookManagedEditions.unshift({ ...audiobookPublishedEdition, status: 'historical' });
    audiobookPublishedEdition = { ...edition, status: 'published', published_at: '2026-08-03T10:10:00' };
  }
  return { err: 'ok', edition: edition ? { ...edition, status: body.action === 'delete' ? 'deleted' : 'published' } : (audiobookPublishedEdition || audiobookEdition()) };
}));
router.get('/api/audio/:editionId/chapter/:number/timeline', eventHandler((event) => {
  const number = Number(getRouterParam(event, 'number'));
  return {
    err: 'ok',
    timeline: {
      chapter_number: number,
      segments: [
        { id: `c${number}-s1`, start_ms: 0, end_ms: 2100, text: '海雾漫过码头，灯塔在远处明灭。', locator: { href: `Text/chapter-${number}.xhtml`, css_selector: '#p-1' } },
        { id: `c${number}-s2`, start_ms: 2100, end_ms: 4200, text: '那封等待多年的信，终于到了。', locator: { href: `Text/chapter-${number}.xhtml`, css_selector: '#p-2' } },
      ],
    },
  };
}));
router.post('/api/audio/:editionId/sessions', eventHandler(() => ({ err: 'ok', session_id: 'abcdef123456' })));
router.patch('/api/audio-session/:sessionId', eventHandler(async (event) => {
  const body = await readBody(event);
  audiobookProgress = {
    chapter_id: body.chapter_id,
    position_ms: body.position_ms,
    segment_id: body.segment_id,
    listened_ms: body.listened_delta_ms,
    finished: body.completed,
    version: Number(body.version || 0) + 1,
  };
  return { err: 'ok', version: audiobookProgress.version };
}));

router.get('/api/audio-voices', eventHandler(() => ({
  err: 'ok',
  catalog: {
    scene_definitions: [{ id: 'narration', name: '旁白', text: '夜色渐深，灯火亮了起来。' }],
    voices: [
      { engine: 'edgetts', voice_id: 'zh-CN-YunxiNeural', name: '云希', gender: 'male', preview_available: false },
      { engine: 'edgetts', voice_id: 'zh-CN-XiaoxiaoNeural', name: '晓晓', gender: 'female', preview_available: false },
    ],
  },
})));

router.get('/api/me/podcast-subscription', eventHandler(() => ({
  err: 'ok',
  subscription: podcastTokenHint ? { active: true, token_hint: podcastTokenHint } : null,
})));
router.post('/api/me/podcast-subscription', eventHandler(() => {
  podcastTokenHint = 'e2e123';
  return { err: 'ok', feed_url: 'http://127.0.0.1:8080/podcast/v1/mock-token/feed.xml', token_hint: podcastTokenHint };
}));
router.delete('/api/me/podcast-subscription', eventHandler(() => {
  podcastTokenHint = '';
  return { err: 'ok' };
}));

router.get('/media/audio/:editionId/chapter/:number.mp3', eventHandler((event) => {
  const range = event.node.req.headers.range;
  const headers = { 'Content-Type': 'audio/wav', 'Accept-Ranges': 'bytes' };
  if (!range) return new Response(silentWav, { status: 200, headers: { ...headers, 'Content-Length': String(silentWav.length) } });
  const match = /^bytes=(\d+)-(\d*)$/.exec(range);
  const start = match ? Number(match[1]) : 0;
  const end = match && match[2] ? Math.min(Number(match[2]), silentWav.length - 1) : silentWav.length - 1;
  const body = silentWav.subarray(start, end + 1);
  return new Response(body, {
    status: 206,
    headers: { ...headers, 'Content-Length': String(body.length), 'Content-Range': `bytes ${start}-${end}/${silentWav.length}` },
  });
}));

router.get('/api/user/info', eventHandler(() => accessControlEnvelope() || ({
  err: 'ok',
  sys: {
    title: 'Talebook Mock',
    books: 100,
    authors: 50,
    publishers: 20,
    tags: 10,
    formats: 3,
    version: '1.0.0',
    users: 5,
    friends: friendLinks,
    show_network_library: showNetworkLibrary,
    main_page_require_login: mainPageRequireLogin,
    opds_enabled: true,
    webdav_enabled: true,
    FEEDBACK_URL: 'https://github.com/talebook/talebook/issues',
    sidebar_extra_html: '<img class="ma-auto footer-logo" style="max-width: 130px; height: auto;" src="/logo/link.png">',
    allow: { register: true, download: true, push: true, read: true, FEEDBACK: true },
    upload: { chunk_enabled: true, chunk_threshold: 8 * 1024 * 1024, chunk_size: 4 * 1024 * 1024 },
    demo_mode: demoMode
  },
  user: {
    is_login: isLoggedIn,
    id: isLoggedIn ? (isAdmin ? 'admin' : 'reader') : '',
    is_admin: isLoggedIn && isAdmin,
    can_merge_books: isLoggedIn && !demoMode,
    can_use_audio_studio: canUseAudioStudio(),
    nickname: isLoggedIn ? 'Admin' : '',
    avatar: '',
    extra: historyOverride || {},
    kindle_email: isLoggedIn ? 'test@kindle.com' : ''
  }
})));

router.post('/api/user/sign_in', eventHandler(async (event) => {
  const body = new URLSearchParams(await readBody(event) || '');
  if (body.get('username') !== 'admin' || body.get('password') !== 'admin') {
    return { err: 'params.invalid', msg: '用户名或密码错误' };
  }
  isLoggedIn = true;
  return { err: 'ok', msg: 'ok' };
}));

router.get('/api/user/sign_out', eventHandler(() => {
  isLoggedIn = false;
  return { err: 'ok', msg: '你已成功退出登录。' };
}));

router.get('/api/captcha/config', eventHandler(() => ({
  err: 'ok',
  config: { enabled: false, scenes: {} },
})));

router.post('/api/user/update', eventHandler(() => {
  const denied = accessControlEnvelope() || (!isLoggedIn && { err: 'user.need_login', msg: '请先登录' });
  if (denied) return denied;
  unreadMessages.push({
    id: nextMessageId++,
    title: '',
    status: 'success',
    create_time: '2026-12-11 12:00:00',
    data: { message: 'Settings saved.' },
  });
  return { err: 'ok' };
}));

router.get('/api/user/messages', eventHandler(() => accessControlEnvelope() || ({
  err: 'ok',
  messages: isLoggedIn ? unreadMessages : [],
})));

router.post('/api/user/messages', eventHandler(async (event) => {
  const denied = accessControlEnvelope() || (!isLoggedIn && { err: 'user.need_login', msg: '请先登录' });
  if (denied) return denied;
  const { id } = await readBody(event);
  unreadMessages = unreadMessages.filter(message => message.id !== id);
  return { err: 'ok' };
}));

const mockBookCover = `<svg xmlns="http://www.w3.org/2000/svg" width="180" height="240" viewBox="0 0 180 240">
  <defs><linearGradient id="g" x1="0" x2="1" y1="0" y2="1"><stop stop-color="#23384a"/><stop offset="1" stop-color="#bd752e"/></linearGradient></defs>
  <rect width="180" height="240" rx="10" fill="url(#g)"/><path d="M22 28h136M22 210h136" stroke="#f7e8cd" stroke-width="2" opacity=".7"/>
  <text x="90" y="116" text-anchor="middle" fill="#fff9ef" font-family="serif" font-size="27">百年孤独</text><text x="90" y="148" text-anchor="middle" fill="#f7e8cd" font-family="sans-serif" font-size="12">TALEBOOK</text>
</svg>`;

router.get('/get/cover/:id', eventHandler(() => (
  new Response(mockBookCover, { headers: { 'Content-Type': 'image/svg+xml' } })
)));

router.get('/get/thumb_60x80/:id', eventHandler(() => (
  new Response(mockBookCover, { headers: { 'Content-Type': 'image/svg+xml' } })
)));

router.get('/api/index', eventHandler(() => {
  console.log('[Mock] GET /api/index, isInstalled:', isInstalled);
  const accessError = accessControlEnvelope();
  if (accessError) return accessError;
  if (mainPageRequireLogin && !isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  return indexOverride || readJson('api_index.json') || { err: 'error', msg: 'mock not found' };
}));

router.get('/api/site/locale', eventHandler(() => ({ err: 'ok', site_default_locale: siteDefaultLocale })));

router.get('/api/welcome', eventHandler(() => {
  if (!inviteMode || isInvited) return { err: 'free', msg: 'No invitation required' };
  return { err: 'ok', msg: '', welcome: '请输入访问码' };
}));

router.post('/api/admin/install', eventHandler(async (event) => {
  const body = await readBody(event); // or parse multipart/form-data if needed
  // Simple mock
  isInstalled = true;
  siteDefaultLocale = body?.site_default_locale ?? '';
  return { err: 'ok', msg: 'Install success' };
}));

// Admin Settings
router.get('/api/admin/upgrade', eventHandler(() => ({ err: 'ok', status: { phase: 'idle' } })));

router.get('/api/admin/settings', eventHandler(() => ({
  err: 'ok',
  site_url: 'http://localhost:8000',
  sns: [
    { value: 'github', text: 'GitHub', link: 'https://github.com/settings/applications/new' },
    { value: 'google', text: 'Google', link: 'https://console.developers.google.com/' }
  ],
  settings: {
    site_title: 'Talebook Mock',
    site_default_locale: siteDefaultLocale,
    ALLOW_REGISTER: true,
    SHOW_NETWORK_LIBRARY: showNetworkLibrary,
    MAIN_PAGE_REQUIRE_LOGIN: mainPageRequireLogin,
    SOCIALS: [],
    FRIENDS: friendLinks,
    smtp_server: 'smtp.example.com',
    smtp_username: 'user',
    smtp_password: 'password',
    smtp_encryption: 'SSL',
    ALLOW_AUDIOBOOK_STUDIO: allowAudioStudio,
    AUDIOBOOK_BACKUP_RETENTION: 3,
    DOWNLOAD_FILENAME_FORMAT: 'id-title',
    ENABLE_KOREADER_SERVICE: true,

    KOBO_SYNC_ENABLED,

    ...downloadQuotaSettings,

  }
})));

router.post('/api/admin/settings', eventHandler(async (event) => {
  const body = await readBody(event);
  if (body?.site_default_locale !== undefined) {
    siteDefaultLocale = body.site_default_locale;
  }
  if (body?.ALLOW_AUDIOBOOK_STUDIO !== undefined) allowAudioStudio = body.ALLOW_AUDIOBOOK_STUDIO;
  if (body?.SHOW_NETWORK_LIBRARY !== undefined) {
    showNetworkLibrary = body.SHOW_NETWORK_LIBRARY !== false;
  }
  if (Array.isArray(body?.FRIENDS)) {
    friendLinks = body.FRIENDS;
  }
  if (body?.MAIN_PAGE_REQUIRE_LOGIN !== undefined) {
    mainPageRequireLogin = body.MAIN_PAGE_REQUIRE_LOGIN === true;
  }

  if (body?.KOBO_SYNC_ENABLED !== undefined) {
    KOBO_SYNC_ENABLED = body.KOBO_SYNC_ENABLED === true;
  }

  for (const key of ['ENABLE_DOWNLOAD_QUOTA', 'ENABLE_GUEST_DOWNLOAD_QUOTA']) {
    if (typeof body?.[key] === 'boolean') downloadQuotaSettings[key] = body[key];
  }
  for (const key of ['GLOBAL_DOWNLOAD_QUOTA', 'GUEST_DOWNLOAD_QUOTA']) {
    if (body?.[key] !== undefined && body[key] !== '' && !Number.isNaN(Number(body[key]))) {
      downloadQuotaSettings[key] = Number(body[key]);
    }

  }
  return { err: 'ok', msg: 'Settings saved' };
}));

router.post('/api/admin/testmail', eventHandler(() => ({
  err: 'ok',
  msg: 'Test email sent'
})));

router.get('/api/admin/log', eventHandler((event) => {
  const query = getQuery(event);
  const lines = Number(query.lines) || 500;
  const allLines = [
    '[I 260101 12:00:00 admin:1] mock info line',
    '[W 260101 12:00:01 admin:2] mock warning line',
    '[E 260101 12:00:02 admin:3] mock error line'
  ];
  return {
    err: 'ok',
    lines: allLines.slice(0, lines),
    total: allLines.length,
    file: '/data/log/talebook.log'
  };
}));

router.get('/api/admin/trash', eventHandler(() => ({
  err: 'ok',
  items: trashBooks,
  total: trashBooks.length,
  total_size: trashBooks.reduce((total, item) => total + item.size, 0),
})));

router.patch('/api/admin/trash', eventHandler(async (event) => {
  const body = await readBody(event);
  const ids = new Set(body?.idlist || []);
  const restored = trashBooks.filter(item => ids.has(item.id)).map(item => item.id);
  trashBooks = trashBooks.filter(item => !ids.has(item.id));
  return { err: 'ok', restored, failures: [], msg: `${restored.length} restored` };
}));

router.delete('/api/admin/trash', eventHandler(async (event) => {
  const body = await readBody(event);
  if (body?.confirm !== true) return { err: 'params.confirm', msg: 'Confirmation required' };
  const ids = new Set(body?.idlist || []);
  const deleted = trashBooks.filter(item => ids.has(item.id)).map(item => item.id);
  trashBooks = trashBooks.filter(item => !ids.has(item.id));
  return { err: 'ok', deleted, failures: [], msg: `${deleted.length} deleted` };
}));

router.get('/api/admin/trash/size', eventHandler(() => ({
  err: 'ok',
  sizes: { trash: 0, upload: 0 },
})));

router.get('/api/admin/update', eventHandler(() => ({
  err: 'ok',
  status: {
    current_version: 'mock-1.0.0',
    latest_version: '',
    has_update: false,
    latest_release_url: '',
    latest_release_name: '',
    latest_release_body: '',
    check_error: null,
    last_check_time: null
  }
})));

// Admin Users - Use app.use to handle query params
app.use('/api/admin/users', eventHandler(async (event) => {
  if (event.method === 'GET') {
    const items = [
      {
        id: 1,
        username: 'admin',
        email: 'admin@example.com',
        is_admin: true,
        is_active: true,
        is_demo: false,
        access_time: '2023-01-01 12:00:00',
        create_time: '2023-01-01 12:00:00',
        extra: {
          login_ip: '127.0.0.1',
          visit_history: Array(10).fill('mock-book-id'),
          read_history: Array(1).fill('mock-book-id'),
          download_history: Array(3).fill('mock-book-id'),
          upload_history: Array(24).fill('mock-book-id')
        },
        can_login: true,
        can_upload: true,
        can_read: true,
        can_view: true
      },
      {
        id: 2,
        username: 'demo',
        email: 'demo@example.com',
        is_admin: false,
        is_active: true,
        is_demo: true,
        access_time: '2023-01-01 12:00:00',
        create_time: '2023-01-01 12:00:00',
        extra: {},
        can_login: true,
        can_upload: false,
        can_read: true,
        can_view: true
      }
    ];
    for (const item of items) {
      const quota = userDownloadQuotas[item.id] ?? -1;
      item.download_quota = quota;
      item.download_quota_used = userDownloadUsed[item.id] ?? 0;
      item.download_quota_limit = quota < 0
        ? Number(downloadQuotaSettings.GLOBAL_DOWNLOAD_QUOTA)
        : quota;
    }
    return {
      err: 'ok',
      users: {
        total: items.length,
        items,
      }
    };
  }
  if (event.method === 'POST') {
    const body = await readBody(event);
    if (body?.id && body.download_quota !== undefined) {
      userDownloadQuotas[body.id] = Number(body.download_quota);
    }
    return { err: 'ok', msg: 'User updated' };
  }
}));

// Admin Books
app.use('/api/admin/book/list', eventHandler(() => {
  const books = readJson('books.json') || [];
  return {
    err: 'ok',
    total: books.length,
    items: books.map(book => ({ ...book, can_merge: isLoggedIn && !demoMode }))
  };
}));

router.get('/api/admin/book/fill', eventHandler(() => ({
  err: 'ok',
  status: { total: 100, done: 10, fail: 0, skip: 90 }
})));

router.post('/api/admin/book/fill', eventHandler(() => ({
  err: 'ok',
  msg: 'Auto fill started'
})));

router.post('/api/admin/book/delete', eventHandler(() => ({
  err: 'ok',
  msg: 'Books deleted'
})));

router.post('/api/book/:id/delete', eventHandler(() => ({
  err: 'ok',
  msg: 'Book deleted'
})));

router.post('/api/book/:id/convert', eventHandler(() => ({
  err: 'ok',
  msg: 'Conversion started'
})));

router.post('/api/book/:id/edit', eventHandler(() => ({
  err: 'ok',
  msg: 'Book updated'
})));

router.get('/api/book/:id/refer', eventHandler(() => {
  const frames = [
    { err: 'ok' },
    { event: 'progress', failures: [], total: 2, completed: 0 },
    {
      title: 'Mock Metadata Result',
      author: 'Mock Author',
      author_sort: 'Mock Author',
      source: 'Online Source A',
      website: 'https://example.com/book/1',
      cover_url: '',
      provider_key: 'BookSource',
      provider_value: 'signed-token',
      comments: 'Mock metadata introduction'
    },
    {
      event: 'progress',
      failures: [{ source: 'Online Source B', code: 'timeout', message: '查询超时' }],
      total: 2,
      completed: 1
    },
    {
      event: 'summary',
      failures: [{ source: 'Online Source B', code: 'timeout', message: '查询超时' }],
      total: 2,
      completed: 1
    }
  ];
  return new Response(frames.map(frame => JSON.stringify(frame)).join('\n') + '\n', {
    headers: { 'Content-Type': 'application/x-ndjson' }
  });
}));

// Admin Imports
app.use('/api/admin/scan/list', eventHandler(() => ({
  err: 'ok',
  scan_dir: importSettings.scan_upload_path,
  import_mode: importSettings.import_mode,
  auto_watch_enabled: importSettings.auto_watch_enabled,
  watch_status: importSettings.watch_status,
  summary: { done: 5, todo: 2, failed: 0 },
  total: 2,
  items: [
    { id: 1, status: 'new', path: '/books/new1.epub', title: 'New Book 1', author: 'Author 1', create_time: '2023-01-02' },
    { id: 2, status: 'exist', path: '/books/exist.epub', title: 'Existing Book', author: 'Author 2', create_time: '2023-01-01' }
  ]
})));

router.get('/api/admin/import/email/settings', eventHandler(() => ({
    err: 'ok',
    settings: { enabled: false, host: '', port: 993, username: '', has_password: false, pulling: false, queue_revision: 0 },
})));

router.get('/api/admin/import/task', eventHandler(() => ({
    err: 'ok',
    task: { active: false, cancelled: false, kind: '', processed: 0, failed: 0 },
})));

router.get('/api/admin/import/settings', eventHandler(() => ({
  err: 'ok',
  settings: importSettings
})));

router.post('/api/admin/import/settings', eventHandler(async (event) => {
  const body = await readBody(event);
  importSettings = {
    ...importSettings,
    scan_upload_path: body.scan_upload_path,
    import_mode: body.import_mode,
    auto_watch_enabled: !!body.auto_watch_enabled,
    series_from_folder: body.series_from_folder ?? importSettings.series_from_folder,
    directory_check: {
      status: 'ok',
      path: body.scan_upload_path,
      readable: true,
      writable: body.scan_upload_path !== '/mock/read-only',
      in_allowed_roots: true,
      supported_file_count: 3,
      msg: body.scan_upload_path === '/mock/read-only'
        ? '目录不可写，仍可读取导入；剪切模式将不可用。'
        : '目录可用。发现 3 个支持格式文件。'
    },
    watch_status: body.auto_watch_enabled
      ? { state: 'scanning', queued: 0, running: 0, failed: 0, last_scan_at: null }
      : { state: 'off', queued: 0, running: 0, failed: 0, last_scan_at: null }
  };
  return { err: 'ok', msg: '导入设置已保存', settings: importSettings };
}));

router.post('/api/admin/import/directory/check', eventHandler(async (event) => {
  const body = await readBody(event);
  const targetPath = body.path || '/mock/scan/dir';
  if (targetPath === '/mock/missing') {
    return {
      err: 'ok',
      msg: '目录不存在，请检查路径或先在服务器上创建目录。',
      directory: {
        status: 'error',
        path: targetPath,
        readable: false,
        writable: false,
        in_allowed_roots: true,
        supported_file_count: 0,
        msg: '目录不存在，请检查路径或先在服务器上创建目录。'
      }
    };
  }
  return {
    err: 'ok',
    msg: targetPath === '/mock/read-only'
      ? '目录不可写，仍可读取导入；剪切模式将不可用。'
      : '目录可用。发现 3 个支持格式文件。',
    directory: {
      status: targetPath === '/mock/read-only' ? 'warning' : 'ok',
      path: targetPath,
      readable: true,
      writable: targetPath !== '/mock/read-only',
      in_allowed_roots: true,
      supported_file_count: 3,
      msg: targetPath === '/mock/read-only'
        ? '目录不可写，仍可读取导入；剪切模式将不可用。'
        : '目录可用。发现 3 个支持格式文件。'
    }
  };
}));

router.get('/api/admin/import/directory/list', eventHandler((event) => {
  const query = getQuery(event);
  const currentPath = query.path || '/mock/scan/dir';
  return {
    err: 'ok',
    path: currentPath,
    parent: currentPath === '/mock/scan/dir' ? '' : '/mock/scan/dir',
    allowed_roots: ['/mock/scan/dir'],
    items: [
      { name: 'incoming', path: '/mock/scan/dir/incoming', readable: true, writable: true, is_symlink: false, in_allowed_roots: true },
      { name: 'read-only', path: '/mock/read-only', readable: true, writable: false, is_symlink: false, in_allowed_roots: true }
    ]
  };
}));

router.get('/api/admin/import/watch/status', eventHandler(() => ({
  err: 'ok',
  watch_status: importSettings.watch_status
})));

router.get('/api/admin/import/task', eventHandler(() => ({
  err: 'ok',
  task: { active: false, kind: null, cancelled: false, processed: 0, failed: 0 }
})));

router.post('/api/admin/scan/run', eventHandler(() => ({
  err: 'ok',
  msg: 'Scan started'
})));

router.get('/api/admin/scan/status', eventHandler(() => ({
  err: 'ok',
  status: { new: 0 },
  summary: { done: 5, todo: 2, failed: 0 }
})));

router.post('/api/admin/import/run', eventHandler(() => ({
  err: 'ok',
  msg: 'Import started'
})));

router.get('/api/admin/import/status', eventHandler(() => ({
  err: 'ok',
  status: { ready: 0 },
  summary: { done: 6, todo: 1, failed: 0 }
})));

router.post('/api/admin/scan/delete', eventHandler(() => ({
  err: 'ok',
  msg: 'Record deleted'
})));

router.get('/api/recent', eventHandler(() => {
  return readJson('api_recent.json') || { err: 'error', msg: 'mock not found' };
}));

router.get('/api/library', eventHandler((event) => {
  const params = getQuery(event);
  const query = String(params.query || '').trim().toLowerCase();
  const title = String(params.title || '').trim().toLowerCase();
  const formats = [params.format ?? ''].flat().flatMap(value => value.split(','))
    .map(value => value.trim().toUpperCase()).filter(value => value && value !== '全部');
  const data = readJson('api_recent.json') || { title: '本地书库', total: 0, books: [] };
  const books = (data.books || []).map((book, index) => ({
    ...book,
    can_merge: isLoggedIn && !demoMode,
    available_formats: (book.available_formats || []).map(value => value.toUpperCase()),
    state: { read_state: index === 0 ? 2 : 0 },
  })).filter(book => {
    const bookTitle = book.title.toLowerCase();
    const matchesQuery = `${book.title} ${book.authors.join(' ')}`.toLowerCase().includes(query);
    return matchesQuery && bookTitle.includes(title)
      && (!formats.length || formats.some(format => book.available_formats.includes(format)));
  });
  const start = Math.max(0, Number.parseInt(params.start, 10) || 0);
  const size = Number.parseInt(params.size, 10);
  const stream = params.stream === '1';
  const pageSize = stream || Number.isNaN(size) ? 60 : Math.min(60, Math.max(1, size));
  const meta = { err: 'ok', title: '本地书库', total: books.length };
  const page = books.slice(start, start + pageSize);
  if (!stream) return { ...meta, books: page };
  const lines = [
    JSON.stringify(meta),
    ...page.map(book => JSON.stringify(book)),
  ];
  return new Response(`${lines.join('\n')}\n`, {
    headers: { 'Content-Type': 'application/x-ndjson' },
  });
}));

const libraryFilterItems = {
  publisher: Array.from({ length: 120 }, (_, index) => ({
    id: index + 1,
    name: `测试出版社${index + 1}`,
    count: 120 - index,
  })),
  author: Array.from({ length: 120 }, (_, index) => ({
    id: index + 1,
    name: `测试作者${index + 1}`,
    count: 120 - index,
  })),
  tag: Array.from({ length: 120 }, (_, index) => ({
    id: index + 1,
    name: `测试标签${index + 1}`,
    count: 120 - index,
  })),
  format: [
    { id: 'EPUB', name: 'EPUB', count: 96 },
    { id: 'PDF', name: 'PDF', count: 18 },
    { id: 'MOBI', name: 'MOBI', count: 6 },
  ],
  series: [{ id: 1, name: '测试丛书', count: 2 }],
  rating: [2, 4, 6, 8, 10].map(value => ({ id: value, name: value, count: 1 })),
};

for (const filter of Object.keys(libraryFilterItems)) {
  router.get(`/api/${filter}`, eventHandler(event => (
    metadataPage(filter, libraryFilterItems[filter], getQuery(event))
  )));
}

router.get('/api/hot', eventHandler(() => {
  return readJson('api_hot.json') || { err: 'error', msg: 'mock not found' };
}));

const getFinishedBooks = () => {
  if (finishedBooksOverride) return finishedBooksOverride;
  const books = readJson('books.json') || [];
  return books.slice(0, 1).map(book => ({
    ...book,
    state: { read_state: 2 },
  }));
};

router.get('/api/read-done', eventHandler(() => {
  const books = getFinishedBooks();
  return { err: 'ok', total: books.length, books };
}));

router.get('/api/reading', eventHandler(() => ({
  err: 'ok',
  total: readingBooksOverride?.length || 0,
  books: readingBooksOverride || [],
})));

// Search
const mockSearchFields = [
  { name: 'title', type: 'text', ops: ['contains', 'exact'], negate: true, label: '书名' },
  { name: 'author', type: 'text', ops: ['contains', 'exact'], negate: true, label: '作者' },
  { name: 'tag', type: 'text', ops: ['contains', 'exact'], negate: true, label: '标签' },
  { name: 'publisher', type: 'text', ops: ['contains', 'exact'], negate: true, label: '出版社' },
  { name: 'series', type: 'text', ops: ['contains', 'exact'], negate: true, label: '丛书' },
  { name: 'format', type: 'text', ops: ['contains', 'exact'], negate: true, label: '格式' },
  { name: 'rating', type: 'rating', ops: ['range'], negate: true, min: 0, max: 5, label: '评分' },
  { name: 'pubdate', type: 'date', ops: ['range'], negate: true, label: '出版日期' },
];

router.get('/api/search/fields', eventHandler(() => ({
  err: 'ok',
  schema_version: 1,
  fields: mockSearchFields,
  text_ops: ['contains', 'exact'],
  range_ops: ['range'],
  sort: {
    fields: [
      { name: 'title', label: '书名' },
      { name: 'author', label: '作者' },
      { name: 'tag', label: '标签' },
      { name: 'publisher', label: '出版社' },
      { name: 'series', label: '丛书' },
      { name: 'format', label: '格式' },
      { name: 'rating', label: '评分' },
      { name: 'pubdate', label: '出版日期' },
      { name: 'timestamp', label: '入库时间' },
      { name: 'id', label: '编号' },
    ],
    orders: ['asc', 'desc'],
    default: 'relevance',
  },
  limits: { max_clauses: 20, max_text_length: 200, max_raw_length: 500, max_raw_depth: 8, max_rating: 5 },
  raw: { enabled: true, max_length: 500, max_depth: 8, fields: ['title', 'authors', 'author', 'tags', 'tag', 'publisher', 'series', 'formats', 'format', 'rating', 'pubdate'] },
})));

const mockFieldValues = (book, field) => {
  if (field === 'title') return [book.title || ''];
  if (field === 'author') return book.authors || [book.author || ''];
  if (field === 'tag') return book.tags || [];
  if (field === 'publisher') return [book.publisher || ''];
  if (field === 'series') return [book.series || ''];
  if (field === 'format') return book.available_formats || [];
  return [];
};

const mockClauseExpression = (clause) => {
  const calibre = { author: 'authors', tag: 'tags', format: 'formats' }[clause.field] || clause.field;
  if (clause.field === 'rating' || clause.field === 'pubdate') {
    const parts = [];
    if (clause.min !== null && clause.min !== undefined && clause.min !== '') parts.push(`${calibre}:>=${clause.min}`);
    if (clause.max !== null && clause.max !== undefined && clause.max !== '') parts.push(`${calibre}:<=${clause.max}`);
    let expression = parts.join(' and ');
    if (parts.length > 1) expression = `(${expression})`;
    return clause.negate ? `not (${expression})` : expression;
  }
  const escapeQuoted = value => String(value || '').replace(/\\/g, '\\\\').replace(/"/g, '\\"');
  let expression = clause.op === 'exact'
    ? `${calibre}:"=${escapeQuoted(clause.value)}`
    : `${calibre}:"${escapeQuoted('\\' + String(clause.value || ''))}"`;
  return clause.negate ? `not (${expression})` : expression;
};

const mockClauseText = (clause) => {
  const labels = { title: '书名', author: '作者', tag: '标签', publisher: '出版社', series: '丛书', format: '格式', rating: '评分', pubdate: '出版日期' };
  const label = labels[clause.field] || clause.field;
  let text;
  if (clause.field === 'rating' || clause.field === 'pubdate') {
    if (clause.min !== null && clause.min !== undefined && clause.min !== '' && clause.max !== null && clause.max !== undefined && clause.max !== '') {
      text = `${label}在 ${clause.min} 至 ${clause.max} 之间`;
    } else if (clause.min !== null && clause.min !== undefined && clause.min !== '') {
      text = `${label}不低于 ${clause.min}`;
    } else {
      text = `${label}不高于 ${clause.max}`;
    }
  } else if (clause.op === 'exact') {
    text = `${label}等于“${clause.value}”`;
  } else {
    text = `${label}包含“${clause.value}”`;
  }
  return clause.negate ? `排除：${text}` : text;
};

const mockClauseMatches = (book, clause) => {
  let matched = false;
  if (clause.field === 'rating') {
    const rating = Math.floor(Number(book.rating || 0) / 2);
    const min = clause.min === null || clause.min === undefined || clause.min === '' ? null : Number(clause.min);
    const max = clause.max === null || clause.max === undefined || clause.max === '' ? null : Number(clause.max);
    matched = (min === null || rating >= min) && (max === null || rating <= max);
  } else if (clause.field === 'pubdate') {
    const value = String(book.pubdate || '').slice(0, 10);
    const min = clause.min ? (String(clause.min).length === 4 ? `${clause.min}-01-01` : String(clause.min)) : null;
    const max = clause.max ? (String(clause.max).length === 4 ? `${clause.max}-12-31` : String(clause.max)) : null;
    matched = (!min || value >= min) && (!max || value <= max);
  } else {
    const values = mockFieldValues(book, clause.field).map(item => String(item).toLowerCase());
    const needle = String(clause.value || '').toLowerCase();
    matched = clause.op === 'exact' ? values.includes(needle) : values.some(item => item.includes(needle));
  }
  return clause.negate ? !matched : matched;
};

const parseMockFilters = (raw) => {
  if (!raw) return { filters: null, error: null };
  try {
    const payload = typeof raw === 'string' ? JSON.parse(raw) : raw;
    if (!payload || typeof payload !== 'object' || !Array.isArray(payload.clauses) || !payload.clauses.length) {
      return { filters: null, error: { path: 'filters.clauses', code: 'clauses.empty', message: '请至少添加一个筛选条件' } };
    }
    if (payload.match && !['all', 'any'].includes(payload.match)) {
      return { filters: null, error: { path: 'filters.match', code: 'match.invalid', message: '顶层组合只能是全部满足或任一满足' } };
    }
    for (const [index, clause] of payload.clauses.entries()) {
      if (!clause || !mockSearchFields.some(field => field.name === clause.field)) {
        return { filters: null, error: { path: `filters.clauses[${index}].field`, code: 'field.unsupported', message: '不支持的筛选字段' } };
      }
      if (clause.field === 'rating' || clause.field === 'pubdate') {
        if ((clause.min === undefined || clause.min === null || clause.min === '') && (clause.max === undefined || clause.max === null || clause.max === '')) {
          return { filters: null, error: { path: `filters.clauses[${index}].min`, code: 'range.required', message: '请至少填写范围的一个端点' } };
        }
      } else if (!String(clause.value ?? '').trim()) {
        return { filters: null, error: { path: `filters.clauses[${index}].value`, code: 'value.required', message: '请输入筛选值' } };
      }
    }
    return { filters: payload, error: null };
  } catch {
    return { filters: null, error: { path: 'filters', code: 'filters.invalid_json', message: '筛选条件不是有效的 JSON' } };
  }
};

router.get('/api/search', eventHandler((event) => {
  const query = getQuery(event);
  const name = String(query.name || '').trim();
  const { filters, error } = parseMockFilters(query.filters);
  if (error) {
    return { err: 'params.search.invalid', msg: '搜索条件有误', errors: [error] };
  }
  if (!name && !filters) {
    return { err: 'params.invalid', msg: '请输入搜索关键字' };
  }
  let books = readJson('books.json') || [];
  const clauses = [];
  if (filters) {
    const match = filters.match === 'any' ? 'any' : 'all';
    const normalizedClauses = [];
    let canonical;
    if (name) {
      const escaped = name.replace(/\\/g, '\\\\').replace(/"/g, '\\"');
      clauses.push({ index: 0, kind: 'keyword', op: 'contains', value: name, text: `关键词“${name}”`, canonical: `"${escaped}"` });
      books = books.filter(book => (`${book.title || ''} ${(book.authors || []).join(' ')}`).includes(name));
    }
    for (const [index, clause] of filters.clauses.entries()) {
      clauses.push({
        index,
        kind: 'filter',
        field: clause.field,
        op: clause.field === 'rating' || clause.field === 'pubdate' ? 'range' : (clause.op || 'contains'),
        negate: Boolean(clause.negate),
        text: mockClauseText(clause),
        canonical: mockClauseExpression(clause),
        ...(clause.field === 'rating' || clause.field === 'pubdate' ? { min: clause.min ?? null, max: clause.max ?? null } : { value: clause.value }),
      });
      normalizedClauses.push(clause.field === 'rating' || clause.field === 'pubdate'
        ? { field: clause.field, op: 'range', min: clause.min ?? null, max: clause.max ?? null, negate: Boolean(clause.negate) }
        : { field: clause.field, op: clause.op || 'contains', value: String(clause.value || '').trim(), negate: Boolean(clause.negate) });
    }
    const connector = match === 'any' ? ' or ' : ' and ';
    const filterExpression = filters.clauses.map(mockClauseExpression).join(connector);
    const keywordClause = name ? clauses[0] : null;
    const filterText = (match === 'any' ? '任一满足：' : '全部满足：') + filters.clauses.map(mockClauseText).join(match === 'any' ? ' 或 ' : ' 且 ');
    canonical = keywordClause ? `(${keywordClause.canonical}) and (${filterExpression})` : filterExpression;
    const humanReadable = keywordClause ? `${keywordClause.text}；${filterText}` : filterText;
    books = books.filter(book => {
      const matched = filters.clauses.map(clause => mockClauseMatches(book, clause));
      return match === 'any' ? matched.some(Boolean) : matched.every(Boolean);
    });
    const sortField = query.sort ? String(query.sort) : '';
    const sortOrder = query.order === 'desc' ? 'desc' : 'asc';
    if (sortField) {
      const sortValue = book => {
        if (sortField === 'author') return (book.authors || []).join(' ').toLowerCase();
        if (sortField === 'rating') return Number(book.rating || 0);
        if (sortField === 'pubdate' || sortField === 'timestamp') return String(book[sortField] || '');
        return String(book[sortField] || '').toLowerCase();
      };
      books = books.slice().sort((a, b) => {
        const av = sortValue(a);
        const bv = sortValue(b);
        const result = av < bv ? -1 : av > bv ? 1 : 0;
        return sortOrder === 'desc' ? -result : result;
      });
    }
    const total = books.length;
    const start = Number(query.start) || 0;
    const size = Number(query.size) || 60;
    return {
      err: 'ok',
      title: `搜索：${name || humanReadable}`,
      total,
      hit_count: total,
      canonical_query: canonical,
      human_readable: humanReadable,
      clauses,
      books: books.slice(start, start + size),
      search: {
        mode: 'structured',
        schema_version: 1,
        canonical_query: canonical,
        human_readable: humanReadable,
        match,
        keyword: name,
        clauses,
        filters: { schema_version: 1, match, clauses: normalizedClauses },
        sort: sortField || null,
        order: sortField ? sortOrder : null,
        hit_count: total,
      },
    };
  }
  books = books.filter(b => b.title.includes(name));
  if (query.sort) {
    const sortField = String(query.sort);
    const sortOrder = query.order === 'desc' ? 'desc' : 'asc';
    books = books.slice().sort((a, b) => {
      let av = sortField === 'rating' ? Number(a.rating || 0) : String(a[sortField] || '').toLowerCase();
      let bv = sortField === 'rating' ? Number(b.rating || 0) : String(b[sortField] || '').toLowerCase();
      const result = av < bv ? -1 : av > bv ? 1 : 0;
      return sortOrder === 'desc' ? -result : result;
    });
  }
  const total = books.length;
  const start = Number(query.start) || 0;
  const size = Number(query.size) || 60;
  const rawClauses = [{ index: 0, kind: 'raw', text: `原始查询：${name}`, canonical: name }];
  return {
    err: 'ok',
    title: `搜索：${name}`,
    total,
    hit_count: total,
    canonical_query: name,
    human_readable: `原始查询：${name}`,
    clauses: rawClauses,
    books: books.slice(start, start + size),
    search: {
      mode: 'raw',
      schema_version: 1,
      canonical_query: name,
      human_readable: `原始查询：${name}`,
      match: null,
      keyword: '',
      raw_query: name,
      clauses: rawClauses,
      filters: null,
      sort: query.sort ? String(query.sort) : null,
      order: query.sort ? (query.order === 'desc' ? 'desc' : 'asc') : null,
      hit_count: total,
    },
  };
}));

const getShelfBooks = () => {
  const books = readJson('books.json') || [];
  return books
    .filter(book => shelfBookIds.has(Number(book.id)))
    .map((book) => {
      const reading = readingStateByBookId.get(Number(book.id));
      return {
        ...book,
        state: {
          favorite: 0,
          favorite_date: null,
          wants: 1,
          wants_date: '2023-01-01T00:00:00',
          read_state: reading?.readState || 0,
          read_date: reading?.readDate || null,
          online_read: 0,
          download: 0,
        },
      };
    });
};

router.get('/api/shelf', eventHandler(() => {
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  const shelfBooks = getShelfBooks();
  return {
    err: 'ok',
    title: '我的书架',
    total: shelfBooks.length,
    books: shelfBooks,
  };
}));

router.post('/api/book/:id/shelf', eventHandler(async (event) => {
  const id = Number(getRouterParam(event, 'id'));
  const body = await readBody(event);
  if (body && body.shelf) {
    shelfBookIds.add(id);
    return { err: 'ok', msg: '加入书架成功' };
  }
  shelfBookIds.delete(id);
  return { err: 'ok', msg: '移除书架成功' };
}));

router.get('/api/book/:id/readstate', eventHandler((event) => {
  const id = Number(getRouterParam(event, 'id'));
  const reading = readingStateByBookId.get(id);
  return {
    err: 'ok',
    favorite: false,
    wants: shelfBookIds.has(id),
    read_state: reading?.readState || 0,
    read_date: reading?.readDate || null,
    favorite_date: null,
    wants_date: shelfBookIds.has(id) ? '2023-01-01T00:00:00' : null,
    online_read: 0,
    download: 0,
  };
}));

router.post('/api/book/:id/readstate', eventHandler(async (event) => {
  const id = Number(getRouterParam(event, 'id'));
  const body = await readBody(event);
  const readState = Number(body?.read_state || 0);
  if (![0, 1, 2].includes(readState)) {
    return { err: 'params.invalid', msg: 'Invalid reading state' };
  }
  readingStateByBookId.set(id, {
    readState,
    readDate: new Date().toISOString(),
  });
  return {
    err: 'ok',
    msg: 'Reading state updated',
  };
}));

// Book detail pages load the public review summary/list for every visitor and
// the current reader's review for signed-in users. Keep these endpoints
// successful in the shared browser mock so unrelated detail-page tests do not
// open the global HTTP error dialog on an unhandled 404.
router.get('/api/book/:id/social-stats', eventHandler(() => ({
  err: 'ok',
  rating_average: null,
  rating_count: 0,
  reading_count: 0,
  finished_count: 0,
  favorite_count: 0,
  recommend_count: 0,
})));

router.get('/api/book/:id/reviews', eventHandler(() => ({
  err: 'ok',
  reviews: [],
  total: 0,
})));

router.get('/api/book/:id/review', eventHandler(() => {
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  return { err: 'ok', review: null };
}));

router.get('/api/user/kobo', eventHandler(() => ({
  err: 'ok',
  enabled: true,
  token: koboToken,
  endpoint_path: koboToken ? `/kobo/${koboToken}` : null,
  device_count: koboToken ? 1 : 0,
})));

router.post('/api/user/kobo', eventHandler(() => {
  koboToken = 'mock-kobo-token';
  return {
    err: 'ok',
    enabled: true,
    token: koboToken,
    endpoint_path: `/kobo/${koboToken}`,
    device_count: 1,
  };
}));

router.delete('/api/user/kobo', eventHandler(() => {
  koboToken = null;
  return { err: 'ok', msg: 'Kobo 同步地址已重置' };
}));

router.get('/api/user/devices', eventHandler(() => {
  const defaultPorts = { boox: 8085 };
  const deviceTypes = pluginInstallations
    .filter(installation => installation.enabled && installation.status === 'active')
    .filter(installation => installation.definition.capabilities.includes('integrations.push'))
    .map((installation) => {
      const value = installation.definition.ui.device_type;
      return {
        text: installation.definition.name,
        value,
        default_port: defaultPorts[value] || 12121,
      };
    });
  return { err: 'ok', devices: [], device_types: deviceTypes };
}));

router.get('/read-comic/:id', eventHandler((event) => {
  const id = Number(getRouterParam(event, 'id'));
  if (!isLoggedIn) {
    return new Response('', { status: 302, headers: { Location: '/login' } });
  }
  if (id !== 14) return new Response('书籍不存在', { status: 404 });
  return new Response(`<!doctype html><html><body><main id="comic-reader-host" data-book-id="${id}">Mock comic reader</main></body></html>`, {
    headers: { 'Content-Type': 'text/html; charset=UTF-8' },
  });
}));

router.get('/api/book/:id/comic/pages', eventHandler((event) => {
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  const id = Number(getRouterParam(event, 'id'));
  if (id !== 14) return { err: 'comic.book_not_found', msg: '书籍不存在' };
  return {
    err: 'ok',
    contract_version: 1,
    book_id: id,
    title: '图片漫画样例',
    format: 'CBZ',
    revision: 'mock-revision',
    pages_count: 3,
    pages: [0, 1, 2].map(index => ({
      id: `mock-revision:${index}`,
      index,
      url: `/api/book/${id}/comic/pages/${index}?revision=mock-revision`,
      width: index === 2 ? 1400 : 900,
      height: index === 2 ? 900 : 1300,
      mime_type: 'image/svg+xml'
    }))
  };
}));

router.get('/api/book/:id/comic/pages/:index', eventHandler((event) => {
  if (!isLoggedIn) return new Response('请先登录', { status: 401 });
  const id = Number(getRouterParam(event, 'id'));
  const index = Number(getRouterParam(event, 'index'));
  const revision = getQuery(event).revision;
  if (id !== 14 || ![0, 1, 2].includes(index)) return new Response('漫画页码超出范围', { status: 404 });
  if (revision !== 'mock-revision') return new Response('漫画页面列表已更新', { status: 409 });
  const palettes = [
    ['#1f2937', '#d97706'],
    ['#172554', '#0ea5e9'],
    ['#3f0d2c', '#ec4899']
  ];
  const [start, end] = palettes[index];
  const width = index === 2 ? 1400 : 900;
  const height = index === 2 ? 900 : 1300;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop stop-color="${start}"/><stop offset="1" stop-color="${end}"/></linearGradient></defs><rect width="100%" height="100%" fill="url(#g)"/><circle cx="${width * .72}" cy="${height * .3}" r="${Math.min(width, height) * .18}" fill="#fff" opacity=".12"/><text x="50%" y="47%" text-anchor="middle" fill="#fff" font-family="sans-serif" font-size="96" font-weight="700">TALEBOOK</text><text x="50%" y="57%" text-anchor="middle" fill="#fff" font-family="sans-serif" font-size="48">漫画页 ${index + 1}</text></svg>`;
  return new Response(svg, {
    headers: {
      'Content-Type': 'image/svg+xml',
      'Cache-Control': 'private, max-age=3600, immutable',
      'X-Content-Type-Options': 'nosniff'
    }
  });
}));

router.get('/api/book/:id/comic/progress', eventHandler((event) => {
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  const id = Number(getRouterParam(event, 'id'));
  return { err: 'ok', progress: comicProgressByBookId.get(id) || {}, update_time: null };
}));

router.post('/api/book/:id/comic/progress', eventHandler(async (event) => {
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  const id = Number(getRouterParam(event, 'id'));
  const body = await readBody(event);
  if (!body?.progress || body.progress.kind !== 'comic') return { err: 'comic.progress_invalid', msg: '漫画阅读进度参数错误' };
  comicProgressByBookId.set(id, body.progress);
  return { err: 'ok', progress: body.progress };
}));


// The book detail page probes TXT parsing state for every format. Keep the
// mock response successful so that this background probe does not open the
// application's global error dialog during unrelated browser flows.
router.get('/api/book/txt/init', eventHandler(() => ({
  err: 'ok',
  msg: '未解析',
})));

router.get('/api/book/:id/annotations', eventHandler((event) => {
  if (annotationPermissionDenied) return { err: 'params.book.invalid', msg: '无权访问' };
  const bookId = Number(getRouterParam(event, 'id'));
  const query = getQuery(event);
  let annotations = annotationsByBookId.get(bookId) || [];
  if (query.scope === 'public') annotations = annotations.filter(annotation => !annotation.is_private);
  if (query.scope === 'mine') annotations = annotations.filter(annotation => annotation.can_edit);
  if (query.chapter !== undefined) annotations = annotations.filter(annotation => annotation.chapter === query.chapter);
  if (query.source_name) {
    annotations = annotations.filter(annotation => {
      if (query.source_name === 'talebook') return !annotation.sources.length;
      return annotation.sources.some(source => source.source_name === query.source_name);
    });
  }
  return { err: 'ok', annotations };
}));

router.post('/api/book/:id/annotations', eventHandler(async (event) => {
  const bookId = Number(getRouterParam(event, 'id'));
  const body = await readBody(event);
  if (!body?.client_id || !['highlight', 'note', 'bookmark', 'chapter_comment'].includes(body.annotation_type)) {
    return { err: 'params.invalid', msg: '笔记参数错误' };
  }
  const annotations = annotationsByBookId.get(bookId) || [];
  const existing = annotations.find(item => item.client_id === body.client_id);
  const annotation = {
    ...(existing || {}),
    id: existing?.id || Math.max(100, ...annotations.map(item => item.id)) + 1,
    book_id: bookId,
    client_id: body.client_id,
    annotation_type: body.annotation_type,
    is_private: body.is_private !== false,
    can_edit: true,
    cfi: body.cfi || null,
    chapter: body.chapter || '',
    quote_text: body.quote_text || '',
    content: body.content || '',
    color: body.color || '',
    created_at: existing?.created_at || new Date().toISOString(),
    updated_at: new Date().toISOString(),
    sources: existing?.sources || [],
  };
  annotationsByBookId.set(bookId, [...annotations.filter(item => item !== existing), annotation]);
  return { err: 'ok', annotation, created: !existing, sync_enqueued: !annotation.is_private };
}));

router.delete('/api/book/:id/annotations/:annotationId', eventHandler((event) => {
  const bookId = Number(getRouterParam(event, 'id'));
  const annotationId = Number(getRouterParam(event, 'annotationId'));
  const annotations = annotationsByBookId.get(bookId) || [];
  const annotation = annotations.find(item => item.id === annotationId);
  if (!annotation?.can_edit) return { err: 'annotation.not_found', msg: '笔记不存在' };
  annotationsByBookId.set(bookId, annotations.filter(item => item.id !== annotationId));
  return { err: 'ok', deleted: 1 };
}));

const mockAnnotationBook = (bookId) => (readJson('books.json') || []).find(book => Number(book.id) === Number(bookId)) || {};

const mockAnnotationCategoryData = () => {
  const categories = new Map();
  for (const [bookId, annotations] of annotationsByBookId.entries()) {
    const book = mockAnnotationBook(bookId);
    const tags = Array.isArray(book.tags) ? book.tags : [];
    for (const tag of tags) {
      if (!categories.has(tag)) categories.set(tag, { name: tag, annotation_count: 0, book_count: 0 });
      const item = categories.get(tag);
      item.annotation_count += annotations.length;
      item.book_count += 1;
    }
  }
  return [...categories.values()].sort((a, b) => b.annotation_count - a.annotation_count || a.name.localeCompare(b.name));
};

router.get('/api/annotations/categories', eventHandler(() => {
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  if (annotationPermissionDenied) return { err: 'params.invalid', msg: '分类参数无效' };
  const categories = mockAnnotationCategoryData();
  return { err: 'ok', categories, total: categories.length };
}));

router.get('/api/annotations/categories/:category', eventHandler((event) => {
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  if (annotationPermissionDenied) return { err: 'params.invalid', msg: '分类参数无效' };
  const category = decodeURIComponent(getRouterParam(event, 'category') || '');
  const query = getQuery(event);
  const offset = Math.max(0, Number(query.cursor || 0));
  const limit = Math.min(100, Math.max(1, Number(query.limit || 20)));
  const groupBy = query.group_by === 'book' ? 'book' : 'list';
  const categoryItem = mockAnnotationCategoryData().find(item => item.name === category);
  if (!categoryItem) return { err: 'params.invalid', msg: '分类参数无效' };
  const all = [];
  for (const [bookId, annotations] of annotationsByBookId.entries()) {
    const book = mockAnnotationBook(bookId);
    const tags = Array.isArray(book.tags) ? book.tags : [];
    if (!tags.includes(category)) continue;
    for (const annotation of annotations) {
      const item = {
        ...annotation,
        book: {
          id: Number(bookId),
          title: book.title || '',
          author: book.author || (book.authors || []).join(', '),
          authors: book.authors || [],
          tags,
        },
      };
      if (!annotation.can_edit) {
        delete item.sources;
        delete item.client_id;
      }
      all.push(item);
    }
  }
  all.sort((a, b) => a.book_id - b.book_id || a.id - b.id);
  const page = all.slice(offset, offset + limit);
  const hasMore = all.length > offset + limit;
  const groups = [];
  if (groupBy === 'book') {
    for (const item of page) {
      let group = groups.find(entry => entry.book.id === item.book.id);
      if (!group) {
        group = { book: item.book, annotations: [] };
        groups.push(group);
      }
      group.annotations.push(item);
    }
  }
  return {
    err: 'ok',
    category: categoryItem,
    items: page,
    groups,
    total: all.length,
    has_more: hasMore,
    next_cursor: hasMore ? String(offset + limit) : null,
    group_by: groupBy,
  };
}));

router.delete('/api/annotations', eventHandler((event) => {
  const query = getQuery(event);
  const bookId = Number(query.book_id);
  const annotations = annotationsByBookId.get(bookId) || [];
  let deleted = 0;
  for (const annotation of annotations) {
    annotation.sources = annotation.sources.filter(source => {
      const matches = source.source_name === query.source_name
        && source.source_connection_id === String(query.source_connection_id || '')
        && (!query.source_run_id || source.source_run_id === query.source_run_id);
      if (matches && (!annotationPartialRollback || deleted === 0)) {
        deleted += 1;
        return false;
      }
      return true;
    });
  }
  return { err: 'ok', sources_deleted: deleted, annotations_deleted: 0 };
}));

const wereadConnection = () => ({
  id: 88,
  installation_id: 6,
  owner_type: 'user',
  owner_id: 1,
  role: 'default',
  name: '微信读书',
  enabled: true,
  secret: { configured: wereadConfigured, mask: wereadConfigured ? '••••test' : '' },
});

router.post('/api/plugins/connections', eventHandler(async (event) => {
  const body = await readBody(event);
  if (body?.plugin_key === 'talebook.combo.weread') {
    if (body?.credentials?.api_key) wereadConfigured = true;
    return { err: 'ok', connection: wereadConnection() };
  }
  if (body?.plugin_key === 'talebook.annotation.brs') {
    if (body?.credentials?.email && body?.credentials?.password) brsConfigured = true;
    brsConfig = body?.config || {};
    return { err: 'ok', connection: brsConnection() };
  }
  return { err: 'plugin.not_found', msg: 'plugin not found' };
}));

router.get('/api/plugins/talebook.combo.weread', eventHandler(() => ({
  err: 'ok',
  plugin: { plugin_key: 'talebook.combo.weread', extra_features: {} },
  connections: wereadConfigured ? [wereadConnection()] : [],
  runs: [...wereadRuns.values()].map(value => value.run),
})));

const brsConnection = () => ({
  id: 89,
  installation_id: pluginInstallations.find(item => item.plugin_key === 'talebook.annotation.brs')?.id,
  owner_type: 'user',
  owner_id: 1,
  role: 'default',
  name: 'talebook-brs',
  enabled: true,
  health: 'unknown',
  config: { ...brsConfig },
  secret: { configured: brsConfigured, mask: brsConfigured ? '••••mail' : '' },
});

router.get('/api/plugins/talebook.annotation.brs', eventHandler(() => {
  const installation = pluginInstallations.find(item => item.plugin_key === 'talebook.annotation.brs');
  return {
    err: 'ok',
    plugin: pluginDefinitions.find(item => item.plugin_key === 'talebook.annotation.brs'),
    installation,
    connections: brsConfigured ? [brsConnection()] : [],
    runs: [],
  };
}));

router.get('/api/plugins/tools/books', eventHandler(() => ({
  err: 'ok',
  books: [{ id: 1, title: '测试书', authors: ['测试作者'], formats: ['EPUB', 'TXT'] }],
})));

async function mockWereadFeature(pluginKey, action, body) {
  if (pluginKey !== 'talebook.combo.weread') return { err: 'plugin.feature_not_supported', msg: 'Plugin feature is not supported' };
  if (body?.credentials?.api_key) wereadConfigured = true;
  const data = {
    search: {
      hasMore: 0,
      results: [{ title: '电子书', books: [{ bookInfo: { bookId: '3300045871', title: '活着', author: '余华', newRating: 920, deepLink: 'weread://bookDetail?bookId=3300045871' } }] }],
    },
    shelf: {
      books: [{ bookId: '3300045871', title: '活着', author: '余华', finishReading: 1, secret: 0 }],
      albums: [{ albumInfo: { albumId: 'audio-1', name: '三体广播剧', authorName: '刘慈欣', finishStatus: '已完结' }, albumInfoExtra: { secret: 1 } }],
      mp: { show: 1 },
    },
    statistics: { totalReadTime: 7260, readDays: 4, dayAverageReadTime: 1815, readStat: [{ stat: '读过', counts: '3本' }] },
    notebooks: { totalBookCount: 1, totalNoteCount: 3, books: [{ bookId: '3300045871', book: { title: '活着', author: '余华' }, noteCount: 1, reviewCount: 1, bookmarkCount: 1 }] },
    book_info: { bookId: '3300045871', title: '活着', author: '余华', publisher: '作家出版社', intro: '关于活着本身的故事。' },
    chapters: { chapters: [{ chapterUid: 12, title: '第一章' }] },
    progress: { book: { progress: 68, recordReadingTime: 3600 } },
    highlights: { updated: [{ bookmarkId: 'b1', markText: '人是为活着本身而活着的' }] },
    my_reviews: { reviews: [{ reviewId: 'r1', review: { content: '这句话值得反复读' } }] },
    popular_highlights: { items: [{ bookmarkId: 'p1', chapterUid: 12, range: '10-20', markText: '最初我们来到这个世界', totalCount: 128 }] },
    underline_stats: { underlines: [{ range: '10-20', count: 128, score: 99 }] },
    highlight_reviews: { reviews: [{ range: '10-20', pageReviews: [{ reviewId: 'thought-1', review: { content: '这句话很有力量', author: { name: '读者乙' } } }] }] },
    review_detail: { reviewId: 'thought-1', review: { content: '这句话很有力量', author: { name: '读者乙' } } },
    public_reviews: { reviews: [{ review: { reviewId: 'pr1', review: { content: '很有力量的一本书', author: { name: '读者甲' } } } }] },
    recommendations: { books: [{ bookId: 'book-2', title: '许三观卖血记', author: '余华', reason: '相似主题' }] },
    similar: { booksimilar: { books: [{ book: { bookInfo: { bookId: 'book-3', title: '兄弟', author: '余华' } } }] } },
    friends_reading: { items: [{ book: { bookId: 'book-4', title: '三体', author: '刘慈欣' } }] },
  }[action];
  if (!data) return { err: 'feature.not_found', msg: 'feature not found' };
  return {
    err: 'ok',
    connection: wereadConnection(),
    data,
  };
}

router.post('/api/plugins/connections/:id/:action', eventHandler(async (event) => {
  const body = await readBody(event);
  const action = getRouterParam(event, 'action');
  wereadRunId += 1;
  let run = { id: wereadRunId, connection_id: 88, action, status: 'succeeded', counts: { fetched: 0 } };
  let items = [];
  if (action === 'preview') {
    run = { ...run, status: 'failed', counts: { fetched: 2, conflicts: 2 } };
    items = [{
        external_id: 'weread:3300045871:bookmark:b1',
        entity_type: 'annotation',
        status: 'conflict',
        data: {
          source_book_id: '3300045871',
          book: { provider_id: '3300045871', title: '活着', author: '余华' },
          match_status: 'confirmation_required',
          candidates: [{ book_id: 1, title: '活着', author: '余华', confidence: 0.94 }],
        },
      }];
  } else if (action === 'run') {
    const imported = {
      id: 102,
      book_id: 1,
      annotation_type: 'highlight',
      is_private: true,
      can_edit: true,
      cfi: null,
      chapter: '第一章',
      quote_text: '人是为活着本身而活着的',
      content: '',
      created_at: '2026-08-17T12:00:00',
      updated_at: '2026-08-17T12:00:00',
      sources: [{ source_name: 'weread', source_connection_id: '88', source_run_id: String(wereadRunId) }],
    };
    annotationsByBookId.set(1, [...(annotationsByBookId.get(1) || []).filter(item => item.id !== 102), imported]);
    run = { ...run, counts: { fetched: 2, written: 2, updated: 0, skipped: 0, failed: 0, conflicts: 0 } };
  }
  wereadRuns.set(run.id, { run, items, inputData: body?.input_data || {} });
  return { err: 'ok', run };
}));

router.get('/api/plugins/runs/:id', eventHandler((event) => {
  const value = wereadRuns.get(Number(getRouterParam(event, 'id')));
  return value ? { err: 'ok', run: value.run, items: value.items } : { err: 'plugin.run_missing', msg: 'Run not found' };
}));

// Book Detail
router.post('/api/book/:id/media_type', eventHandler(async (event) => {
  const id = Number(getRouterParam(event, 'id'));
  const body = await readBody(event);
  if (id !== 14 || !['comic', 'ebook'].includes(body?.media_type)) {
    return { err: 'media_type.not_mixed', msg: '只有混合格式书籍可以手动设置类型' };
  }
  mediaTypeOverrides.set(id, body.media_type);
  return {
    err: 'ok',
    msg: body.media_type === 'comic' ? '已将书籍设置为漫画' : '已将书籍设置为电子书',
    media_type: body.media_type,
    media_type_locked: true,
  };
}));

router.get('/api/book/:id/versions', eventHandler(() => ({
  err: 'ok', can_edit: false, version_type: null, versions: [],
})));

router.get('/api/book/:id', eventHandler((event) => {
  const id = getRouterParam(event, 'id');
  console.log(`[Mock] Book request id: ${id}`);
    
  // Check if it is a detail request (number)
  if (/^\d+$/.test(id)) {
    const data = readJson(`api_book_${id}.json`);
    if (data) {
      const override = mediaTypeOverrides.get(Number(id));
      if (override) {
        data.book.media_type = override;
        data.book.media_type_locked = true;
      }
      return data;
    }
    return { err: 'not_found', msg: 'Book not found' };
  }
    
  return { err: 'ok', msg: 'mock action' };
}));

const pluginDefinitions = [
  {
    id: 2,
    plugin_key: 'talebook.source.opds',
    name: 'Generic OPDS',
    description: '管理已保存的 OPDS 目录，并浏览、搜索与批量导入。',
    version: '1.0.0',
    runtime_kind: 'builtin',
    categories: ['sources'],
    capabilities: ['sources.browse', 'sources.search', 'sources.acquire'],
    actions: ['test'],
    permissions: ['books.read', 'books.write', 'network.read'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-rss-box', manage_dialog: 'opds', configuration_mode: 'manager', primary_action: 'browse', service_toggle: 'opds' },
  },
  {
    id: 3,
    plugin_key: 'talebook.source.legado',
    name: 'Legado 在线书源',
    description: '管理、导入、搜索、阅读并使用兼容 Legado 的在线书源补全书籍信息。',
    version: '1.0.0',
    runtime_kind: 'builtin',
    categories: ['sources', 'metadata'],
    capabilities: ['sources.browse', 'sources.search', 'sources.acquire', 'metadata.lookup'],
    actions: ['test'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: {
      type: 'object',
      properties: {
        search_result_limit: { type: 'integer', minimum: 1, maximum: 100, default: 5 },
        search_concurrency: { type: 'integer', minimum: 1, maximum: 100, default: 20 },
        save_concurrency: { type: 'integer', minimum: 1, maximum: 100, default: 10 },
        private_network_protection: { type: 'boolean', default: true },
      },
    },
    permissions: ['books.read', 'books.write', 'network.read'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-book-cog-outline', manage_route: '/plugins/legado', configuration_mode: 'manager', primary_action: 'open' },
  },
  {
    id: 4,
    plugin_key: 'talebook.source.watch-folder',
    name: 'Watch Folder',
    description: '扫描白名单内的本地目录，以内容 hash 增量发现待审电子书。',
    version: '1.0.0',
    runtime_kind: 'file',
    categories: ['sources'],
    capabilities: ['sources.browse', 'sources.acquire'],
    actions: ['test', 'preview', 'run', 'retry', 'rollback'],
    permissions: ['books.read', 'books.write'],
    connection_owners: ['instance'],
    config_schema: {
      type: 'object',
      required: ['path'],
      properties: {
        target_library: { type: 'string', default: 'main' },
        formats: { type: 'array', default: ['epub', 'pdf'] },
        path: { type: 'string' },
        recursive: { type: 'boolean', default: true },
      },
    },
    auth_schema: { type: 'object', properties: {} },
    ui: { icon: 'mdi-folder-eye-outline', manage_kind: 'book_source', configuration_mode: 'form', primary_action: 'configure' },
  },
  {
    id: 11,
    plugin_key: 'talebook.source.standard-ebooks',
    name: 'Standard Ebooks · 最新上架',
    description: '浏览 Standard Ebooks 官方开放的最新公共版权电子书。',
    version: '1.0.0',
    runtime_kind: 'http',
    categories: ['sources'],
    capabilities: ['sources.browse', 'sources.search', 'sources.acquire'],
    actions: ['test', 'preview', 'run', 'retry', 'rollback'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: {} },
    permissions: ['books.read', 'books.write', 'network.read'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-bookshelf', manage_kind: 'book_source', configuration_mode: 'none', primary_action: 'preview', catalog_access: 'public_free' },
  },
  {
    id: 12,
    plugin_key: 'talebook.source.gutenberg',
    name: 'Project Gutenberg',
    description: '检索 Project Gutenberg 的合法开放电子书。',
    version: '1.0.0',
    runtime_kind: 'http',
    categories: ['sources'],
    capabilities: ['sources.browse', 'sources.search', 'sources.acquire'],
    actions: ['test', 'preview', 'run', 'retry', 'rollback'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: {} },
    permissions: ['books.read', 'books.write', 'network.read'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-bookshelf', manage_kind: 'book_source', configuration_mode: 'none', primary_action: 'preview', catalog_access: 'public_free' },
  },
  {
    id: 13,
    plugin_key: 'talebook.source.internet-archive',
    name: 'Internet Archive',
    description: '检索 Internet Archive；仅明确开放文件可进入待审取得。',
    version: '1.0.0',
    runtime_kind: 'http',
    categories: ['sources'],
    capabilities: ['sources.browse', 'sources.search', 'sources.acquire'],
    actions: ['test', 'preview', 'run', 'retry', 'rollback'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: {} },
    permissions: ['books.read', 'books.write', 'network.read'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-archive-outline', manage_kind: 'book_source', configuration_mode: 'none', primary_action: 'details', catalog_access: 'rights_vary' },
  },
  {
    id: 5,
    plugin_key: 'talebook.combo.open-library',
    name: 'Open Library',
    description: '按 ISBN 获取元数据与可用评分，并生成逐字段安全候选。',
    version: '1.0.0',
    runtime_kind: 'builtin',
    categories: ['metadata', 'reviews'],
    capabilities: ['metadata.lookup', 'reviews.lookup'],
    actions: ['test', 'preview', 'run', 'retry', 'rollback'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: { queries: { type: 'array' } } },
    permissions: ['books.read', 'plugin_records.write', 'network.read'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-library-outline', brand_icon: '/images/plugin-icons/open-library.png', configuration_mode: 'none', primary_action: 'details' },
  },
  {
    id: 6,
    plugin_key: 'talebook.combo.weread',
    name: '微信读书',
    description: '搜索、书架、统计、笔记、社区与推荐，并可将个人笔记导入 Talebook。',
    version: '1.2.0',
    runtime_kind: 'builtin',
    categories: ['integrations', 'metadata', 'annotations'],
    capabilities: ['integrations.search', 'integrations.books', 'integrations.shelf', 'integrations.statistics', 'integrations.community', 'integrations.recommendations', 'metadata.lookup', 'annotations.import'],
    actions: ['test', 'preview', 'run', 'retry', 'rollback'],
    permissions: ['books.read', 'books.write', 'profile.read', 'annotations.write'],
    connection_owners: ['user'],
    ui: { icon: 'mdi-book-open-page-variant', brand_icon: '/images/plugin-icons/weread.png', manage_route: '/plugins/weread' },
  },
  {
    id: 7,
    plugin_key: 'talebook.meta.calibre',
    name: 'Calibre 元数据',
    description: '书籍信息检索默认启用 Google Books（Google）、Amazon.com 与 Edelweiss；Calibre 运行时同时启用 Big Book Search、Google Images 与 Open Library 封面来源。',
    version: '1.0.0',
    runtime_kind: 'builtin',
    categories: ['metadata'],
    capabilities: ['metadata.lookup'],
    actions: ['test'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: {} },
    permissions: ['books.read', 'network.read'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-google', brand_icon: '/images/plugin-icons/calibre.svg', configuration_mode: 'none', primary_action: 'details' },
  },
  {
    id: 8,
    plugin_key: 'talebook.tool.txt-fixer',
    name: 'TXT 编码修复',
    description: '检测并修复 TXT 编码问题。',
    version: '1.0.0',
    runtime_kind: 'builtin',
    categories: ['integrations'],
    capabilities: ['integrations.tool'],
    actions: ['test'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: { trigger: { type: 'string', enum: ['manual', 'auto'] } } },
    permissions: ['books.read', 'books.write'],
    connection_owners: ['instance'],
    ui: { icon: 'mdi-file-restore-outline', manage_route: '/plugins/txt-fixer' },
  },
  {
    id: 9,
    plugin_key: 'talebook.push.boox',
    name: 'BOOX',
    description: '通过局域网把书籍推送到 BOOX 设备。',
    version: '1.0.0',
    runtime_kind: 'builtin',
    categories: ['integrations'],
    capabilities: ['integrations.push'],
    actions: ['test'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: { device_url: { type: 'string' } } },
    permissions: ['books.read', 'network.write'],
    connection_owners: ['user'],
    ui: { icon: 'mdi-tablet-android', manage_route: '/me/devices', primary_action: 'configure', device_type: 'boox', default_port: 8085 },
  },
  {
    id: 16,
    plugin_key: 'talebook.push.kindle',
    name: 'Kindle 邮箱推送',
    description: '通过 Talebook 配置的 SMTP 服务把书籍发送到 Kindle 邮箱。',
    version: '1.0.0',
    runtime_kind: 'builtin',
    categories: ['integrations'],
    capabilities: ['integrations.push'],
    actions: ['test'],
    auth_schema: { type: 'object', properties: {} },
    config_schema: { type: 'object', properties: {} },
    permissions: ['books.read', 'network.write'],
    connection_owners: ['user'],
    ui: { icon: 'mdi-email-fast-outline', brand_icon: '/images/plugin-icons/kindle.png', manage_route: '/me/devices', primary_action: 'configure', device_type: 'kindle', default_port: 0 },
  },
  {
    id: 10,
    plugin_key: 'talebook.annotation.brs',
    name: 'talebook-brs 章评服务器',
    description: '连接一个 talebook-brs 实例，导入公开章评，并同步 Talebook 中的公开笔记。',
    version: '1.1.0',
    runtime_kind: 'builtin',
    categories: ['annotations'],
    capabilities: ['annotations.chapter_reviews', 'annotations.push'],
    actions: ['test', 'preview', 'run', 'retry', 'rollback'],
    auth_schema: {
      type: 'object',
      required: ['email', 'password'],
      properties: { email: { type: 'string', writeOnly: true }, password: { type: 'string', writeOnly: true } },
    },
    config_schema: {
      type: 'object',
      properties: { endpoint: { type: 'string', default: 'https://brs.talebook.org' }, book_map: { type: 'object' }, chapter_map: { type: 'object' }, segment_map: { type: 'object' } },
    },
    permissions: ['books.read', 'plugin_records.write', 'network.read', 'network.write', 'annotations.write'],
    connection_owners: ['user'],
    ui: { icon: 'mdi-comment-text-multiple-outline', manage_route: '/plugins/brs' },
  },
];
let pluginInstallations = pluginDefinitions.map((definition, index) => ({
  id: index + 1,
  plugin_key: definition.plugin_key,
  version: definition.version,
  enabled: true,
  status: 'active',
  definition,
}));
const mockPluginConnection = installation => ({
  id: installation.id,
  installation_id: installation.id,
  owner_type: 'instance',
  owner_id: 0,
  role: '__builtin__',
  name: '内置连接',
  enabled: true,
  health: 'unknown',
  health_message: '',
  secret: { configured: false, mask: '' },
  config: {},
});
let pluginConnections = pluginInstallations
  .filter(installation => installation.definition.connection_owners.includes('instance'))
  .map(installation => mockPluginConnection(installation));
let opdsServiceEnabled = true;
let pluginMetadataPreferences = { auto_fill_meta: false, auto_fill_keep_cover: false };
let globalPluginDevices = [];

const toolInputFormats = { 'talebook.tool.txt-fixer': ['TXT'] };

function findCatalogPlugins({ capability, book_id: bookId }, requiresBook = false) {
  if (!isLoggedIn) return { err: 'user.need_login' };
  if (!isAdmin) return { err: 'permission.not_admin' };

  let bookFormats;
  if (bookId !== undefined || requiresBook) {
    if (!/^\d+$/.test(bookId) || Number(bookId) <= 0) return { err: 'params.invalid' };
    const data = readJson(`api_book_${Number(bookId)}.json`);
    if (!data?.book) return { err: 'book.not_found' };
    bookFormats = new Set((data.book.files || []).map(file => file.format.toUpperCase()));
  }

  const plugins = pluginInstallations
    .filter(installation => installation.enabled && installation.status === 'active')
    .map(installation => installation.definition)
    .filter(definition => !capability || definition.capabilities.includes(capability))
    .filter(definition => !bookFormats || toolInputFormats[definition.plugin_key]?.some(format => bookFormats.has(format)))
    .map(definition => ({
      plugin_key: definition.plugin_key,
      name: definition.name,
      capabilities: definition.capabilities,
      icon: definition.ui?.icon || 'mdi-puzzle-outline',
      route: definition.ui?.manage_route || null,
    }));
  return { err: 'ok', plugins };
}

router.get('/api/plugins/list', eventHandler(event => findCatalogPlugins(getQuery(event))));

router.get('/api/plugins/tools/book-actions', eventHandler((event) => {
  const result = findCatalogPlugins({ capability: 'integrations.tool', book_id: getQuery(event).book_id }, true);
  if (['params.invalid', 'book.not_found'].includes(result.err)) return { err: 'booktools.failed' };
  if (result.err !== 'ok') return result;
  const actions = result.plugins.filter(plugin => plugin.route).map(({ plugin_key, name, icon, route }) => ({ plugin_key, name, icon, route }));
  return { err: 'ok', actions };
}));

router.get('/api/admin/plugins', eventHandler(() => ({
  err: 'ok',
  definitions: pluginDefinitions,
  installations: pluginInstallations,
  builtin_state: {
    'talebook.source.opds': { configured: 1, enabled: 1, service_enabled: opdsServiceEnabled },
    'talebook.source.legado': { configured: 1, enabled: 1 },
  },
})));

router.get('/api/admin/plugins/connections', eventHandler(() => ({
  err: 'ok', connections: pluginConnections, user_connection_health: [],
})));

router.get('/api/plugins', eventHandler(() => ({
  err: 'ok',
  plugins: pluginDefinitions
    .filter(definition => definition.connection_owners.includes('user'))
    .map((definition) => {
      const installation = pluginInstallations.find(item => item.plugin_key === definition.plugin_key);
      const connections = definition.plugin_key === 'talebook.combo.weread'
        ? (wereadConfigured ? [wereadConnection()] : [])
        : definition.plugin_key === 'talebook.annotation.brs' && brsConfigured
          ? [brsConnection()]
          : [];
      return { ...definition, installation, connections, latest_run: null };
    }),
})));

router.post('/api/admin/plugins/connections', eventHandler(async (event) => {
  const body = await readBody(event);
  const installation = pluginInstallations.find(item => item.id === Number(body.installation_id));
  const existing = pluginConnections.find(item => item.installation_id === installation.id && item.role === (body.role || 'default'));
  const connection = {
    ...(existing || mockPluginConnection(installation)),
    id: existing?.id || Math.max(0, ...pluginConnections.map(item => item.id)) + 1,
    name: body.name || 'default',
    role: body.role || 'default',
    config: body.config || {},
    scopes: body.scopes || [],
    secret: { configured: Object.keys(body.credentials || {}).length > 0, mask: '' },
  };
  pluginConnections = [...pluginConnections.filter(item => item.id !== connection.id), connection];
  return { err: 'ok', connection };
}));

router.post('/api/admin/plugins/installations/:id/state', eventHandler(async (event) => {
  const id = Number(getRouterParam(event, 'id'));
  const body = await readBody(event);
  pluginInstallations = pluginInstallations.map(item => item.id === id ? { ...item, enabled: Boolean(body.enabled) } : item);
  return { err: 'ok', installation: pluginInstallations.find(item => item.id === id) };
}));

router.post('/api/admin/plugins/opds-service', eventHandler(async (event) => {
  const body = await readBody(event);
  opdsServiceEnabled = Boolean(body.enabled);
  return { err: 'ok', enabled: opdsServiceEnabled };
}));

router.get('/api/admin/plugins/preferences', eventHandler(() => ({
  err: 'ok', metadata: pluginMetadataPreferences, devices: globalPluginDevices,
})));

router.post('/api/admin/plugins/preferences', eventHandler(async (event) => {
  const body = await readBody(event);
  if (body.metadata) pluginMetadataPreferences = { ...pluginMetadataPreferences, ...body.metadata };
  if (body.devices) globalPluginDevices = body.devices;
  return { err: 'ok', metadata: pluginMetadataPreferences, DEVICES: globalPluginDevices };
}));

function mockMetadataSearch(body) {
  const query = body?.params || {};
  return {
    err: 'ok',
    capability: 'metadata.lookup',
    items: [{
      title: query.title || '活着',
      authors: query.authors?.length ? query.authors : ['余华'],
      publisher: query.publisher || '作家出版社',
      isbn: query.isbn || '9787506365437',
      rating: 8.8,
      provider_value: 'mock-metadata-result',
    }],
  };
}

function mockSourceSearch(body) {
  return {
    err: 'ok',
    capability: 'sources.search',
    items: [{
      external_id: 'standard-ebooks:pride-and-prejudice',
      title: `${body?.params?.query || 'Pride'} and Prejudice`,
      authors: ['Jane Austen'],
      format: 'epub',
      access: 'download',
    }],
    failures: [],
    has_more: false,
  };
}

function mockReviewLookup(body) {
  return {
    err: 'ok',
    capability: 'reviews.lookup',
    items: [{
      source: 'Google Books',
      external_id: `google-books:${body?.params?.isbn || 'unknown'}`,
      rating: { value: 4.5, scale: 5, sample_count: 120 },
    }],
    failures: [],
    has_more: false,
  };
}

const bookToolFixtures = {
  'talebook.tool.text-replace': {
    formats: ['TXT', 'EPUB'],
    preview: params => ({ matches: 1, truncated: false, samples: [{ pre: '开始', match: params.pattern, post: '结束' }] }),
    result: () => ({ matches: 1 }),
  },
  'talebook.tool.txt-fixer': {
    formats: ['TXT'],
    preview: () => ({ encoding: 'UTF-8', confidence: 1, preview: '测试书正文' }),
    result: () => ({ encoding: 'UTF-8' }),
  },
  'talebook.tool.zh-converter': {
    formats: ['EPUB', 'TXT'],
    options: { directions: [{ value: 't2s', label: '繁体 → 简体' }] },
    preview: params => ({ direction: params.direction, direction_label: '繁体 → 简体' }),
    result: params => ({ direction: params.direction, direction_label: '繁体 → 简体' }),
  },
  'talebook.tool.epub-beautify': {
    formats: ['EPUB'],
    outputModes: ['new'],
    options: {
      presets: [{ id: 'classic', name: '经典排版', description: '经典 EPUB 排版' }],
      toc_styles: [{ id: 'elegant', name: '雅致目录' }],
      textures: [],
    },
    preview: () => ({ analysis: { title: '测试书', text_entries: 1, ncx_entries: 0, nav_entries: 0 } }),
    result: params => ({ preset: params.preset, stats: {} }),
  },
};

function mockBookTool(pluginKey, action, body) {
  const tool = bookToolFixtures[pluginKey];
  if (!tool) return { err: 'booktools.failed', msg: '书籍工具不可用' };
  const outputModes = tool.outputModes || ['new', 'overwrite'];
  if (action === 'tool.describe') {
    return { err: 'ok', plugin_key: pluginKey, formats: tool.formats, output_modes: outputModes, options: tool.options || {} };
  }
  const params = body?.params || {};
  if (body?.book_id !== 1) return { err: 'booktools.failed', msg: '书籍不存在' };
  if (action === 'tool.preview') return { err: 'ok', book_id: body.book_id, ...tool.preview(params) };
  const outputMode = body.output_mode || 'new';
  if (!outputModes.includes(outputMode)) return { err: 'plugin.request_invalid', msg: '写回方式无效' };
  return {
    err: 'ok',
    book_id: outputMode === 'new' ? 2 : body.book_id,
    format: tool.formats[0],
    output_mode: outputMode,
    ...tool.result(params),
  };
}

// 插件能力统一调用：POST /api/plugins/<key>/exec/<action>。
router.post('/api/plugins/:pluginKey/exec/:action', eventHandler(async (event) => {
  const pluginKey = getRouterParam(event, 'pluginKey');
  const action = getRouterParam(event, 'action');
  if (!isLoggedIn) return { err: 'user.need_login', msg: '请先登录' };
  if (['metadata.search', 'source.search', 'review.lookup', 'tool.run'].includes(action) && !isAdmin) {
    return { err: 'permission.not_admin', msg: '当前用户非管理员' };
  }
  const body = await readBody(event);
  if (action === 'metadata.search') return mockMetadataSearch(body);
  if (action === 'source.search') return mockSourceSearch(body);
  if (action === 'review.lookup') return mockReviewLookup(body);
  if (['tool.describe', 'tool.preview', 'tool.run'].includes(action)) return mockBookTool(pluginKey, action, body);
  if (action.includes('.')) return { err: 'plugin.action_not_supported', msg: `Plugin action is not supported: ${action}` };
  return mockWereadFeature(pluginKey, action, body);
}));

router.get('/api/admin/plugins/runs', eventHandler(() => ({ err: 'ok', runs: pluginRuns })));

router.get('/api/admin/plugins/runs/:id', eventHandler((event) => {
  const id = Number(getRouterParam(event, 'id'));
  const previewFixture = id === 99 ? {
    id,
    connection_id: 1,
    action: 'preview',
    status: 'succeeded',
    counts: { written: 0, updated: 0, skipped: 0, failed: 0, conflicts: 0 },
    duration_ms: 12,
    created_at: '2026-08-30T12:00:00Z',
  } : null;
  const run = pluginRuns.find(item => item.id === id) || previewFixture;
  const items = run?.action === 'preview'
    ? [{
        id: 1,
        run_id: run.id,
        external_id: 'watch-folder-book',
        entity_type: 'book_source',
        status: 'previewed',
        operation: 'preview',
        error_code: '',
        data: {
          format: 'epub',
          source: 'Watch Folder',
          access: 'download',
          license: '本地文件；许可由管理员确认',
          target_library: 'main',
          fields: id === 99 ? [
            { field: 'title', current: '现有标题', candidate: '候选标题', decision: 'locked' },
            { field: 'publisher', current: '', candidate: '候选出版社', decision: 'fill_empty' },
            { field: 'authors', current: '旧作者', candidate: '新作者', decision: 'replace' },
          ] : undefined,
        },
      }]
    : [];
  return run ? { err: 'ok', run, items } : { err: 'plugin.run_missing', msg: 'Run not found' };
}));

router.post('/api/admin/plugins/connections/:id/:action', eventHandler((event) => {
  const id = Number(getRouterParam(event, 'id'));
  const action = getRouterParam(event, 'action');
  const run = {
    id: pluginRuns.length + 1,
    connection_id: id,
    action,
    status: 'succeeded',
    counts: { written: 0, updated: 0, skipped: 0, failed: 0, conflicts: 0 },
    duration_ms: 12,
    created_at: new Date().toISOString(),
  };
  pluginRuns = [run, ...pluginRuns];
  return { err: 'ok', run };
}));

router.get('/api/admin/opds/sources', eventHandler(() => ({
  err: 'ok',
  count: 1,
  items: [{ id: 1, name: '测试 OPDS', url: 'https://example.com/opds', description: '', active: true }],
})));

// Admin book sources
router.get('/api/admin/booksource/export', eventHandler(() => ({
  err: 'ok',
  sources: [{
    bookSourceName: '测试书源',
    bookSourceUrl: 'http://x.com',
    bookSourceGroup: '测试',
    bookSourceType: 0,
    enabled: true,
    weight: 0,
    searchUrl: '/search?key={{key}}',
  }],
})));

router.post('/api/admin/booksource/import', eventHandler(async (event) => {
  const body = await readBody(event);
  return {
    err: 'ok',
    added: body?.url ? 1 : 0,
    updated: 0,
    skipped: 0,
    disabled: 0,
    failed: [],
    checking: body?.url ? 1 : 0,
  };
}));

router.get('/api/admin/booksource/list', eventHandler(() => ({
  err: 'ok',
  count: 1,
  items: [
    {
      id: 1,
      name: '测试书源',
      url: 'http://x.com',
      group: '测试',
      enabled: true,
      check_status: 'error',
      check_message: '连接失败：远端书源返回了无法识别的响应，请检查地址和访问权限后重试。',
      check_tags: [],
    },
  ],
  check_task: { running: booksourceCheckRunning },
})));

router.post('/api/admin/booksource/check', eventHandler(() => {
  booksourceCheckRunning = true;
  booksourceCheckPolls = 0;
  return { err: 'ok', running: true, checking: 1 };
}));

router.get('/api/admin/booksource/check/status', eventHandler(() => {
  // 首次轮询后结束检测，便于用例观察"检测中→完成"的状态切换
  if (booksourceCheckRunning) {
    booksourceCheckPolls += 1;
    if (booksourceCheckPolls >= 1) booksourceCheckRunning = false;
  }
  return { err: 'ok', running: booksourceCheckRunning };
}));

// Network library (book sources)
router.get('/api/book-sources', eventHandler(() => {
  const items = networkSourceState === 'ready'
    ? [{ id: 1, source_key: 'legado:1', name: '测试书源', group: '测试' }]
    : [];
  return {
    err: 'ok',
    items,
    availability: {
      state: networkSourceState,
      enabled_plugins: networkSourceState === 'no_enabled_plugins' ? 0 : 1,
      configured_sources: items.length,
    },
  };
}));

router.get('/api/book-sources/categories', eventHandler(() => {
  return {
    err: 'ok',
    items: [
      { name: '玄幻', url: 'http://x.com/category/xuanhuan?page={{page}}' },
      { name: '都市', url: 'http://x.com/category/dushi?page={{page}}' },
    ],
  };
}));

// 网络书库搜索改为任务化：创建任务返回 task_id，前端轮询 status 拿结果
let lastSearchKey = '';
router.get('/api/book-sources/search', eventHandler((event) => {
  const query = getQuery(event);
  lastSearchKey = query.key || '';
  return { err: 'ok', task_id: 'mock-task', total: 1 };
}));

router.get('/api/book-sources/search/status', eventHandler(() => {
  return {
    err: 'ok',
    task_id: 'mock-task',
    total: 1,
    done: 1,
    finished: true,
    pending: [],
    partial: [],
    results: [
      {
        source_id: 'legado:1',
        source_name: '测试书源',
        books: [
          {
            name: `${lastSearchKey}的故事`,
            author: '测试作者',
            intro: '一段网络小说简介',
            cover_url: '',
            book_url: 'http://x.com/book/1',
          },
        ],
      },
    ],
  };
}));

router.get('/api/book-sources/book', eventHandler(() => {
  return {
    err: 'ok',
    book: {
      name: '测试网络小说',
      author: '测试作者',
      kind: '玄幻',
      last_chapter: '第3章 大结局',
      intro: '这是一本用于测试的网络小说。',
      cover_url: '',
      book_url: 'http://x.com/book/1',
      downloadable: true,
    },
    toc_url: 'http://x.com/book/1/toc',
    download_mode: 'by_chapters',
  };
}));

router.get('/api/book-sources/toc', eventHandler(() => {
  return {
    err: 'ok',
    serialize_status: 'finished',
    chapters: [
      { name: '第1章 惊蛰', url: 'http://x.com/c/1', is_vip: false, update_time: '' },
      { name: '第2章 小镇', url: 'http://x.com/c/2', is_vip: false, update_time: '' },
      { name: '第3章 大结局', url: 'http://x.com/c/3', is_vip: false, update_time: '' },
    ],
  };
}));

router.get('/api/book-sources/content', eventHandler(() => {
  return { err: 'ok', title: '第1章 惊蛰', content: '这是正文第一段。\n这是正文第二段。' };
}));

// 保存到本地：返回 tag，前端按 tag 轮询；状态先 running（含 done/total）后 completed
router.post('/api/book-sources/save', eventHandler(() => {
  saveStarted = true;
  saveStatusPolls = 0;
  return { err: 'ok', tag: 'online_save:1:http://x.com/book/1', msg: '已开始后台保存，完成后将通知您' };
}));

router.get('/api/book-sources/save/status', eventHandler(() => {
  if (!saveStarted) {
    return { err: 'ok', found: false };
  }
  saveStatusPolls += 1;
  if (saveStatusPolls < 2) {
    return { err: 'ok', found: true, status: 'running', progress: 40, done: 40, total: 100, book_id: 0, error: '' };
  }
  return { err: 'ok', found: true, status: 'completed', progress: 100, done: 100, total: 100, book_id: 1, error: '' };
}));

// Theme API — return empty state so layout doesn't open an error dialog
router.get('/api/themes/active', eventHandler(() => accessControlEnvelope() || ({
  err: 'ok',
  theme: listThemes().find(theme => theme.active) || null,
})));

router.get('/api/themes', eventHandler(() => ({
  err: 'ok',
  themes: listThemes(),
})));

router.post('/api/themes/activate', eventHandler(async (event) => {
  const body = await readBody(event);
  const name = (body?.name || '').trim();
  if (!name) {
    activeThemeName = '';
    return { err: 'ok', msg: '已恢复默认主题' };
  }
  const theme = listThemes().find(item => item.name === name);
  if (!theme) {
    return { err: 'not_found', msg: '主题不存在' };
  }
  activeThemeName = name;
  return { err: 'ok', msg: `已激活主题：${name}`, theme: { ...theme, active: true } };
}));

app.use(router.handler);

listen(toNodeListener(app), { hostname: '0.0.0.0', port: Number(process.env.PORT) || 8000 });
