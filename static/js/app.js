// Readout - Running Optimized Audio PWA Client
(() => {
  'use strict';

  // -------------------------------------------------------------
  // State
  // -------------------------------------------------------------
  let queue = [];
  let queueFilter = 'unread'; // 'unread' | 'listened'
  let currentIndex = -1;
  let currentTrackId = null;
  let currentTrackItem = null;
  let isPlaying = false;
  let userPaused = false;
  let lastPositionStateSyncAt = 0;
  let playAttemptSeq = 0;
  let stallRecoveryTimer = null;
  let stallRecoveryCount = 0;
  let pendingStallMetadataHandler = null;
  let pendingStallMetadataTarget = null;
  let isTransitioningTrack = false;
  let trackTransitionTimer = null;
  let lastTrackWasBgAutoTransition = false;
  let lastAutoTransitionPlayingAt = 0;
  let postTransitionPauseRetries = 0;
  let postTransitionPauseTimer = null;
  let standbyTrackId = null;
  let standbyUrl = null;
  let dualSwitchInProgress = false;
  let dualSwitchedFromTrackId = null;
  let mediaSessionHandlersBound = false;
  const APP_VERSION = 'v21';
  const CACHE_NAME = 'readout-v23';
  const MEDIA_SESSION_POS_THROTTLE_MS = 2000;
  const STALL_RECOVERY_DELAY_MS = 6000;
  const MAX_STALL_RECOVERIES_PER_TRACK = 3;
  const TRACK_TRANSITION_GRACE_MS = 15000;
  const TRACK_TRANSITION_CLEAR_TIME_SEC = 10;
  const DUAL_OVERLAP_LEAD_SEC = 0.8;
  const POST_TRANSITION_PAUSE_WINDOW_MS = 12000;
  const MAX_POST_TRANSITION_PAUSE_RETRIES = 1;
  const PLAYBACK_DEBUG_LOG_KEY = 'readout_playback_debug_log';
  const MAX_PLAYBACK_DEBUG_LOGS = 80;
  const autoMarkingListenedIds = new Set();
  const PENDING_LISTENED_STORAGE_KEY = 'readout_pending_listened_ids';
  const pendingListenedIds = loadPendingListenedIds();
  let flushPendingListenedPromise = null;
  let lastFlushTriggerAt = 0;
  let fetchQueueSeq = 0;
  let cachedAudioUrls = new Set();
  const speeds = [1.0, 1.25, 1.5, 2.0];
  let currentSpeedIdx = 0;

  // Tab State
  let activeTab = 'queue';

  // Curator State
  let curatorDates = [];
  let curatorSelectedDate = '';
  let curatorPendingRunDate = '';
  let curatorDaily = null;
  let curatorResearchLog = null;
  let curatorStatus = null;
  let curatorSubTab = 'daily';
  let curatorLoadedOnce = false;

  // Radar State
  let radarDates = [];
  let radarSelectedDate = '';
  let radarData = null;
  let radarStatus = null;
  let radarFilter = 'all'; // 'all' | 'discovery' | 'consumer_client'
  let radarLoadedOnce = false;

  // -------------------------------------------------------------
  // DOM Elements
  // -------------------------------------------------------------
  let audio = document.getElementById('audio-player');
  let standbyAudio = document.getElementById('audio-player-standby');
  const networkBadge = document.getElementById('network-badge');
  const toast = document.getElementById('toast');
  const btnRss = document.getElementById('btn-rss');
  const btnBookmarklet = document.getElementById('btn-bookmarklet');
  const btnBookmarkletTip = document.getElementById('btn-bookmarklet-tip');
  const modalBookmarklet = document.getElementById('modal-bookmarklet');
  const modalClose = document.getElementById('modal-close');
  const bookmarkletLink = document.getElementById('bookmarklet-link');
  const bookmarkletCodeInput = document.getElementById('bookmarklet-code-input');
  const btnCopyBookmarklet = document.getElementById('btn-copy-bookmarklet');

  // Tabs DOM
  const tabBtnQueue = document.getElementById('tab-btn-queue');
  const tabBtnCurator = document.getElementById('tab-btn-curator');
  const tabBtnRadar = document.getElementById('tab-btn-radar');
  const tabBtnAdd = document.getElementById('tab-btn-add');
  const paneQueue = document.getElementById('pane-queue');
  const paneCurator = document.getElementById('pane-curator');
  const paneRadar = document.getElementById('pane-radar');
  const paneAdd = document.getElementById('pane-add');

  // Radar DOM
  const radarDateSelect = document.getElementById('radar-date-select');
  const btnRadarRun = document.getElementById('btn-radar-run');
  const radarStatusBanner = document.getElementById('radar-status-banner');
  const radarStatusMsg = document.getElementById('radar-status-msg');
  const radarStatusPct = document.getElementById('radar-status-pct');
  const radarProgressBar = document.getElementById('radar-progress-bar');
  const radarDigestStats = document.getElementById('radar-digest-stats');
  const radarCuratorNote = document.getElementById('radar-curator-note');
  const btnRadarEnqueue = document.getElementById('btn-radar-enqueue');
  const btnRadarEnqueueLabel = document.getElementById('btn-radar-enqueue-label');
  const radarFilterRow = document.getElementById('radar-filter-row');
  const radarCountAll = document.getElementById('radar-count-all');
  const radarCountDiscovery = document.getElementById('radar-count-discovery');
  const radarCountConsumer = document.getElementById('radar-count-consumer');
  const radarItemsList = document.getElementById('radar-items-list');

  // Curator DOM
  const curatorDateSelect = document.getElementById('curator-date-select');
  const btnCuratorRun = document.getElementById('btn-curator-run');
  const curatorStatusBanner = document.getElementById('curator-status-banner');
  const curatorStatusMsg = document.getElementById('curator-status-msg');
  const curatorStatusPct = document.getElementById('curator-status-pct');
  const curatorProgressBar = document.getElementById('curator-progress-bar');
  const subtabDaily = document.getElementById('subtab-daily');
  const subtabLog = document.getElementById('subtab-log');
  const curatorDailyView = document.getElementById('curator-daily-view');
  const curatorLogView = document.getElementById('curator-log-view');
  const curatorDailyList = document.getElementById('curator-daily-list');
  const curatorLogSummary = document.getElementById('curator-log-summary');
  const curatorLogList = document.getElementById('curator-log-list');

  // Queue View DOM
  const urlInput = document.getElementById('url-input');
  const btnAddUrl = document.getElementById('btn-add-url');
  const queueList = document.getElementById('queue-list');
  const queueCounter = document.getElementById('queue-counter');
  const queueFilterUnread = document.getElementById('queue-filter-unread');
  const queueFilterListened = document.getElementById('queue-filter-listened');
  const pdfDropzone = document.getElementById('pdf-dropzone');
  const pdfFileInput = document.getElementById('pdf-file-input');
  const btnPdfBrowse = document.getElementById('btn-pdf-browse');
  const pdfUploadTrigger = document.getElementById('pdf-upload-trigger');

  // Player DOM
  const playerTitle = document.getElementById('player-title');
  const playerSummary = document.getElementById('player-summary');
  const trackStatusTag = document.getElementById('track-status-tag');
  const btnSpeed = document.getElementById('btn-speed');
  const progressWrap = document.getElementById('progress-wrap');
  const progressFill = document.getElementById('progress-fill');
  const timeCurrent = document.getElementById('time-current');
  const timeDuration = document.getElementById('time-duration');
  const btnPlayPause = document.getElementById('btn-play-pause');
  const iconPlay = document.getElementById('icon-play');
  const iconPause = document.getElementById('icon-pause');
  const btnSeekBack = document.getElementById('btn-seek-back');
  const btnSeekForward = document.getElementById('btn-seek-forward');
  const btnPrev = document.getElementById('btn-prev');
  const btnNext = document.getElementById('btn-next');
  const btnSendPlaybackLog = document.getElementById('btn-send-playback-log');

  // -------------------------------------------------------------
  // PWA Service Worker Registration & Offline Detection
  // -------------------------------------------------------------
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js')
      .then((reg) => {
        console.log('[App] Service Worker registered with scope:', reg.scope);
      })
      .catch((err) => {
        console.warn('[App] SW registration failed:', err);
      });

    navigator.serviceWorker.addEventListener('message', (event) => {
      if (event.data && event.data.type === 'AUDIO_CACHED') {
        cachedAudioUrls.add(event.data.url);
        renderQueue();
      }
    });
  }

  function loadPendingListenedIds() {
    try {
      const raw = localStorage.getItem(PENDING_LISTENED_STORAGE_KEY);
      if (!raw) return new Set();
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        return new Set(parsed.filter(id => typeof id === 'string' && id.length > 0));
      }
    } catch (err) {
      console.warn('[App] Failed to load pending listened IDs:', err);
    }
    return new Set();
  }

  function savePendingListenedIds() {
    try {
      localStorage.setItem(
        PENDING_LISTENED_STORAGE_KEY,
        JSON.stringify(Array.from(pendingListenedIds))
      );
    } catch (err) {
      console.warn('[App] Failed to persist pending listened IDs:', err);
    }
  }

  function addPendingListenedId(itemId) {
    if (!itemId) return;
    if (!pendingListenedIds.has(itemId)) {
      pendingListenedIds.add(itemId);
      savePendingListenedIds();
    }
  }

  function removePendingListenedId(itemId) {
    if (!itemId) return;
    if (pendingListenedIds.delete(itemId)) {
      savePendingListenedIds();
    }
  }

  async function syncMarkListenedToServer(itemId) {
    if (!itemId) return { synced: false, skipped: true };
    if (autoMarkingListenedIds.has(itemId)) {
      return { synced: false, inFlight: true };
    }
    autoMarkingListenedIds.add(itemId);
    try {
      const res = await fetch(`/api/queue/${encodeURIComponent(itemId)}/listened`, {
        method: 'POST',
        credentials: 'same-origin',
        keepalive: true,
      });
      if (res.ok || res.status === 404) {
        removePendingListenedId(itemId);
        return { synced: true, status: res.status };
      }
      console.warn(`[App] Mark listened returned HTTP ${res.status} for ${itemId}; keeping in pending queue`);
      return { synced: false, status: res.status };
    } catch (err) {
      console.warn(`[App] Mark listened failed for ${itemId} (may be offline); keeping in pending queue:`, err);
      return { synced: false, error: err };
    } finally {
      autoMarkingListenedIds.delete(itemId);
    }
  }

  async function flushPendingListened(options = {}) {
    const { minIntervalMs = 0 } = options;
    if (pendingListenedIds.size === 0) {
      return { syncedCount: 0, remainingCount: 0 };
    }
    if (!navigator.onLine) {
      return { syncedCount: 0, remainingCount: pendingListenedIds.size };
    }
    if (flushPendingListenedPromise) {
      return flushPendingListenedPromise;
    }
    const now = Date.now();
    if (minIntervalMs > 0 && now - lastFlushTriggerAt < minIntervalMs) {
      return { syncedCount: 0, remainingCount: pendingListenedIds.size, debounced: true };
    }
    lastFlushTriggerAt = now;

    flushPendingListenedPromise = (async () => {
      let syncedCount = 0;
      const idsToSync = Array.from(pendingListenedIds);
      for (const id of idsToSync) {
        if (!navigator.onLine) break;
        if (!pendingListenedIds.has(id)) continue;
        const result = await syncMarkListenedToServer(id);
        if (result.synced) {
          syncedCount += 1;
        }
      }
      return { syncedCount, remainingCount: pendingListenedIds.size };
    })();

    try {
      return await flushPendingListenedPromise;
    } finally {
      flushPendingListenedPromise = null;
    }
  }

  function updateNetworkStatus() {
    if (navigator.onLine) {
      networkBadge.textContent = 'ONLINE';
      networkBadge.className = 'status-badge online';
    } else {
      networkBadge.textContent = 'OFFLINE';
      networkBadge.className = 'status-badge offline';
      showToast('オフラインモード（キャッシュ済み音声のみ再生可能）');
    }
  }

  window.addEventListener('online', () => {
    updateNetworkStatus();
    flushPendingListened().then((res) => {
      if (res && res.syncedCount > 0) {
        fetchQueue({ skipFlush: true });
      }
    });
  });
  window.addEventListener('offline', updateNetworkStatus);
  document.addEventListener('visibilitychange', () => {
    logPlaybackEvent('visibilitychange', { hidden: document.hidden });
    if (document.visibilityState === 'visible') {
      syncPlaybackUIWithAudio();
      if (!userPaused && audio.paused && !audio.ended && currentTrackId && audio.src) {
        logPlaybackEvent('visibility_auto_resume');
        safePlayAudio('visibility-resume', {
          maxRetries: 1,
          retryDelayMs: 400,
          allowRetryOnNotAllowed: true,
        });
      }
      flushPendingListened({ minIntervalMs: 1500 }).then((res) => {
        if (res && res.syncedCount > 0) {
          fetchQueue({ skipFlush: true });
        }
      });
    }
  });
  window.addEventListener('focus', () => {
    flushPendingListened({ minIntervalMs: 1500 }).then((res) => {
      if (res && res.syncedCount > 0) {
        fetchQueue({ skipFlush: true });
      }
    });
  });
  updateNetworkStatus();

  // -------------------------------------------------------------
  // Helpers
  // -------------------------------------------------------------
  function showToast(msg) {
    toast.textContent = msg;
    toast.classList.add('show');
    setTimeout(() => {
      toast.classList.remove('show');
    }, 2800);
  }

  function formatTime(seconds) {
    if (isNaN(seconds) || seconds < 0) return '0:00';
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs < 10 ? '0' : ''}${secs}`;
  }

  function escapeHtml(str) {
    if (!str) return '';
    return str
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  const RO_ICONS = {
    spark: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><polygon points="12 2 14.9 9.1 22 12 14.9 14.9 12 22 9.1 14.9 2 12 9.1 9.1 12 2"/></svg>',
    mic: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><rect x="9" y="2" width="6" height="12"/><path d="M5 10v2a7 7 0 0 0 14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>',
    volume: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.5 8.5a5 5 0 0 1 0 7"/></svg>',
    file: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M14 2H6v20h12V8z"/><polyline points="14 2 14 8 18 8"/></svg>',
    bolt: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
    link: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>',
    check: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>',
    note: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M14 2H6v20h12V8z"/><polyline points="14 2 14 8 18 8"/><line x1="9" y1="13" x2="15" y2="13"/><line x1="9" y1="17" x2="13" y2="17"/></svg>',
    clock: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><rect x="3" y="3" width="18" height="18"/><polyline points="12 7 12 12 16 14"/></svg>',
    alert: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><polygon points="12 3 22 20 2 20 12 3"/><line x1="12" y1="10" x2="12" y2="14"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
    headphones: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1v-6h3z"/><path d="M3 19a2 2 0 0 0 2 2h1v-6H3z"/></svg>',
    download: '<svg class="ro-icon ro-icon-inline" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M21 15v4H3v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="3" x2="12" y2="15"/></svg>',
    list: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><line x1="8" y1="6" x2="21" y2="6"/><line x1="8" y1="12" x2="21" y2="12"/><line x1="8" y1="18" x2="21" y2="18"/><rect x="3" y="5" width="2" height="2" fill="currentColor" stroke="none"/><rect x="3" y="11" width="2" height="2" fill="currentColor" stroke="none"/><rect x="3" y="17" width="2" height="2" fill="currentColor" stroke="none"/></svg>',
    news: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><rect x="3" y="4" width="18" height="16"/><line x1="7" y1="9" x2="17" y2="9"/><line x1="7" y1="13" x2="12" y2="13"/></svg>',
    pen: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5l4 4L7 21H3v-4z"/></svg>',
    calendar: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><rect x="3" y="4" width="18" height="17"/><line x1="16" y1="2" x2="16" y2="6"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="3" y1="10" x2="21" y2="10"/></svg>',
    globe: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><circle cx="12" cy="12" r="9"/><line x1="3" y1="12" x2="21" y2="12"/><path d="M12 3a14 14 0 0 1 0 18"/><path d="M12 3a14 14 0 0 0 0 18"/></svg>',
    bulb: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M9 18h6"/><path d="M10 22h4"/><path d="M12 2a7 7 0 0 0-4 12.7V17h8v-2.3A7 7 0 0 0 12 2z"/></svg>',
    trash: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14H5V6m3 0V3h8v3"/></svg>',
    undo: '<svg class="ro-icon" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><polyline points="9 14 4 9 9 4"/><path d="M20 20v-7a4 4 0 0 0-4-4H4"/></svg>',
    external: '<svg class="ro-icon" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="square" stroke-linejoin="miter" aria-hidden="true"><path d="M18 13v6H5V6h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/></svg>',
  };

  function renderEngineBadge(engine) {
    if (engine === 'aivisspeech') {
      return `<span class="badge-tts-engine aivisspeech" title="AivisSpeechで生成">${RO_ICONS.spark} AivisSpeech</span>`;
    }
    if (engine === 'voicepeak') {
      return `<span class="badge-tts-engine voicepeak" title="VOICEPEAKで生成">${RO_ICONS.mic} VOICEPEAK</span>`;
    }
    if (engine === 'edge_tts') {
      return `<span class="badge-tts-engine edge-tts" title="Edge-TTSで生成">${RO_ICONS.volume} Edge-TTS</span>`;
    }
    return '';
  }

  // -------------------------------------------------------------
  // Tab Switcher (4 tabs: queue | curator | radar | add)
  // -------------------------------------------------------------
  function switchTab(target) {
    if (target === activeTab) return;
    activeTab = target;

    const tabs = [
      { key: 'queue', btn: tabBtnQueue, pane: paneQueue },
      { key: 'curator', btn: tabBtnCurator, pane: paneCurator },
      { key: 'radar', btn: tabBtnRadar, pane: paneRadar },
      { key: 'add', btn: tabBtnAdd, pane: paneAdd },
    ];
    tabs.forEach(({ key, btn, pane }) => {
      if (!btn || !pane) return;
      const isActive = key === target;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
      pane.style.display = isActive ? 'flex' : 'none';
    });

    if (target === 'curator') {
      if (!curatorLoadedOnce) {
        curatorLoadedOnce = true;
        fetchCuratorDaily();
      } else {
        fetchCuratorStatus();
      }
    } else if (target === 'radar') {
      if (!radarLoadedOnce) {
        radarLoadedOnce = true;
        fetchRadarToday();
      } else {
        fetchRadarStatus();
      }
    }
  }

  tabBtnQueue.addEventListener('click', () => switchTab('queue'));
  if (tabBtnCurator) tabBtnCurator.addEventListener('click', () => switchTab('curator'));
  if (tabBtnRadar) tabBtnRadar.addEventListener('click', () => switchTab('radar'));
  if (tabBtnAdd) tabBtnAdd.addEventListener('click', () => switchTab('add'));

  // -------------------------------------------------------------
  // Cache Verification & Auto Pre-caching
  // -------------------------------------------------------------
  function requestAudioCache(audioUrl) {
    if (!audioUrl || !navigator.onLine || cachedAudioUrls.has(audioUrl)) return;
    if (!('serviceWorker' in navigator)) return;
    const msg = { type: 'CACHE_AUDIO', url: audioUrl };
    if (navigator.serviceWorker.controller) {
      navigator.serviceWorker.controller.postMessage(msg);
    } else if (navigator.serviceWorker.ready) {
      navigator.serviceWorker.ready.then((reg) => {
        if (reg && reg.active) {
          reg.active.postMessage(msg);
        }
      }).catch(() => {});
    }
  }

  async function precacheUpcomingAudio(startIndex = currentIndex, lookaheadCount = 1) {
    if (!('caches' in window) || document.hidden || startIndex < 0 || queue.length === 0) return;
    try {
      const targetUrls = [];
      let collected = 0;
      const maxTargets = Math.max(0, lookaheadCount);
      for (let i = startIndex + 1; i < queue.length && collected < maxTargets; i++) {
        const item = queue[i];
        if (
          item &&
          isItemPlayable(item) &&
          item.audio_filename &&
          !pendingListenedIds.has(item.id)
        ) {
          targetUrls.push(`/audio/${item.audio_filename}`);
          collected += 1;
        }
      }
      if (targetUrls.length === 0) return;

      const cache = await caches.open(CACHE_NAME);
      for (const audioUrl of targetUrls) {
        const match = await cache.match(audioUrl);
        if (match) {
          cachedAudioUrls.add(audioUrl);
        } else {
          requestAudioCache(audioUrl);
        }
      }
    } catch (e) {
      console.warn('Upcoming audio precache error:', e);
    }
  }

  async function checkOfflineCache() {
    if (!('caches' in window)) return;
    try {
      const cache = await caches.open(CACHE_NAME);
      for (const item of queue) {
        if (item.has_audio !== false && !item.audio_deleted && item.status === 'ready' && item.audio_filename) {
          const audioUrl = `/audio/${item.audio_filename}`;
          const match = await cache.match(audioUrl);
          if (match) {
            cachedAudioUrls.add(audioUrl);
          }
        }
      }
    } catch (e) {
      console.warn('Cache check error:', e);
    }
  }

  // -------------------------------------------------------------
  // API Calls: Queue
  // -------------------------------------------------------------
  function switchQueueFilter(filter) {
    if (filter !== 'unread' && filter !== 'listened') return;
    if (queueFilter === filter) return;
    queueFilter = filter;
    if (queueFilterUnread) {
      queueFilterUnread.classList.toggle('active', filter === 'unread');
      queueFilterUnread.setAttribute('aria-selected', filter === 'unread' ? 'true' : 'false');
    }
    if (queueFilterListened) {
      queueFilterListened.classList.toggle('active', filter === 'listened');
      queueFilterListened.setAttribute('aria-selected', filter === 'listened' ? 'true' : 'false');
    }
    fetchQueue();
  }

  if (queueFilterUnread) {
    queueFilterUnread.addEventListener('click', () => switchQueueFilter('unread'));
  }
  if (queueFilterListened) {
    queueFilterListened.addEventListener('click', () => switchQueueFilter('listened'));
  }

  async function fetchQueue(options = {}) {
    const { skipFlush = false } = options;
    try {
      if (!skipFlush && pendingListenedIds.size > 0 && navigator.onLine) {
        await flushPendingListened();
      }
      const reqFilter = queueFilter;
      const mySeq = ++fetchQueueSeq;
      const endpoint = reqFilter === 'listened' ? '/api/queue?filter=listened' : '/api/queue';
      const res = await fetch(endpoint, { credentials: 'same-origin' });
      if (!res.ok) throw new Error('Failed to fetch queue');
      const data = await res.json();

      // Ignore stale responses if a newer fetchQueue or local mutation occurred in the meantime
      if (mySeq !== fetchQueueSeq || reqFilter !== queueFilter) {
        return;
      }

      // Never let locally pending-listened items flicker back into the unread view
      queue = queueFilter === 'unread'
        ? data.filter(it => !pendingListenedIds.has(it.id))
        : data;

      if (currentTrackId) {
        currentIndex = queue.findIndex(it => it.id === currentTrackId);
      } else {
        currentIndex = -1;
      }

      if (currentTrackId && currentIndex !== -1 && audio.src) {
        preloadStandbyNextTrack();
      } else if (standbyTrackId) {
        clearStandbyAudio();
      }

      renderQueue();
      if (queueFilter === 'unread') {
        checkOfflineCache();
      }

      // If nothing is loaded yet and we are on unread queue, set up the first ready item
      if (!currentTrackId && queueFilter === 'unread' && queue.length > 0) {
        const firstReady = queue.findIndex(it => it.status === 'ready');
        if (firstReady !== -1) {
          loadTrack(firstReady, false);
        }
      }
    } catch (err) {
      console.warn('Queue fetch error (may be offline):', err);
    }
  }

  async function addUrl(url) {
    try {
      showToast('記事をキューに追加中...');
      const res = await fetch('/api/queue', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: url })
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.detail || 'URL追加に失敗しました');
      }
      urlInput.value = '';
      showToast('キューに追加しました。音声を生成しています...');
      if (queueFilter !== 'unread') {
        switchQueueFilter('unread');
      }
      switchTab('queue');
      await fetchQueue();
    } catch (err) {
      alert(`エラー: ${err.message}`);
    }
  }

  async function handlePdfUpload(file) {
    if (!file) return;
    const isPdf = file.name.toLowerCase().endsWith('.pdf') || (file.type && file.type.includes('pdf'));
    if (!isPdf) {
      showToast('⚠️ PDFファイル（.pdf）を指定してください');
      return;
    }

    try {
      showToast(`📁 「${file.name}」をアップロード中...`);
      const formData = new FormData();
      formData.append('file', file);

      const res = await fetch('/api/upload-pdf', {
        method: 'POST',
        body: formData
      });

      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: 'アップロードに失敗しました' }));
        throw new Error(err.detail || 'アップロードに失敗しました');
      }

      showToast(`✅ 「${file.name}」をキューに追加しました。Gemini解析中...`);
      if (pdfFileInput) pdfFileInput.value = '';
      if (queueFilter !== 'unread') {
        switchQueueFilter('unread');
      }
      switchTab('queue');
      await fetchQueue();
    } catch (err) {
      alert(`PDFアップロードエラー: ${err.message}`);
    }
  }

  async function markListened(itemId) {
    if (!itemId) return;
    addPendingListenedId(itemId);
    fetchQueueSeq += 1;
    if (itemId === standbyTrackId) {
      clearStandbyAudio();
    }

    let nextTrackIdToPlay = null;
    if (currentTrackId === itemId) {
      userPaused = true;
      playAttemptSeq += 1;
      clearTrackTransitionGuard();
      clearStallRecoveryState(true);
      audio.pause();
      isPlaying = false;
      updatePlayPauseUI();
      const nextItem = queue.find((it, idx) =>
        idx > currentIndex && it.id !== itemId && it.status === 'ready' && !pendingListenedIds.has(it.id)
      );
      if (nextItem) {
        nextTrackIdToPlay = nextItem.id;
      }
    }

    if (queueFilter === 'unread') {
      queue = queue.filter(it => it.id !== itemId);
    } else {
      const target = queue.find(it => it.id === itemId);
      if (target) target.status = 'listened';
    }

    if (currentTrackId === itemId) {
      if (nextTrackIdToPlay) {
        const nextIdx = queue.findIndex(it => it.id === nextTrackIdToPlay);
        if (nextIdx !== -1) {
          loadTrack(nextIdx, true);
        } else {
          resetPlayer();
        }
      } else {
        resetPlayer();
      }
    } else {
      if (currentTrackId) {
        currentIndex = queue.findIndex(it => it.id === currentTrackId);
        if (currentIndex !== -1 && audio.src) {
          preloadStandbyNextTrack();
        }
      }
      renderQueue();
    }

    const res = await syncMarkListenedToServer(itemId);
    if (res.synced) {
      showToast('既読にしました（「既読」タブから振り返り可能）');
      await fetchQueue({ skipFlush: true });
    } else {
      showToast('既読にしました（オンライン復帰時に自動同期します）');
    }
  }

  async function markUnread(itemId) {
    removePendingListenedId(itemId);
    try {
      const res = await fetch(`/api/queue/${encodeURIComponent(itemId)}/unread`, {
        method: 'POST',
        credentials: 'same-origin',
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || '未読へ戻せませんでした');
      }
      showToast('未読キューへ戻しました');
      await fetchQueue();
    } catch (err) {
      showToast(`エラー: ${err.message}`);
    }
  }

  async function sendQueueItemToMatrixNote(item, btn) {
    if (item.sent_to_matrix_note) {
      showToast('すでに Matrix Note へ送信済みです');
      return;
    }
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `${RO_ICONS.clock} 送信中...`;
    try {
      const res = await fetch(`/api/queue/${item.id}/send-to-matrix-note`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ force: false }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Matrix Note 送信に失敗しました');
      }
      const data = await res.json();
      item.sent_to_matrix_note = true;
      item.matrix_note_id = data.note_id || item.matrix_note_id;
      btn.classList.add('sent');
      btn.innerHTML = `${RO_ICONS.check} Matrix済`;
      showToast(data.already_sent ? 'すでに Matrix Note へ送信済みです' : '📝 Matrix Note へメモを送信しました！');
    } catch (err) {
      showToast(`エラー: ${err.message}`);
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  }

  async function deleteItem(itemId) {
    if (!confirm('このアイテムを削除しますか？')) return;
    try {
      await fetch(`/api/queue/${itemId}`, { method: 'DELETE' });
      showToast('アイテムを削除しました');
      if (itemId === standbyTrackId) {
        clearStandbyAudio();
      }
      if (currentTrackId === itemId) {
        userPaused = true;
        playAttemptSeq += 1;
        clearTrackTransitionGuard();
        clearStallRecoveryState(true);
        audio.pause();
        isPlaying = false;
        updatePlayPauseUI();
        resetPlayer();
      }
      await fetchQueue();
    } catch (err) {
      console.error(err);
    }
  }

  // -------------------------------------------------------------
  // Audio Player Management & Background Playback Stability
  // -------------------------------------------------------------
  function isItemPlayable(item) {
    if (!item) return false;
    if (item.audio_deleted || item.has_audio === false) return false;
    return item.status === 'ready' || item.status === 'listened';
  }

  function getPlaybackDebugEvents() {
    try {
      const raw = localStorage.getItem(PLAYBACK_DEBUG_LOG_KEY);
      const list = raw ? JSON.parse(raw) : [];
      return Array.isArray(list) ? list : [];
    } catch (_) {
      return [];
    }
  }

  async function getServiceWorkerStateLabel() {
    if (!('serviceWorker' in navigator)) return 'unsupported';
    try {
      const reg = await navigator.serviceWorker.getRegistration('/sw.js');
      if (!reg) return navigator.serviceWorker.controller ? 'controlled_no_reg' : 'unregistered';
      if (reg.active) return reg.waiting ? 'active+waiting' : 'active';
      if (reg.waiting) return 'waiting';
      if (reg.installing) return 'installing';
      return 'registered';
    } catch (_) {
      return 'unknown';
    }
  }

  async function sendPlaybackDebugLog() {
    if (!btnSendPlaybackLog) return;
    const origHtml = btnSendPlaybackLog.innerHTML;
    btnSendPlaybackLog.disabled = true;
    btnSendPlaybackLog.textContent = '送信中...';
    try {
      const events = getPlaybackDebugEvents();
      const swState = await getServiceWorkerStateLabel();
      const payload = {
        appVersion: APP_VERSION,
        cacheName: CACHE_NAME,
        swState,
        onLine: navigator.onLine,
        userAgent: navigator.userAgent,
        snapshot: {
          currentTrackId: currentTrackId || null,
          currentTime: Number.isFinite(audio.currentTime) ? Number(audio.currentTime.toFixed(2)) : null,
          duration: Number.isFinite(audio.duration) ? Number(audio.duration.toFixed(2)) : null,
          paused: audio.paused,
          ended: audio.ended,
          readyState: audio.readyState,
          networkState: audio.networkState,
          visibilityState: document.visibilityState,
          userPaused,
          isTransitioningTrack,
        },
        events,
      };
      const res = await fetch('/api/debug/playback-log', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${res.status}`);
      }
      const data = await res.json();
      showToast(`再生ログを送信しました（${data.saved_events ?? events.length}件）`);
    } catch (err) {
      console.warn('[App] Failed to send playback debug log:', err);
      showToast(`ログ送信に失敗しました: ${err.message}`);
    } finally {
      btnSendPlaybackLog.disabled = false;
      btnSendPlaybackLog.innerHTML = origHtml;
    }
  }

  function logPlaybackEvent(eventName, detail = {}) {
    try {
      const entry = {
        ts: new Date().toISOString(),
        ev: eventName,
        id: currentTrackId || null,
        t: Number.isFinite(audio.currentTime) ? Number(audio.currentTime.toFixed(2)) : null,
        dur: Number.isFinite(audio.duration) ? Number(audio.duration.toFixed(2)) : null,
        rs: audio.readyState,
        ns: audio.networkState,
        p: audio.paused,
        e: audio.ended,
        vis: document.visibilityState,
        up: userPaused,
        tr: isTransitioningTrack,
        slot: audio && audio.id === 'audio-player-standby' ? 'B' : 'A',
        ...detail,
      };
      const raw = localStorage.getItem(PLAYBACK_DEBUG_LOG_KEY);
      const list = raw ? JSON.parse(raw) : [];
      const arr = Array.isArray(list) ? list : [];
      arr.push(entry);
      if (arr.length > MAX_PLAYBACK_DEBUG_LOGS) {
        arr.splice(0, arr.length - MAX_PLAYBACK_DEBUG_LOGS);
      }
      localStorage.setItem(PLAYBACK_DEBUG_LOG_KEY, JSON.stringify(arr));
    } catch (_) {}
  }

  function clearTrackTransitionGuard() {
    isTransitioningTrack = false;
    if (trackTransitionTimer) {
      clearTimeout(trackTransitionTimer);
      trackTransitionTimer = null;
    }
    if (postTransitionPauseTimer) {
      clearTimeout(postTransitionPauseTimer);
      postTransitionPauseTimer = null;
    }
  }

  function beginTrackTransitionGuard() {
    clearTrackTransitionGuard();
    isTransitioningTrack = true;
    trackTransitionTimer = setTimeout(() => {
      trackTransitionTimer = null;
      isTransitioningTrack = false;
    }, TRACK_TRANSITION_GRACE_MS);
  }

  function clearStallRecoveryState(resetCount = false) {
    if (stallRecoveryTimer) {
      clearTimeout(stallRecoveryTimer);
      stallRecoveryTimer = null;
    }
    if (pendingStallMetadataHandler) {
      const targetEl = pendingStallMetadataTarget || audio;
      if (targetEl) {
        targetEl.removeEventListener('loadedmetadata', pendingStallMetadataHandler);
      }
      pendingStallMetadataHandler = null;
      pendingStallMetadataTarget = null;
    }
    if (resetCount) {
      stallRecoveryCount = 0;
    }
  }

  function syncPlaybackUIWithAudio() {
    const actuallyPlaying = !!(audio.src && !audio.paused && !audio.ended);
    if (isPlaying !== actuallyPlaying) {
      isPlaying = actuallyPlaying;
      updatePlayPauseUI();
    }
    if (actuallyPlaying) {
      syncMediaSessionPlaybackState('playing');
      syncMediaSessionPositionState(true);
    } else if (currentTrackId && audio.src) {
      syncMediaSessionPlaybackState(audio.ended ? 'none' : 'paused');
      syncMediaSessionPositionState(true);
    } else {
      syncMediaSessionPlaybackState('none');
    }
  }

  function safePlayAudio(reason = 'play', options = {}) {
    const {
      maxRetries = 2,
      retryDelayMs = 600,
      allowRetryOnNotAllowed = false,
      attempt = 0,
      seq = ++playAttemptSeq,
    } = options;

    if (userPaused || !audio.src || seq !== playAttemptSeq) {
      return Promise.resolve(false);
    }

    const playPromise = audio.play();
    if (!playPromise || typeof playPromise.then !== 'function') {
      isPlaying = true;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState('playing');
      return Promise.resolve(true);
    }

    return playPromise.then(() => {
      if (seq !== playAttemptSeq) return false;
      isPlaying = true;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState('playing');
      syncMediaSessionPositionState(true);
      return true;
    }).catch((err) => {
      if (seq !== playAttemptSeq) return false;
      const errName = err && err.name ? err.name : '';
      const isNotAllowed = errName === 'NotAllowedError';
      const canRetry =
        attempt < maxRetries &&
        !userPaused &&
        !audio.ended &&
        !!audio.src &&
        (!isNotAllowed || allowRetryOnNotAllowed);

      if (canRetry) {
        const delay = retryDelayMs * (attempt + 1);
        console.warn(`[App] audio.play() failed (${reason}, attempt ${attempt + 1}/${maxRetries + 1}), retrying in ${delay}ms:`, err);
        return new Promise((resolve) => {
          setTimeout(() => {
            if (seq !== playAttemptSeq || userPaused || audio.ended || !audio.src) {
              resolve(false);
              return;
            }
            resolve(
              safePlayAudio(reason, {
                maxRetries,
                retryDelayMs,
                allowRetryOnNotAllowed,
                attempt: attempt + 1,
                seq,
              })
            );
          }, delay);
        });
      }

      console.warn(`[App] audio.play() failed (${reason}):`, err);
      logPlaybackEvent('play_failed', { reason, errName: errName || 'Error', msg: err && err.message ? err.message : String(err) });
      clearTrackTransitionGuard();
      isPlaying = false;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState(currentTrackId && audio.src ? 'paused' : 'none');
      return false;
    });
  }

  function scheduleStallRecovery(triggerEvent) {
    if (
      userPaused ||
      audio.paused ||
      audio.ended ||
      !currentTrackId ||
      !audio.src
    ) {
      return;
    }
    if (stallRecoveryTimer) return;
    if (stallRecoveryCount >= MAX_STALL_RECOVERIES_PER_TRACK) {
      console.warn(`[App] Stall recovery limit (${MAX_STALL_RECOVERIES_PER_TRACK}) reached for track ${currentTrackId}`);
      return;
    }

    const trackedId = currentTrackId;
    stallRecoveryTimer = setTimeout(() => {
      stallRecoveryTimer = null;
      if (
        userPaused ||
        audio.ended ||
        currentTrackId !== trackedId ||
        !audio.src
      ) {
        return;
      }
      // If playback already resumed and has sufficient buffered data, skip recovery
      if (!audio.paused && audio.readyState >= 3) {
        return;
      }

      stallRecoveryCount += 1;
      const resumeTime = Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
      const targetRate = speeds[currentSpeedIdx] || 1.0;
      console.warn(
        `[App] Attempting playback recovery #${stallRecoveryCount}/${MAX_STALL_RECOVERIES_PER_TRACK} after '${triggerEvent}' at ${resumeTime.toFixed(1)}s`
      );

      if (audio.readyState < 2 || audio.networkState === HTMLMediaElement.NETWORK_NO_SOURCE) {
        const trackedEl = audio;
        const currentSrc = trackedEl.src;
        if (pendingStallMetadataHandler) {
          const prevEl = pendingStallMetadataTarget || trackedEl;
          prevEl.removeEventListener('loadedmetadata', pendingStallMetadataHandler);
          pendingStallMetadataHandler = null;
          pendingStallMetadataTarget = null;
        }
        const onMetadataRestored = (e) => {
          trackedEl.removeEventListener('loadedmetadata', onMetadataRestored);
          if (pendingStallMetadataHandler === onMetadataRestored) {
            pendingStallMetadataHandler = null;
            pendingStallMetadataTarget = null;
          }
          if (e.target !== audio || currentTrackId !== trackedId || userPaused) return;
          if (resumeTime > 0 && Number.isFinite(audio.duration) && resumeTime < audio.duration) {
            try {
              audio.currentTime = resumeTime;
            } catch (err) {
              console.warn('[App] Failed to restore resumeTime:', err);
            }
          }
          audio.defaultPlaybackRate = targetRate;
          audio.playbackRate = targetRate;
          safePlayAudio('stall-reload', { maxRetries: 1, retryDelayMs: 600, allowRetryOnNotAllowed: true });
        };
        pendingStallMetadataTarget = trackedEl;
        pendingStallMetadataHandler = onMetadataRestored;
        trackedEl.addEventListener('loadedmetadata', onMetadataRestored);
        trackedEl.src = currentSrc;
        trackedEl.load();
      } else {
        audio.defaultPlaybackRate = targetRate;
        audio.playbackRate = targetRate;
        safePlayAudio('stall-resume', { maxRetries: 1, retryDelayMs: 600, allowRetryOnNotAllowed: true });
      }
    }, STALL_RECOVERY_DELAY_MS);
  }

  function findNextPlayableTrack(afterIndex = currentIndex, excludeId = currentTrackId) {
    if (afterIndex < 0) return null;
    for (let i = afterIndex + 1; i < queue.length; i++) {
      const candidate = queue[i];
      if (
        candidate &&
        candidate.id !== excludeId &&
        candidate.status === 'ready' &&
        !pendingListenedIds.has(candidate.id) &&
        isItemPlayable(candidate)
      ) {
        return candidate;
      }
    }
    return null;
  }

  function clearStandbyAudio() {
    standbyTrackId = null;
    standbyUrl = null;
    if (!standbyAudio) return;
    try {
      standbyAudio.pause();
      if (standbyAudio.hasAttribute('src')) {
        standbyAudio.removeAttribute('src');
        standbyAudio.load();
      }
    } catch (_) {}
  }

  function preloadStandbyNextTrack() {
    if (!standbyAudio || currentIndex < 0 || !currentTrackId) return;
    const nextItem = findNextPlayableTrack(currentIndex, currentTrackId);
    if (!nextItem) {
      if (standbyTrackId || standbyUrl) {
        clearStandbyAudio();
      }
      return;
    }
    const nextUrl = `/audio/${nextItem.audio_filename}`;
    const targetRate = speeds[currentSpeedIdx] || 1.0;
    if (standbyTrackId === nextItem.id && standbyUrl === nextUrl) {
      if (standbyAudio.defaultPlaybackRate !== targetRate || standbyAudio.playbackRate !== targetRate) {
        standbyAudio.defaultPlaybackRate = targetRate;
        standbyAudio.playbackRate = targetRate;
      }
      return;
    }
    standbyTrackId = nextItem.id;
    standbyUrl = nextUrl;
    standbyAudio.preload = 'auto';
    standbyAudio.src = nextUrl;
    standbyAudio.defaultPlaybackRate = targetRate;
    standbyAudio.playbackRate = targetRate;
    standbyAudio.load();
    logPlaybackEvent('standby_preload', { nextId: nextItem.id });
  }

  async function switchToStandbyTrack(trigger = 'overlap', remSec = null) {
    if (dualSwitchInProgress) return false;
    if (!standbyAudio || !standbyTrackId || !standbyUrl || !standbyAudio.src) return false;
    if (dualSwitchedFromTrackId === currentTrackId) return false;

    const finishedId = currentTrackId;
    const finishedItem =
      queue.find(it => it.id === finishedId) ||
      (currentTrackItem && currentTrackItem.id === finishedId ? currentTrackItem : null);
    const nextItem = findNextPlayableTrack(currentIndex, finishedId);
    if (!nextItem || nextItem.id !== standbyTrackId) {
      preloadStandbyNextTrack();
      return false;
    }

    const oldAudio = audio;
    const newAudio = standbyAudio;
    const targetSpeed = speeds[currentSpeedIdx] || 1.0;
    const standbyRs = newAudio.readyState;
    const fromBg = document.hidden || document.visibilityState !== 'visible';

    dualSwitchInProgress = true;
    try {
      // 1. Start standby audio BEFORE pausing old audio (zero AudioSink gap)
      try {
        newAudio.currentTime = 0;
      } catch (_) {}
      newAudio.defaultPlaybackRate = targetSpeed;
      newAudio.playbackRate = targetSpeed;
      await newAudio.play();

      if (userPaused || currentTrackId !== finishedId) {
        try {
          newAudio.pause();
        } catch (_) {}
        dualSwitchInProgress = false;
        return false;
      }

      // 2. Swap active <-> standby references, mark old track listened, update UI & MediaSession
      audio = newAudio;
      standbyAudio = oldAudio;
      dualSwitchedFromTrackId = finishedId;
      standbyTrackId = null;
      standbyUrl = null;

      clearStallRecoveryState(true);
      playAttemptSeq += 1;
      postTransitionPauseRetries = 0;
      lastAutoTransitionPlayingAt = Date.now();
      lastTrackWasBgAutoTransition = fromBg;

      let shouldMarkListened = false;
      if (finishedId && (!finishedItem || finishedItem.status !== 'listened')) {
        if (finishedItem) {
          finishedItem.status = 'listened';
        }
        addPendingListenedId(finishedId);
        fetchQueueSeq += 1;
        if (queueFilter === 'unread') {
          queue = queue.filter(it => it.id !== finishedId);
        }
        shouldMarkListened = true;
      }

      currentTrackId = nextItem.id;
      currentTrackItem = nextItem;
      currentIndex = queue.findIndex(it => it.id === nextItem.id);
      userPaused = false;
      isPlaying = true;
      beginTrackTransitionGuard();

      playerTitle.textContent = nextItem.title;
      playerSummary.textContent = nextItem.summary || 'サマリーなし';
      trackStatusTag.textContent = `TRACK ${currentIndex + 1}/${queue.length}`;
      timeCurrent.textContent = '0:00';
      timeDuration.textContent = formatTime(
        Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : (nextItem.audio_duration_sec || 0)
      );
      progressFill.style.width = '0%';

      updatePlayPauseUI();
      updateMediaSession(nextItem);
      syncMediaSessionPlaybackState('playing');
      syncMediaSessionPositionState(true);
      renderQueue();
      if (!document.hidden && currentIndex !== -1) {
        precacheUpcomingAudio(currentIndex, 1);
      }

      logPlaybackEvent(trigger === 'ended' ? 'dual_ended_switch' : 'dual_overlap_switch', {
        rem: Number.isFinite(remSec) ? Number(remSec.toFixed(2)) : null,
        standbyRs,
        nextId: nextItem.id,
        fromBg,
      });

      // 3. Safely pause and clear old audio (now standbyAudio; ignored by e.target !== audio guard)
      clearStandbyAudio();
      dualSwitchInProgress = false;
      dualSwitchedFromTrackId = null;

      if (shouldMarkListened) {
        autoMarkTrackListened(finishedId);
      }
      if (currentIndex !== -1) {
        preloadStandbyNextTrack();
      }
      return true;
    } catch (err) {
      dualSwitchInProgress = false;
      logPlaybackEvent('dual_switch_failed', {
        trigger,
        standbyRs,
        errName: err && err.name ? err.name : 'Error',
        msg: err && err.message ? err.message : String(err),
      });
      console.warn('[App] Dual audio switch failed:', err);
      return false;
    }
  }

  function loadTrack(index, autoPlay = true, options = {}) {
    if (index < 0 || index >= queue.length) return;
    const item = queue[index];
    if (!isItemPlayable(item)) {
      if (item.audio_deleted || item.has_audio === false) {
        showToast('音声ファイルは削除済みです（テキスト保持）');
      } else {
        showToast('このアイテムはまだ生成中です');
      }
      return;
    }

    const fromBackgroundTransition = !!options.fromBackgroundTransition;
    const targetSpeed = speeds[currentSpeedIdx] || 1.0;
    clearStandbyAudio();
    dualSwitchInProgress = false;
    dualSwitchedFromTrackId = null;
    clearStallRecoveryState(true);
    playAttemptSeq += 1;
    postTransitionPauseRetries = 0;
    lastAutoTransitionPlayingAt = 0;
    lastTrackWasBgAutoTransition = !!(autoPlay && fromBackgroundTransition);
    currentIndex = index;
    currentTrackId = item.id;
    currentTrackItem = item;
    const audioUrl = `/audio/${item.audio_filename}`;

    if (autoPlay) {
      userPaused = false;
      beginTrackTransitionGuard();
      syncMediaSessionPlaybackState('playing');
    } else {
      clearTrackTransitionGuard();
    }

    audio.src = audioUrl;
    audio.defaultPlaybackRate = targetSpeed;
    audio.playbackRate = targetSpeed;

    playerTitle.textContent = item.title;
    playerSummary.textContent = item.summary || 'サマリーなし';
    trackStatusTag.textContent = `TRACK ${currentIndex + 1}/${queue.length}`;
    timeCurrent.textContent = '0:00';
    timeDuration.textContent = formatTime(item.audio_duration_sec || 0);
    progressFill.style.width = '0%';

    updateMediaSession(item);
    renderQueue();
    if (!document.hidden) {
      precacheUpcomingAudio(index, 1);
    }

    if (autoPlay) {
      logPlaybackEvent('loadTrack_play', { fromBg: fromBackgroundTransition, cached: cachedAudioUrls.has(audioUrl) });
      safePlayAudio(fromBackgroundTransition ? 'bg-transition' : 'loadTrack', {
        maxRetries: fromBackgroundTransition ? 3 : 2,
        retryDelayMs: 500,
        allowRetryOnNotAllowed: fromBackgroundTransition,
      });
    } else {
      userPaused = true;
      isPlaying = false;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState('paused');
    }
  }

  function resetPlayer() {
    userPaused = true;
    playAttemptSeq += 1;
    lastTrackWasBgAutoTransition = false;
    lastAutoTransitionPlayingAt = 0;
    postTransitionPauseRetries = 0;
    clearStandbyAudio();
    dualSwitchInProgress = false;
    dualSwitchedFromTrackId = null;
    clearTrackTransitionGuard();
    clearStallRecoveryState(true);
    currentIndex = -1;
    currentTrackId = null;
    currentTrackItem = null;
    audio.src = '';
    playerTitle.textContent = '再生待ちのアイテムがありません';
    playerSummary.textContent = '「追加」タブや Curator から記事・PDFを追加すると、AI音声化してここで再生できます。';
    trackStatusTag.textContent = 'IDLE';
    timeCurrent.textContent = '0:00';
    timeDuration.textContent = '0:00';
    progressFill.style.width = '0%';
    syncMediaSessionPlaybackState('none');
    if ('mediaSession' in navigator && typeof navigator.mediaSession.setPositionState === 'function') {
      try {
        navigator.mediaSession.setPositionState();
      } catch (_) {}
    }
    renderQueue();
  }

  function updatePlayPauseUI() {
    if (isPlaying) {
      iconPlay.style.display = 'none';
      iconPause.style.display = 'block';
    } else {
      iconPlay.style.display = 'block';
      iconPause.style.display = 'none';
    }
  }

  function togglePlayPause() {
    if (currentIndex === -1) {
      const firstReady = queue.findIndex(it => isItemPlayable(it));
      if (firstReady !== -1) {
        loadTrack(firstReady, true);
      } else {
        showToast('再生できるアイテムがありません');
      }
      return;
    }

    if (audio.paused) {
      userPaused = false;
      safePlayAudio('user-play', { maxRetries: 1, retryDelayMs: 400 });
    } else {
      userPaused = true;
      playAttemptSeq += 1;
      clearTrackTransitionGuard();
      clearStallRecoveryState();
      audio.pause();
      isPlaying = false;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState('paused');
    }
  }

  function seekRelative(seconds) {
    if (!audio.src || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
    const newTime = Math.max(0, Math.min(audio.currentTime + seconds, audio.duration));
    audio.currentTime = newTime;
    syncMediaSessionPositionState(true);
    showToast(seconds > 0 ? `+${seconds}s 進む` : `${seconds}s 戻る`);
  }

  function playNext() {
    if (queue.length === 0) return;
    let nextIdx = -1;
    for (let i = currentIndex + 1; i < queue.length; i++) {
      if (isItemPlayable(queue[i])) {
        nextIdx = i;
        break;
      }
    }
    if (nextIdx !== -1) {
      loadTrack(nextIdx, true, { fromBackgroundTransition: document.hidden });
    } else {
      showToast('次の再生可能トラックがありません');
    }
  }

  function playPrev() {
    if (queue.length === 0) return;
    let prevIdx = -1;
    for (let i = currentIndex - 1; i >= 0; i--) {
      if (isItemPlayable(queue[i])) {
        prevIdx = i;
        break;
      }
    }
    if (prevIdx !== -1) {
      loadTrack(prevIdx, true, { fromBackgroundTransition: document.hidden });
    } else {
      showToast('前のトラックがありません');
    }
  }

  function cycleSpeed() {
    currentSpeedIdx = (currentSpeedIdx + 1) % speeds.length;
    const speed = speeds[currentSpeedIdx];
    audio.defaultPlaybackRate = speed;
    audio.playbackRate = speed;
    if (standbyAudio && standbyTrackId) {
      standbyAudio.defaultPlaybackRate = speed;
      standbyAudio.playbackRate = speed;
    }
    btnSpeed.textContent = `${speed.toFixed(speed % 1 === 0 ? 1 : 2)}x`;
    syncMediaSessionPositionState(true);
    showToast(`再生速度: ${btnSpeed.textContent}`);
  }

  async function autoMarkTrackListened(itemId) {
    if (!itemId) return;
    addPendingListenedId(itemId);
    const res = await syncMarkListenedToServer(itemId);
    if (res.synced) {
      if (res.status !== 404) {
        showToast('再生完了・既読にしました');
      }
      fetchQueue({ skipFlush: true });
    }
  }

  function advanceTrackLegacy(finishedId, finishedItem, nextItem) {
    // 1. Update local queue state for the finished track (defer network POST until after next track starts)
    let removedFromView = false;
    let shouldMarkListened = false;
    if (finishedId && (!finishedItem || finishedItem.status !== 'listened')) {
      if (finishedItem) {
        finishedItem.status = 'listened';
      }
      addPendingListenedId(finishedId);
      fetchQueueSeq += 1;
      if (queueFilter === 'unread') {
        queue = queue.filter(it => it.id !== finishedId);
        removedFromView = true;
      }
      shouldMarkListened = true;
    }

    // 2. Auto-advance directly to next ready track FIRST (transition chime is baked into the head of each track MP3)
    if (nextItem) {
      currentTrackId = nextItem.id;
      currentTrackItem = nextItem;
      currentIndex = queue.findIndex(it => it.id === nextItem.id);
      if (currentIndex !== -1) {
        loadTrack(currentIndex, true, {
          fromBackgroundTransition: document.hidden || document.visibilityState !== 'visible',
        });
      } else {
        clearTrackTransitionGuard();
        isPlaying = false;
        updatePlayPauseUI();
        syncMediaSessionPlaybackState('none');
        renderQueue();
      }
    } else if (removedFromView) {
      isPlaying = false;
      updatePlayPauseUI();
      resetPlayer();
    } else {
      clearTrackTransitionGuard();
      isPlaying = false;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState('none');
      renderQueue();
    }

    // 3. Persist finished track's listened state after next track play() has already been kicked off
    if (shouldMarkListened) {
      autoMarkTrackListened(finishedId);
    }
  }

  // Audio Lifecycle & MediaSession Sync Listeners (bound to BOTH slots with strict active-target guard)
  function bindAudioElementListeners(el) {
    if (!el) return;

    el.addEventListener('play', (e) => {
      if (e.target !== audio) return;
      isPlaying = true;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState('playing');
    });

    el.addEventListener('playing', (e) => {
      if (e.target !== audio) return;
      const targetRate = speeds[currentSpeedIdx] || 1.0;
      if (audio.playbackRate !== targetRate) {
        audio.defaultPlaybackRate = targetRate;
        audio.playbackRate = targetRate;
      }
      if (lastTrackWasBgAutoTransition && lastAutoTransitionPlayingAt === 0) {
        lastAutoTransitionPlayingAt = Date.now();
      }
      isPlaying = true;
      updatePlayPauseUI();
      clearStallRecoveryState();
      syncMediaSessionPlaybackState('playing');
      syncMediaSessionPositionState(true);
      logPlaybackEvent('playing');
      preloadStandbyNextTrack();
    });

    el.addEventListener('pause', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('pause');

      // During an intentional src swap, keep MediaSession 'playing' so Android doesn't drop AudioFocus
      if (isTransitioningTrack && !userPaused && !audio.ended) {
        return;
      }

      // One-shot guarded recovery if OS/browser briefly pauses right after a locked-screen auto-transition
      const withinPostTransitionWindow =
        (Number.isFinite(audio.currentTime) && audio.currentTime < 12) ||
        (lastAutoTransitionPlayingAt > 0 && Date.now() - lastAutoTransitionPlayingAt < POST_TRANSITION_PAUSE_WINDOW_MS);
      if (
        !userPaused &&
        !audio.ended &&
        lastTrackWasBgAutoTransition &&
        document.hidden &&
        withinPostTransitionWindow &&
        postTransitionPauseRetries < MAX_POST_TRANSITION_PAUSE_RETRIES &&
        currentTrackId &&
        audio.src
      ) {
        postTransitionPauseRetries += 1;
        const trackedId = currentTrackId;
        logPlaybackEvent('post_transition_pause_retry', { attempt: postTransitionPauseRetries });
        if (postTransitionPauseTimer) {
          clearTimeout(postTransitionPauseTimer);
        }
        postTransitionPauseTimer = setTimeout(() => {
          postTransitionPauseTimer = null;
          if (userPaused || audio.ended || currentTrackId !== trackedId || !audio.src) return;
          if (!audio.paused) return;
          safePlayAudio('post-transition-pause', {
            maxRetries: 2,
            retryDelayMs: 400,
            allowRetryOnNotAllowed: true,
          });
        }, 150);
        return;
      }

      isPlaying = false;
      updatePlayPauseUI();
      clearStallRecoveryState();
      if (!audio.ended) {
        syncMediaSessionPlaybackState('paused');
        syncMediaSessionPositionState(true);
      }
    });

    el.addEventListener('loadedmetadata', (e) => {
      if (e.target !== audio) return;
      const targetRate = speeds[currentSpeedIdx] || 1.0;
      if (audio.defaultPlaybackRate !== targetRate || audio.playbackRate !== targetRate) {
        audio.defaultPlaybackRate = targetRate;
        audio.playbackRate = targetRate;
      }
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        timeDuration.textContent = formatTime(audio.duration);
      }
      syncMediaSessionPositionState(true);
    });

    el.addEventListener('durationchange', (e) => {
      if (e.target !== audio) return;
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        timeDuration.textContent = formatTime(audio.duration);
      }
      syncMediaSessionPositionState(true);
    });

    el.addEventListener('ratechange', (e) => {
      if (e.target !== audio) return;
      syncMediaSessionPositionState(true);
    });

    el.addEventListener('seeked', (e) => {
      if (e.target !== audio) return;
      syncMediaSessionPositionState(true);
    });

    el.addEventListener('waiting', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('waiting');
      scheduleStallRecovery('waiting');
    });

    el.addEventListener('stalled', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('stalled');
      scheduleStallRecovery('stalled');
    });

    el.addEventListener('canplay', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('canplay');
      clearStallRecoveryState();
    });

    el.addEventListener('suspend', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('suspend');
    });

    el.addEventListener('abort', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('abort');
    });

    el.addEventListener('emptied', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('emptied');
    });

    // Progress Bar, Dual-Audio Overlap Switch & Throttled MediaSession Position Sync
    el.addEventListener('timeupdate', (e) => {
      if (e.target !== audio) return;
      if (!Number.isFinite(audio.duration) || audio.duration <= 0) return;

      if (isTransitioningTrack) {
        const clearThreshold = audio.duration < TRACK_TRANSITION_CLEAR_TIME_SEC
          ? audio.duration * 0.5
          : TRACK_TRANSITION_CLEAR_TIME_SEC;
        if (audio.currentTime >= clearThreshold) {
          clearTrackTransitionGuard();
        }
      }

      // Ensure standby slot holds the next playable track once current track is progressing
      if (!userPaused && !audio.paused && !dualSwitchInProgress) {
        const expectedNext = findNextPlayableTrack(currentIndex, currentTrackId);
        const expectedId = expectedNext ? expectedNext.id : null;
        if (expectedId !== standbyTrackId) {
          preloadStandbyNextTrack();
        }

        // Overlap switch right before track end so OS AudioSink never sees an empty gap
        if (
          !audio.ended &&
          expectedNext &&
          standbyTrackId === expectedNext.id &&
          standbyAudio &&
          standbyAudio.readyState >= 2 &&
          dualSwitchedFromTrackId !== currentTrackId &&
          audio.duration > 3 &&
          audio.duration - audio.currentTime <= DUAL_OVERLAP_LEAD_SEC
        ) {
          switchToStandbyTrack('overlap', audio.duration - audio.currentTime);
          return;
        }
      }

      const percent = (audio.currentTime / audio.duration) * 100;
      progressFill.style.width = `${percent}%`;
      timeCurrent.textContent = formatTime(audio.currentTime);
      syncMediaSessionPositionState(false);
    });

    el.addEventListener('error', (e) => {
      if (e.target !== audio) return;
      logPlaybackEvent('error', { errCode: audio.error ? audio.error.code : null });
      if (!userPaused && currentTrackId && audio.src && stallRecoveryCount < MAX_STALL_RECOVERIES_PER_TRACK) {
        scheduleStallRecovery('error');
      } else {
        clearTrackTransitionGuard();
        isPlaying = false;
        updatePlayPauseUI();
        syncMediaSessionPlaybackState(currentTrackId && audio.src ? 'paused' : 'none');
      }
    });

    el.addEventListener('ended', (e) => {
      if (e.target !== audio) return;
      if (dualSwitchInProgress) return;
      logPlaybackEvent('ended');
      clearStallRecoveryState();

      const finishedId = currentTrackId;
      const finishedItem =
        queue.find(it => it.id === finishedId) ||
        (currentTrackItem && currentTrackItem.id === finishedId ? currentTrackItem : null);
      const nextItem = findNextPlayableTrack(currentIndex, finishedId);

      // Fallback when background timeupdate throttling lets ended arrive first:
      // still swap to preloaded standby <audio> instead of mutating active src.
      if (
        nextItem &&
        standbyTrackId === nextItem.id &&
        standbyUrl &&
        standbyAudio &&
        standbyAudio.src
      ) {
        switchToStandbyTrack('ended', 0).then((switched) => {
          if (!switched && !userPaused && currentTrackId === finishedId) {
            advanceTrackLegacy(finishedId, finishedItem, nextItem);
          }
        });
        return;
      }

      advanceTrackLegacy(finishedId, finishedItem, nextItem);
    });
  }

  bindAudioElementListeners(audio);
  bindAudioElementListeners(standbyAudio);

  // Touch & Click Seeking on Giant Progress Bar
  progressWrap.addEventListener('click', (e) => {
    if (!Number.isFinite(audio.duration) || audio.duration <= 0) return;
    const rect = progressWrap.getBoundingClientRect();
    const ratio = Math.max(0, Math.min((e.clientX - rect.left) / rect.width, 1));
    audio.currentTime = ratio * audio.duration;
    syncMediaSessionPositionState(true);
  });

  // -------------------------------------------------------------
  // MediaSession API (Lock Screen & Bluetooth Headset Integration)
  // -------------------------------------------------------------
  function syncMediaSessionPlaybackState(state) {
    if (!('mediaSession' in navigator)) return;
    try {
      navigator.mediaSession.playbackState = state;
    } catch (err) {
      console.warn('[App] MediaSession playbackState update failed:', err);
    }
  }

  function syncMediaSessionPositionState(force = false) {
    if (!('mediaSession' in navigator) || typeof navigator.mediaSession.setPositionState !== 'function') return;
    const now = Date.now();
    if (!force && now - lastPositionStateSyncAt < MEDIA_SESSION_POS_THROTTLE_MS) return;

    const duration = audio.duration;
    const position = audio.currentTime;
    const playbackRate = audio.playbackRate || 1.0;

    if (!Number.isFinite(duration) || duration <= 0) return;
    if (!Number.isFinite(position) || position < 0) return;
    const safePosition = Math.min(position, duration);
    const safeRate = Number.isFinite(playbackRate) && playbackRate > 0 ? playbackRate : 1.0;

    try {
      navigator.mediaSession.setPositionState({
        duration,
        playbackRate: safeRate,
        position: safePosition,
      });
      lastPositionStateSyncAt = now;
    } catch (err) {
      console.warn('[App] MediaSession setPositionState failed:', err);
    }
  }

  function setMediaSessionActionHandlerSafe(action, handler) {
    if (!('mediaSession' in navigator) || typeof navigator.mediaSession.setActionHandler !== 'function') return;
    try {
      navigator.mediaSession.setActionHandler(action, handler);
    } catch (err) {
      console.warn(`[App] MediaSession action '${action}' unsupported:`, err);
    }
  }

  function setupMediaSessionHandlers() {
    if (!('mediaSession' in navigator) || mediaSessionHandlersBound) return;
    mediaSessionHandlersBound = true;

    setMediaSessionActionHandlerSafe('play', () => {
      if (currentIndex === -1 || !audio.src) {
        const firstReady = queue.findIndex(it => isItemPlayable(it));
        if (firstReady !== -1) {
          loadTrack(firstReady, true, { fromBackgroundTransition: document.hidden });
        }
        return;
      }
      userPaused = false;
      safePlayAudio('mediaSession:play', { maxRetries: 2, retryDelayMs: 400, allowRetryOnNotAllowed: true });
    });

    setMediaSessionActionHandlerSafe('pause', () => {
      userPaused = true;
      playAttemptSeq += 1;
      clearTrackTransitionGuard();
      clearStallRecoveryState();
      audio.pause();
      isPlaying = false;
      updatePlayPauseUI();
      syncMediaSessionPlaybackState('paused');
    });

    setMediaSessionActionHandlerSafe('seekbackward', (details) => {
      const offset = details && Number.isFinite(details.seekOffset) && details.seekOffset > 0 ? details.seekOffset : 10;
      seekRelative(-offset);
    });

    setMediaSessionActionHandlerSafe('seekforward', (details) => {
      const offset = details && Number.isFinite(details.seekOffset) && details.seekOffset > 0 ? details.seekOffset : 30;
      seekRelative(offset);
    });

    setMediaSessionActionHandlerSafe('previoustrack', () => {
      playPrev();
    });

    setMediaSessionActionHandlerSafe('nexttrack', () => {
      playNext();
    });

    setMediaSessionActionHandlerSafe('seekto', (details) => {
      if (!details || !Number.isFinite(details.seekTime)) return;
      if (!audio.src || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
      const targetTime = Math.max(0, Math.min(details.seekTime, audio.duration));
      if (details.fastSeek && typeof audio.fastSeek === 'function') {
        audio.fastSeek(targetTime);
      } else {
        audio.currentTime = targetTime;
      }
      syncMediaSessionPositionState(true);
    });
  }

  function updateMediaSession(item) {
    if (!('mediaSession' in navigator) || !item) return;

    try {
      navigator.mediaSession.metadata = new MediaMetadata({
        title: item.title,
        artist: 'Readout - Runner Audio',
        album: 'Readout Daily Queue',
        artwork: [
          { src: '/static/icons/icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: '/static/icons/icon-512.png', sizes: '512x512', type: 'image/png' },
        ],
      });
    } catch (err) {
      console.warn('[App] MediaSession metadata update failed:', err);
    }

    setupMediaSessionHandlers();
    syncMediaSessionPositionState(true);
  }

  // -------------------------------------------------------------
  // Queue Rendering
  // -------------------------------------------------------------
  function renderQueue() {
    queueCounter.textContent = `${queue.length} 件`;

    if (queue.length === 0) {
      if (queueFilter === 'listened') {
        queueList.innerHTML = `
          <div class="queue-empty">
            <p class="queue-empty-title">既読アイテムはまだありません</p>
            <p>聴き終えた記事を「既読」にするとここに一覧表示されます（Matrix Note への送信や振り返りが可能です）。</p>
          </div>
        `;
      } else {
        queueList.innerHTML = `
          <div class="queue-empty">
            <p class="queue-empty-title">未読キューは空です</p>
            <p>「${RO_ICONS.download} 追加」タブからURLやPDFを登録するか、Curator から追加してください。</p>
          </div>
        `;
      }
      return;
    }

    queueList.innerHTML = '';
    queue.forEach((item, index) => {
      const card = document.createElement('div');
      const isCurrent = item.id === currentTrackId;
      const isProcessing = item.status === 'processing' || item.status === 'pending';
      const isListened = item.status === 'listened';
      const isAudioDeleted = !!(item.audio_deleted || item.has_audio === false);
      const canPlay = isItemPlayable(item);
      const isCached = !isAudioDeleted && item.audio_filename && cachedAudioUrls.has(`/audio/${item.audio_filename}`);

      let cardClass = 'queue-card';
      if (isCurrent) cardClass += ' active-item reticle';
      if (isProcessing) cardClass += ' processing-item';
      if (isListened) cardClass += ' listened-item';
      if (isAudioDeleted) cardClass += ' audio-deleted-item';
      card.className = cardClass;

      // Status Badge
      let statusBadgeHtml = '';
      if (item.status === 'pending') {
        statusBadgeHtml = `<span class="badge-status processing">待機中</span>`;
      } else if (item.status === 'processing') {
        statusBadgeHtml = `<span class="badge-status processing">生成中...</span>`;
      } else if (item.status === 'failed') {
        statusBadgeHtml = `<span class="badge-status failed">生成失敗</span>`;
      } else if (isListened && isAudioDeleted) {
        statusBadgeHtml = `<span class="badge-audio-deleted">音声削除済み（テキスト保持）</span>`;
      }

      // Multi-page Badge
      let pageBadgeHtml = '';
      if (item.page_count && item.page_count > 1) {
        pageBadgeHtml = `<span class="badge-status badge-multipage">全${item.page_count}ページ結合</span>`;
      }

      // PDF Badge
      let pdfBadgeHtml = '';
      const isPdfItem = item.item_type === 'pdf' || (item.url && item.url.startsWith('upload:')) || (item.url && item.url.toLowerCase().endsWith('.pdf'));
      if (isPdfItem) {
        pdfBadgeHtml = `<span class="badge-status badge-pdf">${RO_ICONS.file} PDF</span>`;
      }

      // Offline Badge
      let offlineBadgeHtml = '';
      if (isCached) {
        offlineBadgeHtml = `<span class="badge-offline">${RO_ICONS.bolt} オフライン済</span>`;
      }

      // TTS Engine Badge
      const engineBadgeHtml = renderEngineBadge(item.tts_engine);

      // Duration Badge
      let durationHtml = '';
      if (!isAudioDeleted && item.audio_duration_sec > 0) {
        durationHtml = `<span class="badge-duration">${formatTime(item.audio_duration_sec)}</span>`;
      }

      // Summary & Source Link
      const summaryHtml = item.summary
        ? `<p class="card-summary">${escapeHtml(item.summary)}</p>`
        : '';
      const hasHttpUrl = item.url && (item.url.startsWith('http://') || item.url.startsWith('https://'));
      const sourceRowHtml = hasHttpUrl
        ? `<div class="card-source-row">
             <a href="${escapeHtml(item.url)}" target="_blank" rel="noopener" class="card-source-link" title="${escapeHtml(item.url)}">${RO_ICONS.link} ${escapeHtml(item.source_name || item.url)}</a>
           </div>`
        : '';

      // Matrix Note Button
      const isSentMatrix = !!item.sent_to_matrix_note;
      const matrixBtnHtml = isSentMatrix
        ? `<button class="btn-card-action btn-matrix-note sent" data-action="matrix" title="Matrix Note へ送信済み">${RO_ICONS.check} Matrix済</button>`
        : `<button class="btn-card-action btn-matrix-note" data-action="matrix" title="Matrix Note へメモ送信">${RO_ICONS.note} Matrix Note</button>`;

      // Status toggle button (Listened / Unread)
      let statusToggleBtnHtml = '';
      if (isListened) {
        if (!isAudioDeleted) {
          statusToggleBtnHtml = `
            <button class="btn-card-action btn-unread" data-action="unread" title="未読キューへ戻す">
              ${RO_ICONS.undo} 未読に戻す
            </button>
          `;
        }
      } else {
        statusToggleBtnHtml = `
          <button class="btn-card-action btn-listened" data-action="listened" title="聴き終わった（既読一覧へ移動）">
            ${RO_ICONS.check}
            既読
          </button>
        `;
      }

      card.innerHTML = `
        <div class="card-top">
          <h3 class="card-title">${escapeHtml(item.title)}</h3>
          <div class="card-meta">
            ${statusBadgeHtml}
            ${pdfBadgeHtml}
            ${pageBadgeHtml}
            ${engineBadgeHtml}
            ${offlineBadgeHtml}
            ${durationHtml}
          </div>
        </div>
        ${summaryHtml}
        ${sourceRowHtml}
        <div class="card-actions">
          ${matrixBtnHtml}
          ${statusToggleBtnHtml}
          <button class="btn-card-action btn-delete" data-action="delete" title="削除">
            ${RO_ICONS.trash}
            削除
          </button>
        </div>
      `;

      // Click card to play (if playable)
      card.addEventListener('click', (e) => {
        if (e.target.closest('.card-actions') || e.target.closest('a')) return;
        if (canPlay) {
          loadTrack(index, true);
        } else if (isAudioDeleted) {
          showToast('音声ファイルは削除済みです（テキスト・出典情報は保持されています）');
        } else if (isProcessing) {
          showToast('現在GeminiとTTSで音声を生成中です。少々お待ちください。');
        } else if (item.status === 'failed') {
          showToast(`生成エラー: ${item.error_message || '不明なエラー'}`);
        }
      });

      // Actions
      const btnMatrix = card.querySelector('[data-action="matrix"]');
      if (btnMatrix) {
        btnMatrix.addEventListener('click', (e) => {
          e.stopPropagation();
          sendQueueItemToMatrixNote(item, btnMatrix);
        });
      }

      const btnListened = card.querySelector('[data-action="listened"]');
      if (btnListened) {
        btnListened.addEventListener('click', (e) => {
          e.stopPropagation();
          markListened(item.id);
        });
      }

      const btnUnread = card.querySelector('[data-action="unread"]');
      if (btnUnread) {
        btnUnread.addEventListener('click', (e) => {
          e.stopPropagation();
          markUnread(item.id);
        });
      }

      const btnDelete = card.querySelector('[data-action="delete"]');
      btnDelete.addEventListener('click', (e) => {
        e.stopPropagation();
        deleteItem(item.id);
      });

      queueList.appendChild(card);
    });
  }

  // -------------------------------------------------------------
  // Controls Event Listeners
  // -------------------------------------------------------------
  btnPlayPause.addEventListener('click', togglePlayPause);
  btnSeekBack.addEventListener('click', () => seekRelative(-10));
  btnSeekForward.addEventListener('click', () => seekRelative(30));
  btnPrev.addEventListener('click', playPrev);
  btnNext.addEventListener('click', playNext);
  btnSpeed.addEventListener('click', cycleSpeed);

  btnAddUrl.addEventListener('click', () => {
    const url = urlInput.value.trim();
    if (url) {
      addUrl(url);
    } else {
      showToast('URLを入力してください');
    }
  });

  urlInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      const url = urlInput.value.trim();
      if (url) addUrl(url);
    }
  });

  btnRss.addEventListener('click', () => {
    const rssUrl = `${window.location.origin}/feed.xml`;
    if (navigator.clipboard) {
      navigator.clipboard.writeText(rssUrl).then(() => {
        showToast('RSS URLをコピーしました！Pocket Castsで登録できます');
      }).catch(() => {
        prompt('Pocket Casts 購読用 URL:', rssUrl);
      });
    } else {
      prompt('Pocket Casts 購読用 URL:', rssUrl);
    }
  });

  // -------------------------------------------------------------
  // Bookmarklet Modal & Code Generator
  // -------------------------------------------------------------
  function getBookmarkletCode() {
    const origin = (window.location.origin && window.location.origin !== 'null' && !window.location.origin.includes('file:')) 
      ? window.location.origin 
      : 'https://readout.nocial.jp';
    return `javascript:(function(){const u=encodeURIComponent(location.href);const t=encodeURIComponent(document.title);const w=window.open('${origin}/api/bookmarklet?url='+u+'&title='+t,'readout_popup','width=400,height=260,menubar=no,toolbar=no,location=no,status=no');if(w){w.focus();}})();`;
  }

  function setupBookmarklet() {
    const code = getBookmarkletCode();
    if (bookmarkletLink) {
      bookmarkletLink.setAttribute('href', code);
    }
    if (bookmarkletCodeInput) {
      bookmarkletCodeInput.value = code;
    }
  }

  function openBookmarkletModal() {
    setupBookmarklet();
    if (modalBookmarklet) {
      modalBookmarklet.style.display = 'flex';
    }
  }

  function closeBookmarkletModal() {
    if (modalBookmarklet) {
      modalBookmarklet.style.display = 'none';
    }
  }

  if (btnBookmarklet) {
    btnBookmarklet.addEventListener('click', openBookmarkletModal);
  }
  if (btnBookmarkletTip) {
    btnBookmarkletTip.addEventListener('click', openBookmarkletModal);
  }
  if (modalClose) {
    modalClose.addEventListener('click', closeBookmarkletModal);
  }
  if (modalBookmarklet) {
    modalBookmarklet.addEventListener('click', (e) => {
      if (e.target === modalBookmarklet) {
        closeBookmarkletModal();
      }
    });
  }
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && modalBookmarklet && modalBookmarklet.style.display !== 'none') {
      closeBookmarkletModal();
    }
  });

  if (bookmarkletLink) {
    bookmarkletLink.addEventListener('click', (e) => {
      e.preventDefault();
      showToast('このボタンをブラウザのブックマークバーにドラッグ＆ドロップしてください！');
    });
  }

  if (btnCopyBookmarklet && bookmarkletCodeInput) {
    btnCopyBookmarklet.addEventListener('click', () => {
      const code = bookmarkletCodeInput.value || getBookmarkletCode();
      if (navigator.clipboard) {
        navigator.clipboard.writeText(code).then(() => {
          showToast('ブックマークレットコードをコピーしました！');
        }).catch(() => {
          bookmarkletCodeInput.select();
          document.execCommand('copy');
          showToast('コードをコピーしました');
        });
      } else {
        bookmarkletCodeInput.select();
        document.execCommand('copy');
        showToast('コードをコピーしました');
      }
    });
  }

  // -------------------------------------------------------------
  // PDF Dropzone & Upload Setup
  // -------------------------------------------------------------
  function setupPdfUpload() {
    if (!pdfDropzone || !pdfFileInput) return;

    if (pdfUploadTrigger) {
      pdfUploadTrigger.addEventListener('click', (e) => {
        if (e.target !== btnPdfBrowse) {
          pdfFileInput.click();
        }
      });
    }

    if (btnPdfBrowse) {
      btnPdfBrowse.addEventListener('click', (e) => {
        e.stopPropagation();
        pdfFileInput.click();
      });
    }

    pdfFileInput.addEventListener('change', (e) => {
      if (e.target.files && e.target.files[0]) {
        handlePdfUpload(e.target.files[0]);
      }
    });

    // Drag & Drop
    ['dragenter', 'dragover'].forEach(eventName => {
      pdfDropzone.addEventListener(eventName, (e) => {
        e.preventDefault();
        e.stopPropagation();
        pdfDropzone.classList.add('dragover');
      }, false);
    });

    ['dragleave', 'drop'].forEach(eventName => {
      pdfDropzone.addEventListener(eventName, (e) => {
        e.preventDefault();
        e.stopPropagation();
        pdfDropzone.classList.remove('dragover');
      }, false);
    });

    pdfDropzone.addEventListener('drop', (e) => {
      const dt = e.dataTransfer;
      if (dt && dt.files && dt.files[0]) {
        handlePdfUpload(dt.files[0]);
      }
    });
  }

  // -------------------------------------------------------------
  // Personal Knowledge Curator UI & API
  // -------------------------------------------------------------
  const CURATOR_RATINGS = [
    { val: 5, label: '非常に面白かった' },
    { val: 4, label: '面白かった' },
    { val: 3, label: '普通' },
    { val: 2, label: 'あまり面白くなかった' },
    { val: 1, label: '既に知っていた' },
  ];
  const CURATOR_REASON_CHIPS = [
    '視点が新鮮',
    '根拠が強い',
    '実務に効く',
    '既知だった',
    '抽象的すぎ',
  ];
  const AXIS_LABELS = {
    question_depth: '問いの深さ',
    explanatory_power: '説明力',
    evidence_quality: '根拠の質',
    originality: '独自性',
    long_term_value: '長期的価値',
    curiosity: '好奇心',
    audio_suitability: '音声適性',
  };

  function switchCuratorSubTab(sub) {
    curatorSubTab = sub;
    if (subtabDaily) subtabDaily.classList.toggle('active', sub === 'daily');
    if (subtabLog) subtabLog.classList.toggle('active', sub === 'log');
    if (curatorDailyView) curatorDailyView.style.display = sub === 'daily' ? 'block' : 'none';
    if (curatorLogView) curatorLogView.style.display = sub === 'log' ? 'block' : 'none';
  }

  if (subtabDaily) subtabDaily.addEventListener('click', () => switchCuratorSubTab('daily'));
  if (subtabLog) subtabLog.addEventListener('click', () => switchCuratorSubTab('log'));

  if (curatorDateSelect) {
    curatorDateSelect.addEventListener('change', () => {
      curatorSelectedDate = curatorDateSelect.value;
      fetchCuratorDaily(curatorSelectedDate);
    });
  }

  function formatCuratorDateLabel(dateKey) {
    if (!dateKey) return '';
    const m = String(dateKey).match(/^(\d{4}-\d{2}-\d{2})_set(\d+)$/);
    if (m) {
      return `${m[1]}（追加 #${m[2]}）`;
    }
    return dateKey;
  }

  if (btnCuratorRun) {
    btnCuratorRun.addEventListener('click', async () => {
      try {
        btnCuratorRun.disabled = true;
        const res = await fetch('/api/curator/run', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ synthesize_audio: true, append_set: true }),
        });
        const data = await res.json();
        if (data.started && data.date) {
          curatorPendingRunDate = data.date;
          renderCuratorStatusBanner({
            running: true,
            date: data.date,
            message: data.message || `${formatCuratorDateLabel(data.date)} を生成中...`,
            progress: 5,
          });
        }
        showToast(data.message || 'キュレーションを開始しました');
        await fetchCuratorStatus();
      } catch (err) {
        showToast(`実行エラー: ${err.message}`);
        btnCuratorRun.disabled = false;
      }
    });
  }

  function renderCuratorStatusBanner(status) {
    if (!curatorStatusBanner || !status) return;
    if (status.running) {
      curatorStatusBanner.style.display = 'flex';
      if (curatorStatusMsg) curatorStatusMsg.textContent = status.message || 'キュレーション実行中...';
      if (curatorStatusPct) curatorStatusPct.textContent = `${status.progress || 0}%`;
      if (curatorProgressBar) curatorProgressBar.style.width = `${status.progress || 0}%`;
      if (btnCuratorRun) btnCuratorRun.disabled = true;
    } else {
      curatorStatusBanner.style.display = 'none';
      if (btnCuratorRun) btnCuratorRun.disabled = false;
    }
  }

  async function fetchCuratorStatus() {
    try {
      const res = await fetch('/api/curator/status');
      if (!res.ok) return;
      const prevRunning = curatorStatus && curatorStatus.running;
      const prevReady = curatorStatus ? curatorStatus.parts_ready : 0;
      const prevPhase = curatorStatus ? curatorStatus.phase : '';
      curatorStatus = await res.json();
      if (curatorStatus.running && curatorStatus.date) {
        curatorPendingRunDate = curatorStatus.date;
      }
      renderCuratorStatusBanner(curatorStatus);
      // Refresh daily selection incrementally whenever scripts are persisted, a new part finishes audio, or run completes
      const justCompleted = prevRunning && !curatorStatus.running;
      const newPartReady = curatorStatus.running && curatorStatus.parts_ready !== prevReady;
      const enteredSynth = curatorStatus.running && prevPhase !== 'synthesizing' && curatorStatus.phase === 'synthesizing';
      if (newPartReady || enteredSynth || justCompleted) {
        const targetDate = curatorPendingRunDate || curatorStatus.date || curatorSelectedDate || '';
        await fetchCuratorDaily(targetDate);
        if (justCompleted) {
          curatorPendingRunDate = '';
        }
      }
    } catch (e) {
      console.warn('Curator status fetch error:', e);
    }
  }

  async function fetchCuratorDaily(dateStr = '') {
    try {
      const qs = dateStr ? `?date=${encodeURIComponent(dateStr)}` : '';
      const res = await fetch(`/api/curator/daily${qs}`);
      if (!res.ok) throw new Error('Failed to load curator daily');
      const data = await res.json();
      curatorDates = data.dates || [];
      curatorSelectedDate = data.date || '';
      curatorDaily = data.daily || null;
      curatorResearchLog = data.research_log || null;
      curatorStatus = data.status || null;

      renderCuratorDateSelect();
      renderCuratorStatusBanner(curatorStatus);
      renderCuratorDaily();
      renderCuratorResearchLog();
    } catch (err) {
      console.warn('Curator daily fetch error:', err);
    }
  }

  function renderCuratorDateSelect() {
    if (!curatorDateSelect) return;
    if (curatorDates.length === 0) {
      curatorDateSelect.innerHTML = '<option value="">データなし</option>';
      return;
    }
    curatorDateSelect.innerHTML = curatorDates
      .map((d) => `<option value="${escapeHtml(d)}" ${d === curatorSelectedDate ? 'selected' : ''}>${escapeHtml(formatCuratorDateLabel(d))}</option>`)
      .join('');
  }

  function getCuratorBadgeLabel(part) {
    const pType = part.part_type || 'core';
    if (pType === 'scifi') {
      return part.part_label || 'Sci-Fi Interfaces';
    }
    const baseLabels = {
      core: 'Core',
      discovery: 'Discovery',
      wildcard: 'Wild Card',
      connections: 'Connections (Archive)',
    };
    const base = baseLabels[pType] || pType;
    const pid = part.part_id || '';
    const m = pid.match(/_(\d+)$/);
    return m ? `${base} #${m[1]}` : base;
  }

  function renderCuratorDaily() {
    if (!curatorDailyList) return;
    if (!curatorDaily || !Array.isArray(curatorDaily.parts) || curatorDaily.parts.length === 0) {
      curatorDailyList.innerHTML = `
        <div class="queue-empty">
          <p class="queue-empty-title">キュレーション結果がありません</p>
          <p>「${RO_ICONS.bolt} もう1セット追加」を押すか、毎日 03:00 の自動生成をお待ちください。</p>
        </div>
      `;
      return;
    }

    curatorDailyList.innerHTML = '';

    // Compact daily lineup summary bar (supports 9-part, 6-part, and legacy 3-part JSON)
    const parts = curatorDaily.parts;
    const totalCount = parts.length;
    const readyCount = parts.filter((p) => p.audio_status === 'ready').length;
    const coreCount = parts.filter((p) => p.part_type === 'core').length;
    const discCount = parts.filter((p) => p.part_type === 'discovery').length;
    const wcCount = parts.filter((p) => p.part_type === 'wildcard').length;
    const scifiCount = parts.filter((p) => p.part_type === 'scifi').length;
    const summaryBar = document.createElement('div');
    summaryBar.className = 'curator-lineup-summary';
    summaryBar.innerHTML = `
      <span class="curator-lineup-count">${RO_ICONS.list} ${totalCount} 本選出（音声準備完了 ${readyCount}/${totalCount}）</span>
      <div class="curator-lineup-pills">
        ${coreCount > 0 ? `<span class="curator-lineup-pill core">Core ×${coreCount}</span>` : ''}
        ${discCount > 0 ? `<span class="curator-lineup-pill discovery">Discovery ×${discCount}</span>` : ''}
        ${wcCount > 0 ? `<span class="curator-lineup-pill wildcard">Wild Card ×${wcCount}</span>` : ''}
        ${scifiCount > 0 ? `<span class="curator-lineup-pill scifi">Sci-Fi ×${scifiCount}</span>` : ''}
      </div>
    `;
    curatorDailyList.appendChild(summaryBar);

    if (curatorDaily.shortfall_warning) {
      const warn = document.createElement('div');
      warn.className = 'curator-status-banner curator-warning-banner';
      warn.innerHTML = `<span class="curator-warning-text">${RO_ICONS.alert} ${escapeHtml(curatorDaily.shortfall_warning)}</span>`;
      curatorDailyList.appendChild(warn);
    }

    parts.forEach((part) => {
      const card = document.createElement('article');
      const pType = part.part_type || 'core';
      card.className = 'curator-card';
      card.dataset.partType = pType;
      const badgeText = getCuratorBadgeLabel(part);

      // Audio status pill
      const aStatus = part.audio_status || 'pending';
      let audioBadgeHtml = `<span class="curator-audio-status pending">${RO_ICONS.clock} 待機中</span>`;
      if (aStatus === 'ready') {
        const durText = part.audio_duration_sec ? ` (${formatTime(part.audio_duration_sec)})` : '';
        audioBadgeHtml = `<span class="curator-audio-status ready">${RO_ICONS.headphones} 準備完了${durText}</span>`;
      } else if (aStatus === 'synthesizing') {
        audioBadgeHtml = `<span class="curator-audio-status synthesizing">${RO_ICONS.clock} 合成中...</span>`;
      } else if (aStatus === 'failed') {
        audioBadgeHtml = `<span class="curator-audio-status failed">${RO_ICONS.alert} 合成失敗</span>`;
      } else if (aStatus === 'expired') {
        audioBadgeHtml = `<span class="curator-audio-status expired">期限切れ(再合成可)</span>`;
      }

      const engineBadgeHtml = renderEngineBadge(part.tts_engine);
      const estHtml = `<span class="badge-duration">約${part.estimated_minutes || '?'}分</span>`;

      // Source metadata
      const src = part.source || {};
      const accessLabel =
        src.access_type === 'free_full_text'
          ? '無料全文検証済'
          : src.access_type === 'open_abstract'
          ? '公開研究概要'
          : src.access_type === 'synthesis'
          ? '横断統合'
          : '検証済';

      const sourceHtml = `
        <div class="curator-source-meta">
          <span class="curator-free-badge">✓ ${escapeHtml(accessLabel)}</span>
          <span class="curator-meta-item">${RO_ICONS.news} ${escapeHtml(src.source_name || '不明')}</span>
          ${src.author && src.author !== '記載なし' ? `<span class="curator-meta-item">${RO_ICONS.pen} ${escapeHtml(src.author)}</span>` : ''}
          ${src.published_at && src.published_at !== '記載なし' ? `<span class="curator-meta-item">${RO_ICONS.calendar} ${escapeHtml(src.published_at)}</span>` : ''}
          ${src.url ? `<a href="${escapeHtml(src.url)}" target="_blank" rel="noopener" class="curator-source-link">${RO_ICONS.link} 原文を開く</a>` : ''}
        </div>
      `;

      // 7-axis score box (if present)
      let scoresHtml = '';
      if (part.scores && Object.keys(part.scores).length > 0) {
        const axesPills = Object.keys(AXIS_LABELS)
          .map((k) => {
            const v = part.scores[k] !== undefined ? Number(part.scores[k]).toFixed(1) : '-';
            return `<div class="curator-axis-pill"><span>${AXIS_LABELS[k]}</span><strong>${v}</strong></div>`;
          })
          .join('');
        scoresHtml = `
          <div class="curator-scores-box">
            <div class="curator-score-headline">
              <span>7軸加重スコア: ${part.weighted_score !== null ? Number(part.weighted_score).toFixed(2) : '-'} / 5.00</span>
              <span class="curator-score-sub">適合 ${part.interest_fit ?? '-'} / 新規 ${part.novelty ?? '-'}</span>
            </div>
            <div class="curator-axes-grid">${axesPills}</div>
          </div>
        `;
      }

      // Enqueue button
      const isEnqueued = !!part.enqueued;
      const enqueueBtnLabel = isEnqueued
        ? '✓ キュー追加済（再追加可）'
        : aStatus === 'ready'
        ? '＋ キューへ追加（即再生）'
        : '＋ キューへ追加（音声生成）';

      // Feedback initial state
      const existingFb = part.feedback || {};
      const selectedRating = existingFb.rating || 0;
      const selectedReasons = new Set(existingFb.reasons || []);
      const existingMemo = existingFb.memo || '';

      const ratingBtnsHtml = CURATOR_RATINGS.map(
        (r) =>
          `<button type="button" class="curator-rating-btn ${selectedRating === r.val ? 'selected' : ''}" data-rating="${r.val}">${escapeHtml(r.label)}</button>`
      ).join('');

      const reasonChipsHtml = CURATOR_REASON_CHIPS.map(
        (chip) =>
          `<button type="button" class="curator-reason-chip ${selectedReasons.has(chip) ? 'selected' : ''}" data-reason="${escapeHtml(chip)}">${escapeHtml(chip)}</button>`
      ).join('');

      card.innerHTML = `
        <div class="curator-card-head">
          <span class="curator-part-badge ${escapeHtml(pType)}">${escapeHtml(badgeText)}</span>
          <div class="curator-audio-badges">
            ${engineBadgeHtml}
            ${estHtml}
            ${audioBadgeHtml}
          </div>
        </div>
        <h3 class="curator-title">${escapeHtml(part.title)}</h3>
        <div class="curator-why">${escapeHtml(part.why_selected || '')}</div>
        ${sourceHtml}
        ${scoresHtml}
        <div class="curator-action-row">
          <button type="button" class="btn-curator-enqueue ${isEnqueued ? 'enqueued' : ''}" data-action="enqueue">
            ${enqueueBtnLabel}
          </button>
          <button type="button" class="btn-curator-matrix ${part.sent_to_matrix_note ? 'sent' : ''}" data-action="curator-matrix">
            ${part.sent_to_matrix_note ? `${RO_ICONS.check} Matrix済` : `${RO_ICONS.note} Matrix Note`}
          </button>
        </div>
        <div class="curator-feedback-box">
          <div class="curator-fb-title">${RO_ICONS.note} フィードバック（Core 推薦の学習に反映 / Wild Card には非適用）</div>
          <div class="curator-rating-row">${ratingBtnsHtml}</div>
          <div class="curator-reason-row">${reasonChipsHtml}</div>
          <div class="curator-memo-row">
            <input type="text" class="curator-memo-input" placeholder="任意メモ（例：次回この視点を深掘りしたい）" value="${escapeHtml(existingMemo)}">
            <button type="button" class="btn-curator-fb-save">保存</button>
          </div>
        </div>
      `;

      // Wire enqueue button
      const enqueueBtn = card.querySelector('[data-action="enqueue"]');
      enqueueBtn.addEventListener('click', async () => {
        enqueueBtn.disabled = true;
        enqueueBtn.innerHTML = `${RO_ICONS.clock} キューに追加中...`;
        try {
          const res = await fetch('/api/curator/enqueue', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ date: curatorDaily.date, part_id: part.part_id }),
          });
          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || 'キュー追加に失敗しました');
          }
          const data = await res.json();
          part.enqueued = true;
          enqueueBtn.classList.add('enqueued');
          enqueueBtn.textContent = '✓ キュー追加済（再追加可）';
          showToast(
            data.instant_ready
              ? '🎧 事前音声化済みMP3を即座にキューへ追加しました！（待ち時間0秒）'
              : '⏳ キューに追加しました。バックグラウンドで音声合成します。'
          );
          await fetchQueue();
        } catch (err) {
          showToast(`エラー: ${err.message}`);
          enqueueBtn.textContent = enqueueBtnLabel;
        } finally {
          enqueueBtn.disabled = false;
        }
      });

      // Wire curator Matrix Note button
      const curatorMatrixBtn = card.querySelector('[data-action="curator-matrix"]');
      if (curatorMatrixBtn) {
        curatorMatrixBtn.addEventListener('click', async () => {
          if (part.sent_to_matrix_note) {
            showToast('すでに Matrix Note へ送信済みです');
            return;
          }
          curatorMatrixBtn.disabled = true;
          curatorMatrixBtn.innerHTML = `${RO_ICONS.clock} 送信中...`;
          try {
            const res = await fetch('/api/curator/send-to-matrix-note', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ date: curatorDaily.date, part_id: part.part_id, force: false }),
            });
            if (!res.ok) {
              const err = await res.json().catch(() => ({}));
              throw new Error(err.detail || 'Matrix Note 送信に失敗しました');
            }
            const data = await res.json();
            part.sent_to_matrix_note = true;
            part.matrix_note_id = data.note_id || part.matrix_note_id;
            curatorMatrixBtn.classList.add('sent');
            curatorMatrixBtn.innerHTML = `${RO_ICONS.check} Matrix済`;
            showToast(data.already_sent ? 'すでに Matrix Note へ送信済みです' : '📝 Matrix Note へメモを送信しました！');
          } catch (err) {
            showToast(`エラー: ${err.message}`);
            curatorMatrixBtn.disabled = false;
            curatorMatrixBtn.innerHTML = `${RO_ICONS.note} Matrix Note`;
          }
        });
      }

      // Wire feedback controls
      let currentRating = selectedRating;
      const activeReasons = new Set(selectedReasons);
      const ratingBtns = card.querySelectorAll('.curator-rating-btn');
      ratingBtns.forEach((btn) => {
        btn.addEventListener('click', () => {
          currentRating = Number(btn.dataset.rating);
          ratingBtns.forEach((b) => b.classList.toggle('selected', Number(b.dataset.rating) === currentRating));
        });
      });

      const reasonBtns = card.querySelectorAll('.curator-reason-chip');
      reasonBtns.forEach((btn) => {
        btn.addEventListener('click', () => {
          const r = btn.dataset.reason;
          if (activeReasons.has(r)) {
            activeReasons.delete(r);
            btn.classList.remove('selected');
          } else {
            activeReasons.add(r);
            btn.classList.add('selected');
          }
        });
      });

      const memoInput = card.querySelector('.curator-memo-input');
      const saveFbBtn = card.querySelector('.btn-curator-fb-save');
      saveFbBtn.addEventListener('click', async () => {
        if (!currentRating) {
          showToast('先に5段階評価を選択してください');
          return;
        }
        saveFbBtn.disabled = true;
        try {
          const res = await fetch('/api/curator/feedback', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              date: curatorDaily.date,
              part_id: part.part_id,
              rating: currentRating,
              reasons: Array.from(activeReasons),
              memo: memoInput.value.trim(),
            }),
          });
          if (!res.ok) throw new Error('フィードバック保存に失敗しました');
          showToast('✓ フィードバックを保存し、Core学習プロファイルを更新しました');
        } catch (err) {
          showToast(`エラー: ${err.message}`);
        } finally {
          saveFbBtn.disabled = false;
        }
      });

      curatorDailyList.appendChild(card);
    });
  }

  function renderCuratorResearchLog() {
    if (!curatorLogSummary || !curatorLogList) return;
    if (!curatorResearchLog) {
      curatorLogSummary.innerHTML = '<p style="color:var(--text-muted);">Research Log はまだありません。</p>';
      curatorLogList.innerHTML = '';
      return;
    }

    const stats = curatorResearchLog.stats || {};
    const newSources = curatorResearchLog.new_sources_discovered || [];
    const nextQs = curatorResearchLog.next_research_questions || [];

    curatorLogSummary.innerHTML = `
      <div class="log-stats-row">
        <span class="log-stat-pill">収集: <strong>${stats.raw_collected ?? 0}</strong></span>
        <span class="log-stat-pill">検証通過: <strong>${stats.verified_count ?? 0}</strong></span>
        <span class="log-stat-pill">除外: <strong>${stats.rejected_count ?? 0}</strong></span>
      </div>
      ${
        newSources.length > 0
          ? `<div>
               <div class="log-subblock-title">${RO_ICONS.globe} 新規発見ソース</div>
               <ul class="log-bullet-list">${newSources.map((s) => `<li>${escapeHtml(s)}</li>`).join('')}</ul>
             </div>`
          : ''
      }
      ${
        nextQs.length > 0
          ? `<div>
               <div class="log-subblock-title">${RO_ICONS.bulb} 次回調査したい問い</div>
               <ul class="log-bullet-list">${nextQs.map((q) => `<li>${escapeHtml(q)}</li>`).join('')}</ul>
             </div>`
          : ''
      }
    `;

    const cands = curatorResearchLog.candidates || [];
    curatorLogList.innerHTML = '';
    cands.forEach((c) => {
      const card = document.createElement('div');
      card.className = 'log-candidate-card';
      const st = c.status || 'rejected';
      let badgeCls = 'rejected';
      let badgeLabel = '除外';
      if (st.startsWith('selected:')) {
        badgeCls = 'selected';
        const slotRaw = st.split(':')[1] || '';
        const formattedSlot = slotRaw
          .replace(/^scifi_new$/, 'Sci-Fi Interfaces (新着)')
          .replace(/^scifi_archive$/, 'Sci-Fi Interfaces (アーカイブ)')
          .replace(/^wildcard/, 'wild card')
          .replace(/_(\d+)$/, ' #$1')
          .toUpperCase();
        badgeLabel = `採用: ${formattedSlot}`;
      } else if (st === 'not_selected') {
        badgeCls = 'not_selected';
        badgeLabel = `候補（スコア ${c.weighted_score ?? '-'}）`;
      }

      const canPick = !st.startsWith('selected:') && c.url && c.url.startsWith('http');
      card.innerHTML = `
        <div class="log-candidate-top">
          <span class="log-status-badge ${badgeCls}">${escapeHtml(badgeLabel)}</span>
          <span class="log-cand-source">${escapeHtml(c.source_name || '')}</span>
        </div>
        <div class="log-cand-title">${escapeHtml(c.title || '無題')}</div>
        <div class="log-cand-reason">${escapeHtml(c.reason || '')}</div>
        <div class="log-cand-actions">
          ${c.url ? `<a href="${escapeHtml(c.url)}" target="_blank" rel="noopener" class="curator-source-link">${RO_ICONS.link} 元記事</a>` : '<span></span>'}
          ${canPick ? `<button type="button" class="btn-pick-candidate">＋ 自分で聴く</button>` : ''}
        </div>
      `;

      const pickBtn = card.querySelector('.btn-pick-candidate');
      if (pickBtn) {
        pickBtn.addEventListener('click', async () => {
          pickBtn.disabled = true;
          pickBtn.innerHTML = `${RO_ICONS.clock} 投入中...`;
          try {
            const res = await fetch('/api/curator/pick-candidate', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ url: c.url, title: c.title, date: curatorSelectedDate }),
            });
            if (!res.ok) throw new Error('投入に失敗しました');
            pickBtn.textContent = '✓ キュー投入済';
            showToast('🎧 再生キューに投入しました（音声化を開始します）');
            await fetchQueue();
          } catch (err) {
            showToast(`エラー: ${err.message}`);
            pickBtn.disabled = false;
            pickBtn.textContent = '＋ 自分で聴く';
          }
        });
      }

      curatorLogList.appendChild(card);
    });
  }

  // -------------------------------------------------------------
  // Daily Radar UI & API
  // -------------------------------------------------------------
  function formatSourceTypeLabel(srcType) {
    if (srcType === 'specialist_rss') return 'RSS';
    if (srcType === 'google_news_rss') return 'GNews';
    if (srcType === 'tavily') return 'Tavily';
    if (srcType === 'archive') return 'Archive';
    return srcType || '';
  }

  function renderRadarStatusBanner(status) {
    if (!radarStatusBanner || !status) return;
    if (status.running) {
      radarStatusBanner.style.display = 'flex';
      if (radarStatusMsg) radarStatusMsg.textContent = status.message || 'Radar 収集を実行中...';
      if (radarStatusPct) radarStatusPct.textContent = `${status.progress || 0}%`;
      if (radarProgressBar) radarProgressBar.style.width = `${status.progress || 0}%`;
      if (btnRadarRun) btnRadarRun.disabled = true;
    } else {
      radarStatusBanner.style.display = 'none';
      if (btnRadarRun) btnRadarRun.disabled = false;
    }
  }

  function renderRadarDateSelect() {
    if (!radarDateSelect) return;
    if (!radarDates || radarDates.length === 0) {
      radarDateSelect.innerHTML = '<option value="">データなし</option>';
      return;
    }
    radarDateSelect.innerHTML = radarDates
      .map((d) => `<option value="${escapeHtml(d)}" ${d === radarSelectedDate ? 'selected' : ''}>${escapeHtml(d)}</option>`)
      .join('');
  }

  function renderRadarDigest() {
    if (!radarDigestStats || !btnRadarEnqueue || !btnRadarEnqueueLabel) return;
    if (!radarData || !Array.isArray(radarData.items)) {
      radarDigestStats.textContent = 'データ待機中';
      if (radarCuratorNote) radarCuratorNote.style.display = 'none';
      btnRadarEnqueue.disabled = true;
      btnRadarEnqueue.classList.remove('enqueued');
      btnRadarEnqueueLabel.textContent = 'キューに追加して聴く';
      return;
    }

    const items = radarData.items || [];
    const discCount = items.filter((it) => it.category === 'discovery').length;
    const consCount = items.filter((it) => it.category === 'consumer_client').length;
    const archCount = items.filter((it) => it.entry_type === 'archive').length;
    const latestCount = items.filter((it) => it.entry_type === 'latest').length;
    const hasHybrid = archCount > 0 || latestCount > 0;
    const countBreakdown = hasHybrid
      ? `最新 ${latestCount} / アーカイブ ${archCount}`
      : `発想 ${discCount} / 消費財 ${consCount}`;
    const durSec = Number(radarData.audio_duration_sec || 0);
    const aStatus = radarData.audio_status || 'pending';
    const engineHtml = renderEngineBadge(radarData.tts_engine);

    let audioBadge = '';
    if (aStatus === 'ready') {
      audioBadge = `<span class="curator-audio-status ready">${RO_ICONS.headphones} ${formatTime(durSec)}</span>`;
    } else if (aStatus === 'synthesizing' || aStatus === 'pending') {
      audioBadge = `<span class="curator-audio-status synthesizing">${RO_ICONS.clock} 音声合成中</span>`;
    } else if (aStatus === 'failed') {
      audioBadge = `<span class="curator-audio-status failed">${RO_ICONS.alert} 音声未生成</span>`;
    } else if (aStatus === 'expired') {
      audioBadge = `<span class="curator-audio-status expired">期限切れ(再生成可)</span>`;
    }

    radarDigestStats.innerHTML = `
      <span>全 <strong>${items.length}</strong> 件（${countBreakdown}）</span>
      ${audioBadge}
      ${engineHtml}
    `;

    if (radarCuratorNote) {
      if (radarData.curator_note) {
        radarCuratorNote.textContent = radarData.curator_note;
        radarCuratorNote.style.display = 'block';
      } else {
        radarCuratorNote.style.display = 'none';
      }
    }

    const canEnqueue = items.length > 0 && aStatus !== 'synthesizing';
    btnRadarEnqueue.disabled = !canEnqueue;
    if (radarData.enqueued) {
      btnRadarEnqueue.classList.add('enqueued');
      btnRadarEnqueueLabel.textContent = 'キュー追加済み（再生へ）';
    } else {
      btnRadarEnqueue.classList.remove('enqueued');
      btnRadarEnqueueLabel.textContent = 'キューに追加して聴く';
    }
  }

  function renderRadarItems() {
    if (!radarItemsList) return;
    const allItems = (radarData && Array.isArray(radarData.items)) ? radarData.items : [];
    const discItems = allItems.filter((it) => it.category === 'discovery');
    const consItems = allItems.filter((it) => it.category === 'consumer_client');

    if (radarCountAll) radarCountAll.textContent = String(allItems.length);
    if (radarCountDiscovery) radarCountDiscovery.textContent = String(discItems.length);
    if (radarCountConsumer) radarCountConsumer.textContent = String(consItems.length);

    if (allItems.length === 0) {
      radarItemsList.innerHTML = `
        <div class="queue-empty">
          <p class="queue-empty-title">Radar データはまだありません</p>
          <p>「今すぐ収集」ボタンを押して、独自データ収集・生活者/消費財の最新事例を取得してください。</p>
        </div>
      `;
      return;
    }

    const filtered = radarFilter === 'discovery'
      ? discItems
      : radarFilter === 'consumer_client'
      ? consItems
      : allItems;

    if (filtered.length === 0) {
      radarItemsList.innerHTML = `
        <div class="queue-empty">
          <p class="queue-empty-title">該当カテゴリの項目はありません</p>
        </div>
      `;
      return;
    }

    radarItemsList.innerHTML = '';
    filtered.forEach((item) => {
      const card = document.createElement('article');
      const cat = item.category === 'consumer_client' ? 'consumer_client' : 'discovery';
      const catLabel = cat === 'consumer_client' ? '生活者・消費財' : '発想・ユニーク';
      const srcTypeLabel = formatSourceTypeLabel(item.source_type);
      const isSent = !!item.sent_to_matrix;
      const safeUrl = item.url && /^https?:\/\//i.test(item.url) ? item.url : '';

      card.className = 'radar-card';
      card.dataset.category = cat;
      const isArchive = item.entry_type === 'archive';
      const entryBadgeHtml = isArchive
        ? `<span class="radar-entry-badge archive">アーカイブ</span>`
        : item.entry_type === 'latest'
        ? `<span class="radar-entry-badge latest">最新</span>`
        : '';
      const yearBadgeHtml = (isArchive && item.year_hint)
        ? `<span class="radar-year-badge">${escapeHtml(item.year_hint)}</span>`
        : '';
      const lensText = (isArchive && item.domain && item.method)
        ? `${item.domain} / ${item.method}`
        : (item.lens || '');
      card.innerHTML = `
        <div class="radar-card-head">
          <div class="radar-badges-left">
            ${entryBadgeHtml}
            ${yearBadgeHtml}
            <span class="radar-cat-badge ${cat}">${catLabel}</span>
            <span class="radar-lens-badge">${escapeHtml(lensText)}</span>
          </div>
          <span class="radar-source-meta">
            ${srcTypeLabel ? `<span class="radar-source-type-tag">${escapeHtml(srcTypeLabel)}</span>` : ''}
            <span>${escapeHtml(item.source_name || '')}</span>
          </span>
        </div>
        <h3 class="radar-headline">${escapeHtml(item.catchy_headline || '')}</h3>
        <p class="radar-summary">${escapeHtml(item.summary_ja || '')}</p>
        ${item.why_interesting ? `<div class="radar-why">${escapeHtml(item.why_interesting)}</div>` : ''}
        <div class="radar-card-footer">
          ${safeUrl
            ? `<a href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener noreferrer" class="radar-source-link">${RO_ICONS.external} ${escapeHtml(item.source_name || '元記事を開く')}</a>`
            : '<span></span>'}
          <button type="button" class="btn-radar-matrix ${isSent ? 'sent' : ''}" data-action="radar-matrix" ${isSent ? 'disabled' : ''}>
            ${isSent ? `${RO_ICONS.check} 送信済み` : `${RO_ICONS.note} Matrix Note へ送る`}
          </button>
        </div>
      `;

      const matrixBtn = card.querySelector('[data-action="radar-matrix"]');
      if (matrixBtn && !isSent) {
        matrixBtn.addEventListener('click', async () => {
          await sendRadarItemToMatrixNote(item, matrixBtn);
        });
      }

      radarItemsList.appendChild(card);
    });
  }

  async function sendRadarItemToMatrixNote(item, btn) {
    if (!radarData || !radarData.date || item.sent_to_matrix) return;
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `${RO_ICONS.clock} 送信中...`;
    try {
      const res = await fetch('/api/radar/send-to-matrix-note', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          date: radarData.date,
          item_id: item.id,
          force: false,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.detail || 'Matrix Note 送信に失敗しました');
      }
      const data = await res.json();
      item.sent_to_matrix = true;
      item.matrix_note_id = data.note_id || item.matrix_note_id;
      btn.classList.add('sent');
      btn.disabled = true;
      btn.innerHTML = `${RO_ICONS.check} 送信済み`;
      showToast(data.already_sent ? 'すでに送信済みです' : 'Matrix Note へ送信しました');
    } catch (err) {
      showToast(`エラー: ${err.message}`);
      btn.disabled = false;
      btn.innerHTML = origHtml;
    }
  }

  async function fetchRadarToday() {
    try {
      const res = await fetch('/api/radar/today', { credentials: 'same-origin' });
      if (!res.ok) throw new Error('Failed to load Radar data');
      const payload = await res.json();
      radarDates = payload.dates || [];
      radarSelectedDate = payload.date || '';
      radarData = payload.data || null;
      radarStatus = payload.status || null;

      renderRadarDateSelect();
      renderRadarStatusBanner(radarStatus);
      renderRadarDigest();
      renderRadarItems();
    } catch (err) {
      console.warn('Radar today fetch error:', err);
    }
  }

  async function fetchRadarByDate(dateStr) {
    if (!dateStr) {
      await fetchRadarToday();
      return;
    }
    try {
      const res = await fetch(`/api/radar/date/${encodeURIComponent(dateStr)}`, { credentials: 'same-origin' });
      if (!res.ok) throw new Error('Failed to load Radar date');
      const payload = await res.json();
      radarDates = payload.dates || radarDates;
      radarSelectedDate = payload.date || dateStr;
      radarData = payload.data || null;
      radarStatus = payload.status || radarStatus;

      renderRadarDateSelect();
      renderRadarStatusBanner(radarStatus);
      renderRadarDigest();
      renderRadarItems();
    } catch (err) {
      showToast(`Radar 読込エラー: ${err.message}`);
    }
  }

  async function fetchRadarStatus() {
    try {
      const res = await fetch('/api/radar/status', { credentials: 'same-origin' });
      if (!res.ok) return;
      const prevRunning = !!(radarStatus && radarStatus.running);
      radarStatus = await res.json();
      renderRadarStatusBanner(radarStatus);
      if (prevRunning && !radarStatus.running) {
        if (radarStatus.phase === 'completed') {
          showToast(radarStatus.message || 'Radar 収集が完了しました');
        } else if (radarStatus.phase === 'failed') {
          showToast(radarStatus.message || 'Radar 収集に失敗しました');
        }
        await fetchRadarToday();
      }
    } catch (e) {
      console.warn('Radar status fetch error:', e);
    }
  }

  if (radarDateSelect) {
    radarDateSelect.addEventListener('change', () => {
      radarSelectedDate = radarDateSelect.value;
      fetchRadarByDate(radarSelectedDate);
    });
  }

  if (btnRadarRun) {
    btnRadarRun.addEventListener('click', async () => {
      try {
        btnRadarRun.disabled = true;
        const res = await fetch('/api/radar/run', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ synthesize_audio: true }),
        });
        const data = await res.json();
        if (data.status) {
          radarStatus = data.status;
          renderRadarStatusBanner(radarStatus);
        }
        showToast(data.message || 'Radar 収集を開始しました');
        await fetchRadarStatus();
      } catch (err) {
        showToast(`実行エラー: ${err.message}`);
        btnRadarRun.disabled = false;
      }
    });
  }

  if (btnRadarEnqueue) {
    btnRadarEnqueue.addEventListener('click', async () => {
      if (!radarData || !radarData.date) return;
      btnRadarEnqueue.disabled = true;
      btnRadarEnqueueLabel.textContent = 'キューへ追加中...';
      try {
        const res = await fetch('/api/radar/enqueue', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ date: radarData.date, force: false }),
        });
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          throw new Error(err.detail || 'キュー追加に失敗しました');
        }
        const data = await res.json();
        radarData.enqueued = true;
        radarData.queue_item_id = (data.item && data.item.id) || radarData.queue_item_id;
        renderRadarDigest();

        if (queueFilter !== 'unread') {
          switchQueueFilter('unread');
        }
        switchTab('queue');
        await fetchQueue();

        if (data.item && data.item.id) {
          const idx = queue.findIndex((it) => it.id === data.item.id);
          if (idx !== -1 && isItemPlayable(queue[idx])) {
            loadTrack(idx, true);
          }
        }
        showToast(
          data.already_enqueued
            ? 'すでにキューに追加済みです（プレイヤーへ移動）'
            : data.instant_ready
            ? 'Radar ダイジェストを再生キューに追加しました'
            : 'キューに追加しました。音声合成後に再生できます'
        );
      } catch (err) {
        showToast(`エラー: ${err.message}`);
        renderRadarDigest();
      }
    });
  }

  if (radarFilterRow) {
    const chips = radarFilterRow.querySelectorAll('.radar-filter-chip');
    chips.forEach((chip) => {
      chip.addEventListener('click', () => {
        const target = chip.dataset.radarFilter || 'all';
        if (radarFilter === target) return;
        radarFilter = target;
        chips.forEach((c) => {
          const active = c.dataset.radarFilter === target;
          c.classList.toggle('active', active);
          c.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        renderRadarItems();
      });
    });
  }

  // -------------------------------------------------------------
  // Initialization & Polling loop for background queue processing
  // -------------------------------------------------------------
  if (btnSendPlaybackLog) {
    btnSendPlaybackLog.addEventListener('click', sendPlaybackDebugLog);
  }

  setupBookmarklet();
  setupPdfUpload();
  setupMediaSessionHandlers();
  fetchQueue();
  setInterval(() => {
    const hasActiveTask = queue.some(it => it.status === 'pending' || it.status === 'processing');
    if (hasActiveTask || document.visibilityState === 'visible') {
      fetchQueue();
    }
    if (activeTab === 'curator' || (curatorStatus && curatorStatus.running)) {
      fetchCuratorStatus();
    }
    if (activeTab === 'radar' || (radarStatus && radarStatus.running)) {
      fetchRadarStatus();
    }
  }, 4000);

})();
