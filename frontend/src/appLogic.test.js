import { describe, expect, it } from 'vitest';
import {
  visionCapabilities,
  missingVisionSwitches,
  DEFAULT_MEDIA_FILTERS,
  PLAYBACK_RATES,
  addRecentSearch,
  advanceInfiniteOffset,
  appendUniqueMediaItems,
  buildFreshQuickFindPreset,
  buildQuickFindPreset,
  clampPhotoScale,
  clampSeekSeconds,
  diagnosticsBucketMeta,
  extractQuickFindAutoFilters,
  distributeMasonryItems,
  formatFaceDistance,
  formatSeekTimestamp,
  isInfiniteScrollSentinelNearViewport,
  isStaleJob,
  jobKind,
  jobNeedsAttention,
  masonryColumnCount,
  mediaAspectRatio,
  nextPlaybackRate,
  normalizeRotation,
  pageWindow,
  pageHash,
  parsePageHash,
  stepMediaIndex,
} from './appLogic.js';

describe('hash routing', () => {
  const pages = new Set(['dashboard', 'quickFind', 'settings']);

  it('accepts both compact and slash-prefixed hashes', () => {
    expect(parsePageHash('#dashboard', pages)).toBe('dashboard');
    expect(parsePageHash('#/settings', pages)).toBe('settings');
    expect(pageHash('quickFind')).toBe('#quickFind');
  });

  it('falls back safely for empty or unknown hashes', () => {
    expect(parsePageHash('', pages)).toBe('quickFind');
    expect(parsePageHash('#missing', pages)).toBe('quickFind');
    expect(parsePageHash('#missing', pages, 'dashboard')).toBe('dashboard');
  });
});

describe('job status and attention classification', () => {
  const now = Date.UTC(2026, 6, 23, 12, 30, 0);

  it('separates completed, active, stale, failed, cancelled, and interrupted jobs', () => {
    expect(jobKind({ status: 'done' }, now)).toBe('completed');
    expect(jobKind({ status: 'running', heartbeat_at: '2026-07-23 12:25:00' }, now)).toBe('running');
    expect(jobKind({ status: 'running', heartbeat_at: '2026-07-23 12:00:00' }, now)).toBe('warning');
    expect(jobKind({ status: 'failed', stderr: 'model crashed' }, now)).toBe('error');
    expect(jobKind({ status: 'failed', message: 'cancel requested by user' }, now)).toBe('warning');
    expect(jobKind({ status: 'failed', stderr: 'Interrupted by service restart' }, now)).toBe('warning');
  });

  it('marks every non-completed job for the attention view', () => {
    expect(jobNeedsAttention({ status: 'done' }, now)).toBe(false);
    expect(jobNeedsAttention({ status: 'running', heartbeat_at: '2026-07-23 12:25:00' }, now)).toBe(true);
    expect(jobNeedsAttention({ status: 'failed' }, now)).toBe(true);
    expect(isStaleJob({ status: 'queued', created_at: '2026-07-23 12:00:00' }, now)).toBe(true);
  });
});

describe('quick find presets and recent searches', () => {
  it('creates a fresh preset request instead of carrying stale filters', () => {
    const stale = {
      ...DEFAULT_MEDIA_FILTERS,
      q: 'old',
      tag: '旧标签',
      min_duration: '999',
      resolution: '1080',
    };
    const next = buildFreshQuickFindPreset('找 10 分钟以上 室内 制服 露脸的视频');

    expect(next).toMatchObject({
      q: '找 10 分钟以上 室内 制服 露脸的视频',
      min_duration: '600',
      resolution: '',
      tag: '室内,制服,露脸',
      semantic: 'true',
    });
    expect(stale).toMatchObject({ q: 'old', tag: '旧标签', min_duration: '999', resolution: '1080' });
  });

  it('preserves explicit filters while editing the free-form query', () => {
    const next = buildQuickFindPreset('4K COS 图片', {
      ...DEFAULT_MEDIA_FILTERS,
      media_type: 'photo',
      favorite: 'true',
    });
    expect(next).toMatchObject({
      q: '4K COS 图片',
      media_type: 'photo',
      favorite: 'true',
      resolution: '4K',
      tag: 'COS',
    });
  });

  it('clears previously auto-derived filters when removed from the query while keeping manual ones', () => {
    const firstQuery = '10 分钟以上 4K 制服';
    const first = buildQuickFindPreset(firstQuery, { ...DEFAULT_MEDIA_FILTERS, resolution: '1080' });
    const previousAuto = extractQuickFindAutoFilters(firstQuery);
    const updated = buildQuickFindPreset('10 分钟以上', { ...first, min_duration: '600', resolution: '4K', tag: '制服' }, previousAuto);
    expect(updated).toMatchObject({
      q: '10 分钟以上',
      min_duration: '600',
      resolution: '',
      tag: '',
    });

    const manual = { ...DEFAULT_MEDIA_FILTERS, tag: '手动标签', resolution: '720' };
    const cleared = buildQuickFindPreset('', manual, previousAuto);
    expect(cleared).toMatchObject({
      q: '',
      tag: '手动标签',
      resolution: '720',
    });
  });

  it('deduplicates and caps recent searches from the current state', () => {
    expect(addRecentSearch(['旧', '重复', '更旧'], '重复')).toEqual(['重复', '旧', '更旧']);
    expect(addRecentSearch(['1', '2', '3'], '4', 3)).toEqual(['4', '1', '2']);
    expect(addRecentSearch(['1'], '   ')).toEqual(['1']);
  });
});

describe('media pagination', () => {
  it('counts appended media synchronously while preserving unique items', () => {
    const result = appendUniqueMediaItems(
      [{ id: 1, filename: 'one.jpg' }, { id: 2, filename: 'two.jpg' }],
      [{ id: 2, filename: 'two-new.jpg' }, { id: 3, filename: 'three.jpg' }],
    );

    expect(result.addedCount).toBe(1);
    expect(result.items.map(item => item.id)).toEqual([1, 2, 3]);
  });

  it('keeps a fixed-size page window within the result bounds', () => {
    expect(pageWindow(0, 14061, 48)).toMatchObject({
      page: 1,
      pageCount: 293,
      start: 1,
      end: 48,
      hasPrevious: false,
      hasNext: true,
      nextOffset: 48,
    });
    expect(pageWindow(99999, 100, 36)).toMatchObject({
      offset: 72,
      page: 3,
      pageCount: 3,
      start: 73,
      end: 100,
      hasPrevious: true,
      hasNext: false,
    });
    expect(pageWindow(0, 0, 48)).toMatchObject({ page: 1, pageCount: 1, start: 0, end: 0 });
  });

  it('advances infinite-scroll offsets by the received batch size', () => {
    expect(advanceInfiniteOffset(0, 48)).toBe(48);
    expect(advanceInfiniteOffset(48, 48)).toBe(96);
    expect(advanceInfiniteOffset(96, 13)).toBe(109);
    expect(advanceInfiniteOffset(-1, Number.NaN)).toBe(0);
  });

  it('continues loading while the sentinel remains inside the preload range', () => {
    expect(isInfiniteScrollSentinelNearViewport({ top: 1549, bottom: 1603 }, 1692)).toBe(true);
    expect(isInfiniteScrollSentinelNearViewport({ top: 2800, bottom: 2854 }, 1692)).toBe(false);
    expect(isInfiniteScrollSentinelNearViewport({ top: -1200, bottom: -1146 }, 1692)).toBe(false);
  });

  it('packs mixed media into stable shortest-first masonry columns', () => {
    const items = [
      { id: 1, width: 100, height: 300 },
      { id: 2, width: 300, height: 100 },
      { id: 3, width: 100, height: 100 },
      { id: 4, width: 100, height: 200 },
    ];
    const first = distributeMasonryItems(items, 2);
    const appended = distributeMasonryItems([...items, { id: 5, width: 200, height: 100 }], 2);

    expect(first.map(column => column.map(item => item.id))).toEqual([[1], [2, 3, 4]]);
    expect(appended[0].slice(0, first[0].length).map(item => item.id)).toEqual(first[0].map(item => item.id));
    expect(appended[1].slice(0, first[1].length).map(item => item.id)).toEqual(first[1].map(item => item.id));
    expect(appended.flat().map(item => item.id).sort((a, b) => a - b)).toEqual([1, 2, 3, 4, 5]);
  });

  it('derives responsive column counts and bounded media ratios', () => {
    expect(masonryColumnCount(830, 180, 18)).toBe(4);
    expect(masonryColumnCount(360, 280, 8)).toBe(2);
    expect(masonryColumnCount(320, 280, 8)).toBe(1);
    expect(mediaAspectRatio({ width: 10, height: 1000 })).toBe(0.38);
    expect(mediaAspectRatio({ media_type: 'video' })).toBe(16 / 9);
  });
});

describe('face distance formatting', () => {
  it('keeps tiny distances readable without rounding them to zero', () => {
    expect(formatFaceDistance(0.0002)).toBe('< 0.001');
    expect(formatFaceDistance(0.1236)).toBe('0.124');
    expect(formatFaceDistance(null)).toBe('–');
    expect(formatFaceDistance('not-a-number')).toBe('–');
  });
});

describe('viewer navigation, seek helpers, and diagnostics buckets', () => {
  it('clamps seek targets safely inside media duration', () => {
    expect(clampSeekSeconds(-5, 120)).toBe(0);
    expect(clampSeekSeconds('bad', 120)).toBe(0);
    expect(clampSeekSeconds(45, 120)).toBe(45);
    expect(clampSeekSeconds(200, 120)).toBe(120);
    expect(clampSeekSeconds(45, Number.NaN)).toBe(45);
  });

  it('formats seek timestamps as MM:SS or H:MM:SS', () => {
    expect(formatSeekTimestamp(0)).toBe('00:00');
    expect(formatSeekTimestamp(65.2)).toBe('01:05');
    expect(formatSeekTimestamp(3661)).toBe('1:01:01');
  });

  it('steps media items cleanly within list bounds', () => {
    const items = [{ id: 10 }, { id: 20 }, { id: 30 }];
    expect(stepMediaIndex(items, 10, -1)).toBeNull();
    expect(stepMediaIndex(items, 10, 1)).toEqual({ id: 20 });
    expect(stepMediaIndex(items, 30, 1)).toBeNull();
    expect(stepMediaIndex(items, 20, -1)).toEqual({ id: 10 });
    expect(stepMediaIndex(items, 999, 1)).toBeNull();
  });

  it('maps diagnostics coverage ids and bucket names to metadata', () => {
    expect(diagnosticsBucketMeta('dimensions')).toMatchObject({ bucket: 'missing_dimensions' });
    expect(diagnosticsBucketMeta('missing_tags')).toMatchObject({ bucket: 'missing_tags' });
    expect(diagnosticsBucketMeta('review')).toMatchObject({ bucket: 'review' });
    expect(diagnosticsBucketMeta('unknown_bucket')).toBeNull();
  });

  it('handles photo scale clamping, rotation normalization, and playback speed cycling', () => {
    expect(clampPhotoScale(0.1)).toBe(0.5);
    expect(clampPhotoScale(9)).toBe(5);
    expect(clampPhotoScale(Number.NaN)).toBe(1);
    expect(clampPhotoScale(1.756)).toBe(1.76);
    expect(normalizeRotation(-90)).toBe(270);
    expect(normalizeRotation(450)).toBe(90);
    expect(normalizeRotation(360)).toBe(0);
    expect(nextPlaybackRate(1)).toBe(1.25);
    expect(nextPlaybackRate(PLAYBACK_RATES[PLAYBACK_RATES.length - 1])).toBe(PLAYBACK_RATES[0]);
    expect(nextPlaybackRate(99)).toBe(1);
  });
});

describe('vision capability status', () => {
  it('warns only for changed encoders without ready weights', () => {
    const catalog = { visual_model: 'openclip:old:a', visual_encoders: { 'openclip:new:b': 'next' },
      models: [{ id: 'next', status: 'ready' }] };
    const settings = { openclip_model: 'old', openclip_pretrained: 'a' };
    expect(missingVisionSwitches(catalog, settings)).toEqual([]);
    settings.openclip_model = 'new';
    expect(missingVisionSwitches(catalog, settings)).toEqual(['openclip:new:a']);
    settings.openclip_pretrained = 'b';
    expect(missingVisionSwitches(catalog, settings)).toEqual([]);
    settings.openclip_strong_model = 'custom';
    settings.openclip_strong_pretrained = 'x';
    expect(missingVisionSwitches(catalog, settings)).toEqual(['openclip:custom:x']);
  });
  it('reflects the selected encoder and index coverage instead of any installed model', () => {
    const old = { id: 'openclip-vit-l', status: 'ready' };
    const current = { id: 'siglip2-vit-l-256', status: 'missing', name: 'SigLIP 2' };
    const catalog = { models: [old, current, { id: 'bge-small-text', status: 'ready' }],
      visual_model_id: current.id, visual_index: { active: 3, total: 10 } };
    expect(visionCapabilities(catalog)).toMatchObject({ vision: 'missing', vectors: 'partial', coverage: '3 / 10' });
    current.status = 'ready';
    expect(visionCapabilities(catalog)).toMatchObject({ model: current, vision: 'ready', vectors: 'ready' });
    catalog.visual_model_id = old.id;
    expect(visionCapabilities(catalog).model).toBe(old);
  });
});
