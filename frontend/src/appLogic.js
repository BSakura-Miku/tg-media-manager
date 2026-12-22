export const DEFAULT_MEDIA_FILTERS = Object.freeze({
  q: '',
  media_type: 'all',
  tag: '',
  author: '',
  face_group: '',
  favorite: '',
  has_subtitles: '',
  min_duration: '',
  max_duration: '',
  resolution: '',
  semantic: '',
});

export const DEFAULT_PAGE = 'quickFind';
export const STALE_JOB_AFTER_MS = 10 * 60 * 1000;

const QUICK_FIND_TAG_TERMS = ['室内', '户外', '制服', '水手服', '露脸', '自拍', 'COS', 'JK', '黑丝', '白丝'];

export function parsePageHash(hash, validPages, fallback = DEFAULT_PAGE) {
  const pages = validPages instanceof Set ? validPages : new Set(validPages || []);
  const page = String(hash || '')
    .replace(/^#\/?/, '')
    .split(/[/?]/, 1)[0];
  return pages.has(page) ? page : fallback;
}

export function pageHash(page) {
  return `#${page}`;
}

export function parseJobTime(value) {
  if (!value) return null;
  const raw = String(value).trim().replace('T', ' ').replace(/\.\d+$/, '');
  const match = raw.match(/^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})(?::(\d{2}))?$/);
  if (!match) return null;
  const [, year, month, day, hour, minute, second = '00'] = match;
  return Date.UTC(Number(year), Number(month) - 1, Number(day), Number(hour), Number(minute), Number(second));
}

function jobTextBlob(job) {
  return [job?.message, job?.stdout, job?.stderr].filter(Boolean).join('\n').toLowerCase();
}

export function isInterruptedJob(job) {
  return job?.status === 'interrupted'
    || (job?.status === 'failed' && jobTextBlob(job).includes('interrupted by service restart'));
}

export function isCancelledJob(job) {
  return job?.status === 'cancelled' || jobTextBlob(job).includes('cancel');
}

export function isStaleJob(job, now = Date.now(), staleAfterMs = STALE_JOB_AFTER_MS) {
  if (!['queued', 'running'].includes(job?.status)) return false;
  const stamp = parseJobTime(job.heartbeat_at || job.started_at || job.created_at);
  if (!stamp) return false;
  return now - stamp > staleAfterMs;
}

export function jobKind(job, now = Date.now()) {
  if (job?.status === 'done') return 'completed';
  if (['warning', 'interrupted'].includes(job?.status)) return 'warning';
  if (['queued', 'running'].includes(job?.status)) return isStaleJob(job, now) ? 'warning' : 'running';
  if (isCancelledJob(job) || isInterruptedJob(job)) return 'warning';
  if (job?.status === 'failed') return 'error';
  return 'warning';
}

export function jobNeedsAttention(job, now = Date.now()) {
  return jobKind(job, now) !== 'completed';
}

export function extractQuickFindAutoFilters(value) {
  const text = String(value || '').trim();
  const durationMatch = text.match(/(\d+)\s*(?:分钟|min).*?(以上|大于|超过|\+)/);
  const tagTerms = QUICK_FIND_TAG_TERMS.filter(term => text.includes(term));
  return {
    min_duration: durationMatch ? String(Number(durationMatch[1]) * 60) : '',
    resolution: /4k|2160/i.test(text) ? '4K' : /1080/.test(text) ? '1080' : '',
    tag: tagTerms.length ? tagTerms.join(',') : '',
  };
}

export function buildQuickFindPreset(value, baseFilters = DEFAULT_MEDIA_FILTERS, previousAuto = null) {
  const text = String(value || '').trim();
  const next = {
    ...DEFAULT_MEDIA_FILTERS,
    ...(baseFilters || {}),
    q: text,
    semantic: baseFilters?.semantic || 'true',
  };
  const auto = extractQuickFindAutoFilters(value);
  ['min_duration', 'resolution', 'tag'].forEach(key => {
    if (auto[key]) {
      next[key] = auto[key];
    } else if (previousAuto && previousAuto[key] && String(next[key] || '') === String(previousAuto[key])) {
      next[key] = '';
    }
  });
  return next;
}

export function buildFreshQuickFindPreset(value) {
  return buildQuickFindPreset(value, DEFAULT_MEDIA_FILTERS);
}

export function addRecentSearch(current, value, limit = 8) {
  const text = String(value || '').trim();
  const existing = Array.isArray(current) ? current : [];
  if (!text) return existing;
  return [text, ...existing.filter(item => item !== text)].slice(0, limit);
}

export function appendUniqueMediaItems(existingItems, incomingItems) {
  const existing = Array.isArray(existingItems) ? existingItems : [];
  const incoming = Array.isArray(incomingItems) ? incomingItems : [];
  const seen = new Set(existing.map(item => item?.id));
  const added = incoming.filter(item => !seen.has(item?.id));
  return {
    items: [...existing, ...added],
    addedCount: added.length,
  };
}

export function advanceInfiniteOffset(offset, receivedCount) {
  const current = Math.max(0, Math.floor(Number(offset) || 0));
  const received = Math.max(0, Math.floor(Number(receivedCount) || 0));
  return current + received;
}

export function isInfiniteScrollSentinelNearViewport(rect, viewportHeight, preload = 1000) {
  const top = Number(rect?.top);
  const bottom = Number(rect?.bottom);
  const height = Math.max(0, Number(viewportHeight) || 0);
  const margin = Math.max(0, Number(preload) || 0);
  return Number.isFinite(top)
    && Number.isFinite(bottom)
    && bottom >= -margin
    && top <= height + margin;
}

export function mediaAspectRatio(item) {
  const width = Number(item?.width || 0);
  const height = Number(item?.height || 0);
  if (width > 0 && height > 0) return Math.max(0.38, Math.min(3.2, width / height));
  return item?.media_type === 'video' ? 16 / 9 : 4 / 5;
}

export function masonryColumnCount(containerWidth, targetWidth, gap = 18) {
  const width = Math.max(0, Number(containerWidth) || 0);
  const target = Math.max(1, Number(targetWidth) || 280);
  const gutter = Math.max(0, Number(gap) || 0);
  const fitted = Math.max(1, Math.floor((width + gutter) / (target + gutter)));
  if (width >= 340 && width <= 760) return Math.max(2, fitted);
  return fitted;
}

export function distributeMasonryItems(items, columnCount, gapWeight = 0.08) {
  const source = Array.isArray(items) ? items : [];
  const count = Math.max(1, Math.floor(Number(columnCount) || 1));
  const columns = Array.from({ length: count }, () => []);
  const heights = Array.from({ length: count }, () => 0);
  source.forEach(item => {
    let shortest = 0;
    for (let index = 1; index < count; index += 1) {
      if (heights[index] < heights[shortest]) shortest = index;
    }
    columns[shortest].push(item);
    heights[shortest] += (1 / mediaAspectRatio(item)) + gapWeight;
  });
  return columns;
}

export function pageWindow(offset, total, pageSize = 48) {
  const size = Math.max(1, Math.floor(Number(pageSize) || 1));
  const count = Math.max(0, Math.floor(Number(total) || 0));
  const pageCount = Math.max(1, Math.ceil(count / size));
  const requested = Math.max(0, Math.floor(Number(offset) || 0));
  const safeOffset = Math.min(Math.floor(requested / size) * size, (pageCount - 1) * size);
  const page = Math.floor(safeOffset / size) + 1;
  return {
    offset: safeOffset,
    page,
    pageCount,
    start: count ? safeOffset + 1 : 0,
    end: Math.min(count, safeOffset + size),
    hasPrevious: safeOffset > 0,
    hasNext: safeOffset + size < count,
    previousOffset: Math.max(0, safeOffset - size),
    nextOffset: safeOffset + size,
  };
}

export function formatFaceDistance(value) {
  if (value === null || value === undefined || value === '') return '–';
  const distance = Number(value);
  if (!Number.isFinite(distance)) return '–';
  if (distance < 0.001) return '< 0.001';
  return distance.toFixed(3);
}

export function clampSeekSeconds(seconds, duration) {
  const target = Number(seconds);
  if (!Number.isFinite(target) || target <= 0) return 0;
  const maxDuration = Number(duration);
  if (Number.isFinite(maxDuration) && maxDuration > 0) {
    return Math.min(target, maxDuration);
  }
  return target;
}

export function formatSeekTimestamp(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = n => String(n).padStart(2, '0');
  if (hours > 0) return `${hours}:${pad(minutes)}:${pad(secs)}`;
  return `${pad(minutes)}:${pad(secs)}`;
}

export function stepMediaIndex(items, currentId, delta) {
  if (!Array.isArray(items) || !items.length || currentId === null || currentId === undefined) return null;
  const idx = items.findIndex(item => item?.id === currentId);
  if (idx < 0) return null;
  const nextIdx = idx + (Number(delta) || 0);
  if (nextIdx < 0 || nextIdx >= items.length) return null;
  return items[nextIdx];
}

const DIAGNOSTICS_BUCKET_MAP = Object.freeze({
  dimensions: { bucket: 'missing_dimensions', labelEn: 'Missing dimensions', labelZh: '缺少尺寸' },
  duration: { bucket: 'missing_duration', labelEn: 'Missing duration', labelZh: '缺少时长' },
  resolution: { bucket: 'missing_resolution', labelEn: 'Missing resolution', labelZh: '缺少分辨率' },
  tags: { bucket: 'missing_tags', labelEn: 'Untagged media', labelZh: '缺少标签' },
  transcripts: { bucket: 'missing_transcripts', labelEn: 'Missing transcripts', labelZh: '缺少转写' },
  timed_subtitles: { bucket: 'missing_timed_subtitles', labelEn: 'Missing timed subtitles', labelZh: '缺少时间轴字幕' },
  thumbnails: { bucket: 'missing_thumbnails', labelEn: 'Missing thumbnails', labelZh: '缺少缩略图' },
  transcription_failures: { bucket: 'transcription_failures', labelEn: 'Transcription failures', labelZh: '转写失败' },
  review: { bucket: 'review', labelEn: 'Review queue', labelZh: '待审核队列' },
});

export function diagnosticsBucketMeta(idOrBucket) {
  if (!idOrBucket) return null;
  if (DIAGNOSTICS_BUCKET_MAP[idOrBucket]) return DIAGNOSTICS_BUCKET_MAP[idOrBucket];
  return Object.values(DIAGNOSTICS_BUCKET_MAP).find(item => item.bucket === idOrBucket) || null;
}

export const PLAYBACK_RATES = Object.freeze([0.5, 0.75, 1, 1.25, 1.5, 2]);

export function clampPhotoScale(scale, min = 0.5, max = 5) {
  const value = Number(scale);
  if (!Number.isFinite(value) || value <= 0) return 1;
  return Math.round(Math.max(min, Math.min(max, value)) * 100) / 100;
}

export function normalizeRotation(degrees) {
  const value = Math.round(Number(degrees) || 0);
  return ((value % 360) + 360) % 360;
}

export function nextPlaybackRate(current) {
  const idx = PLAYBACK_RATES.indexOf(Number(current));
  if (idx < 0) return 1;
  return PLAYBACK_RATES[(idx + 1) % PLAYBACK_RATES.length];
}

export function missingVisionSwitches(catalog, settings) {
  const missing = new Set();
  for (const [prefix, current] of [['openclip_', catalog.visual_model], ['openclip_strong_', catalog.visual_strong_model]]) {
    const model = settings[prefix + 'model']?.trim();
    const pretrained = settings[prefix + 'pretrained']?.trim();
    if (!model || !pretrained) continue;
    const label = `openclip:${model}:${pretrained}`;
    if (label === current) continue;
    const id = catalog.visual_encoders?.[label];
    if (!id || !catalog.models?.some(item => item.id === id && item.status === 'ready')) missing.add(label);
  }
  return [...missing];
}

export function visionCapabilities(catalog) {
  const models = catalog?.models || [];
  const model = models.find(item => item.id === catalog?.visual_model_id);
  const ready = model?.status === 'ready';
  const text = models.some(item => item.id === 'bge-small-text' && item.status === 'ready');
  const index = catalog?.visual_index;
  return {
    model,
    source: model?.name || catalog?.visual_model || 'OpenCLIP',
    vision: ready ? 'ready' : 'missing',
    vectors: ready && text ? 'ready' : ready || text ? 'partial' : 'missing',
    coverage: index ? (index.active + ' / ' + index.total) : '',
  };
}
