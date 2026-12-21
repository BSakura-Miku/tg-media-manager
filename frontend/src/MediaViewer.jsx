import React, { useEffect, useState, useRef, useCallback } from 'react';
import { createPortal } from 'react-dom';
import { api } from './api.js';
import {
  Heart,
  RefreshCw,
  Film,
  Trash2,
  XCircle,
  X,
  Pause,
  Play,
  VolumeX,
  Volume2,
  Maximize2,
  Minimize2,
  Save,
  Tags,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  PanelRightClose,
  PanelRightOpen,
  RotateCcw,
  RotateCw,
  Repeat,
  PictureInPicture2,
  Subtitles,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { THUMBNAIL_REVISION } from './config.js';
import { formatSeconds } from './format.js';
import {
  clampSeekSeconds,
  formatSeekTimestamp,
  clampPhotoScale,
  normalizeRotation,
  nextPlaybackRate,
} from './appLogic.js';

export function ModalPortal({ children }) {
  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    const previousPaddingRight = document.body.style.paddingRight;
    const scrollbarWidth = window.innerWidth - document.documentElement.clientWidth;
    document.body.style.overflow = 'hidden';
    if (scrollbarWidth > 0) document.body.style.paddingRight = `${scrollbarWidth}px`;
    return () => {
      document.body.style.overflow = previousOverflow;
      document.body.style.paddingRight = previousPaddingRight;
    };
  }, []);
  return createPortal(children, document.body);
}

export function MediaViewer({
  item,
  detail,
  loading,
  error,
  reload,
  onDeleted,
  onPatched,
  close,
  t,
  hasPrevious = false,
  hasNext = false,
  onPrevious,
  onNext,
}) {
  const data = detail || item;
  const tags = Array.isArray(data.tags) ? data.tags : String(data.tags || '').split(',').filter(Boolean).map(tag => ({ tag }));
  const timeline = Array.isArray(data.timeline) ? data.timeline : [];
  const transcriptSegments = Array.isArray(data.transcript?.segments) ? data.transcript.segments : [];
  const timedTranscriptSegments = transcriptSegments.filter(segment => {
    const text = String(segment?.text || '').trim();
    const start = Number(segment?.start ?? segment?.start_seconds ?? 0);
    const end = Number(segment?.end ?? segment?.end_seconds ?? 0);
    return text && Number.isFinite(start) && Number.isFinite(end) && end > start && !(start === 0 && end <= 4 && text.length > 240);
  });
  const transcriptQuality = data.transcript?.quality || {};
  const transcriptQualityWarnings = Array.isArray(transcriptQuality.warnings) ? transcriptQuality.warnings : [];
  const hasPlayableSubtitles = data.media_type === 'video' && timedTranscriptSegments.length > 0;
  const isVideo = data.media_type === 'video';
  const fileUrl = `/api/media/${data.id}/file`;
  const pipSupported = typeof document !== 'undefined' && Boolean(document.pictureInPictureEnabled);

  const [showInspector, setShowInspector] = useState(true);
  const [feedbackMessage, setFeedbackMessage] = useState('');
  const [manualTag, setManualTag] = useState('');
  const [manualCategory, setManualCategory] = useState('');
  const [authorDraft, setAuthorDraft] = useState(data.author || '');
  const [busyAction, setBusyAction] = useState('');
  const [contactSheetMissing, setContactSheetMissing] = useState(false);

  const videoRef = useRef(null);
  const videoShellRef = useRef(null);
  const photoStageRef = useRef(null);
  const closeButtonRef = useRef(null);
  const pendingSeekRef = useRef(null);
  const hudTimerRef = useRef(null);
  const hudHoverRef = useRef(false);
  const dragStartRef = useRef(null);

  const matchedTimestamp = item?.matched_timestamp || detail?.matched_timestamp || null;

  // Video state
  const [videoPlaying, setVideoPlaying] = useState(false);
  const [videoMuted, setVideoMuted] = useState(false);
  const [videoReady, setVideoReady] = useState(false);
  const [videoError, setVideoError] = useState('');
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(Number(data.duration || 0));
  const [bufferedEnd, setBufferedEnd] = useState(0);
  const [volume, setVolume] = useState(1);
  const [playbackRate, setPlaybackRate] = useState(1);
  const [videoLoop, setVideoLoop] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [hudVisible, setHudVisible] = useState(true);
  const [subtitleMode, setSubtitleMode] = useState(hasPlayableSubtitles ? 'original' : 'off');
  const subtitleModeTouchedRef = useRef(false);

  // Photo transform state
  const [photoScale, setPhotoScale] = useState(1);
  const [photoRotation, setPhotoRotation] = useState(0);
  const [photoOffset, setPhotoOffset] = useState({ x: 0, y: 0 });
  const [dragging, setDragging] = useState(false);

  const [thumbVersion, setThumbVersion] = useState(0);
  const [sheetVersion, setSheetVersion] = useState(0);
  const isFavorite = tags.some(tag => tag.tag === 'Favorite' && tag.state !== 'rejected');

  const clearHudTimer = useCallback(() => {
    if (hudTimerRef.current) {
      clearTimeout(hudTimerRef.current);
      hudTimerRef.current = null;
    }
  }, []);

  const revealHud = useCallback((playingState = videoPlaying) => {
    setHudVisible(true);
    clearHudTimer();
    if (playingState && !hudHoverRef.current) {
      hudTimerRef.current = setTimeout(() => {
        setHudVisible(false);
      }, 2600);
    }
  }, [clearHudTimer, videoPlaying]);

  useEffect(() => () => clearHudTimer(), [clearHudTimer]);

  useEffect(() => {
    const onFsChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement));
    };
    document.addEventListener('fullscreenchange', onFsChange);
    return () => document.removeEventListener('fullscreenchange', onFsChange);
  }, []);

  useEffect(() => setAuthorDraft(data.author || ''), [data.id, data.author]);
  useEffect(() => setContactSheetMissing(false), [data.id]);

  useEffect(() => {
    subtitleModeTouchedRef.current = false;
    setThumbVersion(0);
    setSheetVersion(0);
    setVideoPlaying(false);
    setVideoMuted(false);
    setVideoReady(false);
    setVideoError('');
    setCurrentTime(0);
    setDuration(Number(data.duration || 0));
    setBufferedEnd(0);
    setPlaybackRate(1);
    setVideoLoop(false);
    setHudVisible(true);
    setFeedbackMessage('');
    setSubtitleMode(hasPlayableSubtitles ? 'original' : 'off');
    setPhotoScale(1);
    setPhotoRotation(0);
    setPhotoOffset({ x: 0, y: 0 });
    setDragging(false);
    clearHudTimer();
  }, [data.id]);

  useEffect(() => {
    if (hasPlayableSubtitles && !subtitleModeTouchedRef.current) {
      setSubtitleMode('original');
    }
  }, [data.id, hasPlayableSubtitles]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !isVideo) return undefined;
    const syncReadyState = () => {
      if (video.error) {
        setVideoReady(false);
        setVideoPlaying(false);
        setVideoError(t.videoLoadError);
        return;
      }
      if (video.readyState >= HTMLMediaElement.HAVE_METADATA) {
        setVideoReady(true);
        setVideoError('');
        if (Number.isFinite(video.duration) && video.duration > 0) setDuration(video.duration);
      }
      setVideoPlaying(!video.paused);
      setVideoMuted(video.muted || video.volume === 0);
      setVolume(video.volume);
    };
    const handleError = () => {
      setVideoReady(false);
      setVideoPlaying(false);
      setVideoError(t.videoLoadError);
      setFeedbackMessage(t.videoLoadError);
    };
    syncReadyState();
    video.addEventListener('loadedmetadata', syncReadyState);
    video.addEventListener('loadeddata', syncReadyState);
    video.addEventListener('canplay', syncReadyState);
    video.addEventListener('error', handleError);
    return () => {
      video.removeEventListener('loadedmetadata', syncReadyState);
      video.removeEventListener('loadeddata', syncReadyState);
      video.removeEventListener('canplay', syncReadyState);
      video.removeEventListener('error', handleError);
    };
  }, [data.id, isVideo, t.videoLoadError]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const tracks = Array.from(video.textTracks || []);
    tracks.forEach((track, index) => {
      const mode = index === 0 ? 'original' : 'bilingual';
      track.mode = subtitleMode === mode ? 'showing' : 'disabled';
    });
  }, [data.id, hasPlayableSubtitles, subtitleMode, videoReady]);

  async function refreshDetail() {
    if (reload && data.id) await reload(data.id);
  }

  async function runViewerAction(name, action) {
    setBusyAction(name);
    try {
      await action();
    } catch (exc) {
      setFeedbackMessage(exc.message || String(exc));
    } finally {
      setBusyAction('');
    }
  }

  async function sendTagFeedback(tag, verdict) {
    if (!data.id || !tag?.tag) return;
    await runViewerAction('tag-feedback', async () => {
      await api(`/api/media/${data.id}/tag-feedback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tag: tag.tag, category: tag.category || '', verdict }),
      });
      setFeedbackMessage(`${tag.tag}: ${t.tagFeedbackSaved}`);
      await refreshDetail();
    });
  }

  async function toggleFavorite() {
    if (!data.id) return;
    await runViewerAction('favorite', async () => {
      await api(`/api/media/${data.id}/favorite`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ favorite: !isFavorite }),
      });
      setFeedbackMessage(t.favoriteSaved);
      await refreshDetail();
    });
  }

  async function saveManualTag(event) {
    event.preventDefault();
    if (!manualTag.trim() || !data.id) return;
    await runViewerAction('manual-tag', async () => {
      await api(`/api/media/${data.id}/manual-tag`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tag: manualTag.trim(), category: manualCategory.trim() }),
      });
      setManualTag('');
      setManualCategory('');
      setFeedbackMessage(t.manualEditSaved);
      await refreshDetail();
    });
  }

  async function saveAuthor(event) {
    event.preventDefault();
    if (!data.id) return;
    await runViewerAction('author', async () => {
      await api(`/api/media/${data.id}/author`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ author: authorDraft.trim() }),
      });
      setFeedbackMessage(t.manualEditSaved);
      await refreshDetail();
    });
  }

  async function deleteMedia() {
    if (!data.id || !window.confirm(t.deleteMediaConfirm)) return;
    await runViewerAction('delete', async () => {
      await api(`/api/media/${data.id}`, { method: 'DELETE' });
      setFeedbackMessage(t.mediaDeleted);
      onDeleted?.(data.id);
      close();
    });
  }

  async function rebuildThumbnail() {
    if (!data.id) return;
    await runViewerAction('thumbnail', async () => {
      await api(`/api/media/${data.id}/thumbnail/rebuild`, { method: 'POST' });
      setThumbVersion(version => version + 1);
      onPatched?.({ id: data.id, updated_at: new Date().toISOString() });
      setFeedbackMessage(t.thumbnailRebuilt);
      await refreshDetail();
    });
  }

  async function rebuildVideoOverview() {
    if (!data.id || !isVideo) return;
    await runViewerAction('contact-sheet', async () => {
      await api(`/api/media/${data.id}/contact-sheet/rebuild`, { method: 'POST' });
      setSheetVersion(version => version + 1);
      setContactSheetMissing(false);
      setFeedbackMessage(t.videoOverviewRebuilt);
      await refreshDetail();
    });
  }

  // Video Controls
  const toggleVideoPlayback = useCallback(async (event) => {
    event?.preventDefault();
    event?.stopPropagation();
    const video = videoRef.current;
    if (!video || !videoReady || videoError) {
      setFeedbackMessage(videoError || t.videoNotReady);
      return;
    }
    try {
      if (video.paused) {
        await video.play();
        revealHud(true);
      } else {
        video.pause();
        revealHud(false);
      }
    } catch (exc) {
      setFeedbackMessage(exc.message || String(exc));
    }
  }, [revealHud, t.videoNotReady, videoError, videoReady]);

  const toggleVideoMuted = useCallback((event) => {
    event?.preventDefault();
    event?.stopPropagation();
    const video = videoRef.current;
    if (!video || !videoReady || videoError) return;
    if (video.muted || video.volume === 0) {
      video.muted = false;
      if (video.volume === 0) video.volume = 0.6;
    } else {
      video.muted = true;
    }
    setVideoMuted(video.muted || video.volume === 0);
    setVolume(video.volume);
    revealHud();
  }, [revealHud, videoError, videoReady]);

  function handleVolumeChange(event) {
    const next = Math.max(0, Math.min(1, Number(event.target.value) || 0));
    const video = videoRef.current;
    if (video) {
      video.volume = next;
      video.muted = next === 0;
    }
    setVolume(next);
    setVideoMuted(next === 0);
    revealHud();
  }

  function handleScrub(event) {
    const next = Number(event.target.value) || 0;
    const video = videoRef.current;
    const target = clampSeekSeconds(next, duration || video?.duration);
    setCurrentTime(target);
    if (video && video.readyState >= HTMLMediaElement.HAVE_METADATA) {
      video.currentTime = target;
    }
    revealHud();
  }

  const seekByDelta = useCallback((deltaSeconds) => {
    const video = videoRef.current;
    if (!video || !isVideo) return;
    const target = clampSeekSeconds((video.currentTime || 0) + deltaSeconds, video.duration || duration);
    video.currentTime = target;
    setCurrentTime(target);
    revealHud();
  }, [duration, isVideo, revealHud]);

  function seekVideoTo(seconds) {
    if (!isVideo) return;
    const video = videoRef.current;
    if (!video || video.readyState < HTMLMediaElement.HAVE_METADATA) {
      pendingSeekRef.current = Number(seconds) || 0;
      return;
    }
    const target = clampSeekSeconds(seconds, video.duration);
    pendingSeekRef.current = null;
    video.currentTime = target;
    setCurrentTime(target);
    video.play().catch(() => {});
    revealHud(true);
  }

  function cyclePlaybackRate() {
    const next = nextPlaybackRate(playbackRate);
    setPlaybackRate(next);
    if (videoRef.current) videoRef.current.playbackRate = next;
    revealHud();
  }

  function toggleLoop() {
    const next = !videoLoop;
    setVideoLoop(next);
    if (videoRef.current) videoRef.current.loop = next;
    revealHud();
  }

  async function togglePiP() {
    const video = videoRef.current;
    if (!video || !pipSupported) return;
    try {
      if (document.pictureInPictureElement) {
        await document.exitPictureInPicture();
      } else {
        await video.requestPictureInPicture();
      }
    } catch (exc) {
      setFeedbackMessage(exc.message || String(exc));
    }
  }

  const toggleFullscreen = useCallback(async (event) => {
    event?.preventDefault();
    event?.stopPropagation();
    const target = isVideo ? (videoShellRef.current || videoRef.current) : photoStageRef.current;
    if (!target) return;
    try {
      if (document.fullscreenElement) {
        await document.exitFullscreen();
        return;
      }
      if (target.requestFullscreen) {
        await target.requestFullscreen();
        return;
      }
      if (isVideo && videoRef.current?.webkitEnterFullscreen) {
        videoRef.current.webkitEnterFullscreen();
        return;
      }
      setFeedbackMessage(t.fullscreenUnavailable);
    } catch (exc) {
      setFeedbackMessage(exc.message || String(exc));
    }
  }, [isVideo, t.fullscreenUnavailable]);

  function changeSubtitleMode(event) {
    subtitleModeTouchedRef.current = true;
    const nextMode = event.target.value;
    if (nextMode !== 'off' && !hasPlayableSubtitles) {
      setSubtitleMode('off');
      setFeedbackMessage(t.subtitleUnavailable);
      return;
    }
    setSubtitleMode(nextMode);
    revealHud();
  }

  // Photo Controls
  const updatePhotoScale = useCallback((nextScale) => {
    const clamped = clampPhotoScale(nextScale);
    setPhotoScale(clamped);
    if (clamped <= 1) setPhotoOffset({ x: 0, y: 0 });
  }, []);

  const resetPhotoView = useCallback(() => {
    setPhotoScale(1);
    setPhotoRotation(0);
    setPhotoOffset({ x: 0, y: 0 });
  }, []);

  const rotatePhoto = useCallback((delta) => {
    setPhotoRotation(current => normalizeRotation(current + delta));
  }, []);

  function handlePhotoWheel(event) {
    if (isVideo) return;
    event.preventDefault();
    const delta = event.deltaY < 0 ? 0.25 : -0.25;
    updatePhotoScale(photoScale + delta);
  }

  function handlePhotoDoubleClick() {
    if (photoScale > 1.05) {
      updatePhotoScale(1);
    } else {
      updatePhotoScale(2);
    }
  }

  function handlePhotoPointerDown(event) {
    if (photoScale <= 1) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    setDragging(true);
    dragStartRef.current = {
      x: event.clientX - photoOffset.x,
      y: event.clientY - photoOffset.y,
    };
  }

  function handlePhotoPointerMove(event) {
    if (!dragging || !dragStartRef.current) return;
    setPhotoOffset({
      x: event.clientX - dragStartRef.current.x,
      y: event.clientY - dragStartRef.current.y,
    });
  }

  function handlePhotoPointerUp() {
    setDragging(false);
    dragStartRef.current = null;
  }

  // Keyboard Shortcuts
  useEffect(() => {
    const previousFocus = document.activeElement;
    closeButtonRef.current?.focus();
    return () => previousFocus?.focus?.();
  }, []);

  useEffect(() => {
    const onKeyDown = event => {
      if (event.key === 'Escape') {
        if (document.fullscreenElement) return;
        event.preventDefault();
        event.stopPropagation();
        close();
        return;
      }
      const target = event.target;
      const isEditing = target && (['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName) || target.isContentEditable);
      if (!isEditing) {
        if (event.key === 'ArrowLeft') {
          if (event.shiftKey && isVideo) { event.preventDefault(); seekByDelta(-5); return; }
          if (hasPrevious && onPrevious) { event.preventDefault(); onPrevious(); return; }
        }
        if (event.key === 'ArrowRight') {
          if (event.shiftKey && isVideo) { event.preventDefault(); seekByDelta(5); return; }
          if (hasNext && onNext) { event.preventDefault(); onNext(); return; }
        }
        const keyLower = event.key.toLowerCase();
        if (keyLower === 'i') { event.preventDefault(); setShowInspector(v => !v); return; }
        if (keyLower === 'f') { event.preventDefault(); toggleFullscreen(); return; }
        if (isVideo) {
          if (event.key === ' ' || keyLower === 'k') {
            if (target?.tagName === 'BUTTON' && event.key === ' ') return;
            event.preventDefault();
            toggleVideoPlayback();
            return;
          }
          if (keyLower === 'j') { event.preventDefault(); seekByDelta(-10); return; }
          if (keyLower === 'l') { event.preventDefault(); seekByDelta(10); return; }
          if (keyLower === 'm') { event.preventDefault(); toggleVideoMuted(); return; }
        } else {
          if (event.key === '+' || event.key === '=') { event.preventDefault(); updatePhotoScale(photoScale + 0.25); return; }
          if (event.key === '-') { event.preventDefault(); updatePhotoScale(photoScale - 0.25); return; }
          if (event.key === '0') { event.preventDefault(); resetPhotoView(); return; }
          if (keyLower === 'r') { event.preventDefault(); rotatePhoto(90); return; }
        }
      }
      if (event.key !== 'Tab') return;
      const panel = closeButtonRef.current?.closest('.viewerPanel');
      const focusable = [...(panel?.querySelectorAll('button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])') || [])];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKeyDown, true);
    return () => {
      document.removeEventListener('keydown', onKeyDown, true);
    };
  }, [
    hasPrevious,
    hasNext,
    onPrevious,
    onNext,
    close,
    isVideo,
    seekByDelta,
    toggleFullscreen,
    toggleVideoPlayback,
    toggleVideoMuted,
    photoScale,
    updatePhotoScale,
    resetPhotoView,
    rotatePhoto,
  ]);

  const safeDuration = Math.max(0, Number(duration) || 0);
  const progressPct = safeDuration > 0 ? Math.min(100, (currentTime / safeDuration) * 100) : 0;
  const bufferedPct = safeDuration > 0 ? Math.min(100, (bufferedEnd / safeDuration) * 100) : 0;
  const photoZoomPct = Math.round(photoScale * 100);
  const cueMarkers = isVideo && safeDuration > 0
    ? [
        ...(matchedTimestamp ? [{ time: Number(matchedTimestamp.start_seconds || 0), label: t.jumpToMatchedCue || 'Match', isMatch: true }] : []),
        ...timeline.slice(0, 12).map(seg => ({ time: Number(seg.start_seconds || 0), label: seg.label || '', isMatch: false })),
      ].filter(m => Number.isFinite(m.time) && m.time >= 0 && m.time <= safeDuration)
    : [];

  return (
    <ModalPortal>
      <div
        className="viewerBackdrop"
        role="dialog"
        aria-modal="true"
        aria-labelledby="media-viewer-title"
        onMouseDown={event => { if (event.target === event.currentTarget) close(); }}
      >
        <div className="viewerPanel" onMouseDown={event => event.stopPropagation()}>
          <div className="viewerHead">
            <h2 id="media-viewer-title" className="viewerTitle" title={data.filename}>
              {data.display_original_name || data.filename || t.mediaDetail}
            </h2>
            <div className="viewerActions">
              <button
                type="button"
                className={`iconButton ${isFavorite ? 'isFavorite' : ''}`}
                onClick={toggleFavorite}
                disabled={!!busyAction || loading}
                title={isFavorite ? t.unfavorite : t.favorite}
                aria-label={isFavorite ? t.unfavorite : t.favorite}
              >
                <Heart size={17} fill={isFavorite ? 'currentColor' : 'none'} />
              </button>
              <a
                className="iconButton linkIconBtn"
                href={fileUrl}
                download={data.filename || true}
                title={t.downloadOriginal || 'Download'}
                aria-label={t.downloadOriginal || 'Download'}
              >
                <Download size={17} />
              </a>
              <button
                type="button"
                className="iconButton"
                onClick={rebuildThumbnail}
                disabled={!!busyAction || loading}
                title={t.rebuildThumbnail}
                aria-label={t.rebuildThumbnail}
              >
                <RefreshCw size={17} />
              </button>
              {isVideo && (
                <button
                  type="button"
                  className="iconButton"
                  onClick={rebuildVideoOverview}
                  disabled={!!busyAction || loading}
                  title={t.rebuildVideoOverview}
                  aria-label={t.rebuildVideoOverview}
                >
                  <Film size={17} />
                </button>
              )}
              <button
                type="button"
                className="iconButton dangerIcon"
                onClick={deleteMedia}
                disabled={!!busyAction || loading}
                title={t.deleteMedia}
                aria-label={t.deleteMedia}
              >
                <Trash2 size={17} />
              </button>
              <button
                type="button"
                className="iconButton"
                onClick={() => setShowInspector(v => !v)}
                title={t.toggleInspector || 'Toggle details'}
                aria-label={t.toggleInspector || 'Toggle details'}
                aria-pressed={showInspector}
              >
                {showInspector ? <PanelRightClose size={17} /> : <PanelRightOpen size={17} />}
              </button>
              <button
                ref={closeButtonRef}
                type="button"
                className="iconButton"
                onClick={close}
                title={t.close}
                aria-label={t.close}
              >
                <X size={18} />
              </button>
            </div>
          </div>
          {loading && <div className="hintBox compact viewerStatusBar"><span>{t.loadingDetail}</span></div>}
          {error && <div className="alert compact viewerStatusBar" role="alert">{t.loadFailed}: {error}</div>}
          <div className={`viewerBody ${showInspector ? '' : 'inspectorHidden'}`}>
            <div className="viewerMedia">
              {onPrevious && hasPrevious && (
                <button
                  type="button"
                  className="stageNavBtn prev"
                  onClick={onPrevious}
                  title={t.previousItem || 'Previous'}
                  aria-label={t.previousItem || 'Previous'}
                >
                  <ChevronLeft size={22} />
                </button>
              )}
              {onNext && hasNext && (
                <button
                  type="button"
                  className="stageNavBtn next"
                  onClick={onNext}
                  title={t.nextItem || 'Next'}
                  aria-label={t.nextItem || 'Next'}
                >
                  <ChevronRight size={22} />
                </button>
              )}

              {isVideo ? (
                <div
                  className="videoShell"
                  ref={videoShellRef}
                  onMouseMove={() => revealHud()}
                  onTouchStart={() => revealHud()}
                >
                  <video
                    ref={videoRef}
                    src={fileUrl}
                    playsInline
                    preload="metadata"
                    poster={`/api/media/${data.id}/thumbnail?v=${THUMBNAIL_REVISION}&r=${thumbVersion}`}
                    onClick={toggleVideoPlayback}
                    onDoubleClick={toggleFullscreen}
                    onLoadedMetadata={event => {
                      const video = event.currentTarget;
                      setVideoReady(true);
                      setVideoError('');
                      if (Number.isFinite(video.duration) && video.duration > 0) setDuration(video.duration);
                      if (pendingSeekRef.current !== null) {
                        const target = clampSeekSeconds(pendingSeekRef.current, video.duration);
                        pendingSeekRef.current = null;
                        video.currentTime = target;
                        setCurrentTime(target);
                        video.play().catch(() => {});
                      }
                    }}
                    onCanPlay={() => { setVideoReady(true); setVideoError(''); }}
                    onTimeUpdate={event => setCurrentTime(event.currentTarget.currentTime || 0)}
                    onProgress={event => {
                      const buf = event.currentTarget.buffered;
                      if (buf && buf.length > 0) setBufferedEnd(buf.end(buf.length - 1));
                    }}
                    onError={() => {
                      setVideoReady(false);
                      setVideoPlaying(false);
                      setVideoError(t.videoLoadError);
                      setFeedbackMessage(t.videoLoadError);
                    }}
                    onPlay={() => { setVideoPlaying(true); revealHud(true); }}
                    onPause={() => { setVideoPlaying(false); setHudVisible(true); clearHudTimer(); }}
                    onEnded={() => { setVideoPlaying(false); setHudVisible(true); clearHudTimer(); }}
                    onVolumeChange={event => {
                      setVideoMuted(event.currentTarget.muted || event.currentTarget.volume === 0);
                      setVolume(event.currentTarget.volume);
                    }}
                  >
                    {hasPlayableSubtitles && <track kind="subtitles" srcLang={data.transcript?.language || 'und'} label={t.originalSubtitles} src={`/api/media/${data.id}/subtitles.vtt?mode=original`} default />}
                    {hasPlayableSubtitles && <track kind="subtitles" srcLang="zh" label={t.bilingualSubtitles} src={`/api/media/${data.id}/subtitles.vtt?mode=bilingual`} />}
                  </video>

                  {!videoPlaying && videoReady && !videoError && (
                    <button
                      type="button"
                      className="videoCenterPlay"
                      onClick={toggleVideoPlayback}
                      aria-label={t.playVideo}
                    >
                      <Play size={30} fill="currentColor" />
                    </button>
                  )}

                  {videoError && <div className="videoStateError" role="alert">{videoError}</div>}

                  <div
                    className={`mediaHud ${hudVisible || !videoPlaying ? '' : 'isHidden'}`}
                    onMouseEnter={() => { hudHoverRef.current = true; clearHudTimer(); setHudVisible(true); }}
                    onMouseLeave={() => { hudHoverRef.current = false; revealHud(); }}
                    onClick={event => event.stopPropagation()}
                  >
                    <div className="videoScrubRow">
                      <div className="videoScrubTrack">
                        <div className="videoScrubBuffered" style={{ width: `${bufferedPct}%` }} />
                        <div className="videoScrubFill" style={{ width: `${progressPct}%` }} />
                        {cueMarkers.map((marker, idx) => (
                          <span
                            key={`${marker.time}-${idx}`}
                            className={`videoCueMarker ${marker.isMatch ? 'isMatch' : ''}`}
                            style={{ left: `${(marker.time / safeDuration) * 100}%` }}
                            title={`${formatSeekTimestamp(marker.time)} ${marker.label}`}
                          />
                        ))}
                        <input
                          type="range"
                          className="videoScrubInput"
                          min="0"
                          max={safeDuration || 0}
                          step="0.1"
                          value={Math.min(currentTime, safeDuration || 0)}
                          onChange={handleScrub}
                          disabled={!videoReady || !!videoError || safeDuration <= 0}
                          aria-label={t.timeline || 'Seek'}
                        />
                      </div>
                    </div>

                    <div className="mediaHudRow">
                      <div className="hudGroup">
                        <button
                          type="button"
                          className="hudBtn"
                          onClick={toggleVideoPlayback}
                          disabled={!videoReady || !!videoError}
                          title={videoPlaying ? t.pauseVideo : t.playVideo}
                          aria-label={videoPlaying ? t.pauseVideo : t.playVideo}
                        >
                          {videoPlaying ? <Pause size={17} /> : <Play size={17} fill="currentColor" />}
                        </button>
                        <button
                          type="button"
                          className="hudBtn"
                          onClick={() => seekByDelta(-10)}
                          disabled={!videoReady || !!videoError}
                          title={t.skipBackward || 'Back 10s'}
                          aria-label={t.skipBackward || 'Back 10s'}
                        >
                          <RotateCcw size={16} />
                        </button>
                        <button
                          type="button"
                          className="hudBtn"
                          onClick={() => seekByDelta(10)}
                          disabled={!videoReady || !!videoError}
                          title={t.skipForward || 'Forward 10s'}
                          aria-label={t.skipForward || 'Forward 10s'}
                        >
                          <RotateCw size={16} />
                        </button>
                        <div className="hudVolume">
                          <button
                            type="button"
                            className="hudBtn"
                            onClick={toggleVideoMuted}
                            disabled={!videoReady || !!videoError}
                            title={videoMuted ? t.unmuteVideo : t.muteVideo}
                            aria-label={videoMuted ? t.unmuteVideo : t.muteVideo}
                          >
                            {videoMuted ? <VolumeX size={17} /> : <Volume2 size={17} />}
                          </button>
                          <input
                            type="range"
                            className="hudVolumeSlider"
                            min="0"
                            max="1"
                            step="0.05"
                            value={videoMuted ? 0 : volume}
                            onChange={handleVolumeChange}
                            disabled={!videoReady || !!videoError}
                            aria-label={t.volume || 'Volume'}
                          />
                        </div>
                        <span className="hudTime">
                          {formatSeekTimestamp(currentTime)} / {formatSeekTimestamp(safeDuration)}
                        </span>
                      </div>

                      <div className="hudGroup">
                        <button
                          type="button"
                          className={`hudPillBtn ${playbackRate !== 1 ? 'isActive' : ''}`}
                          onClick={cyclePlaybackRate}
                          disabled={!videoReady || !!videoError}
                          title={t.playbackSpeed || 'Playback speed'}
                        >
                          {playbackRate}×
                        </button>
                        <button
                          type="button"
                          className={`hudBtn ${videoLoop ? 'isActive' : ''}`}
                          onClick={toggleLoop}
                          disabled={!videoReady || !!videoError}
                          title={t.loopVideo || 'Loop'}
                          aria-label={t.loopVideo || 'Loop'}
                          aria-pressed={videoLoop}
                        >
                          <Repeat size={15} />
                        </button>
                        <label
                          className={`hudSubtitleWrap ${hasPlayableSubtitles ? '' : 'isUnavailable'}`}
                          title={hasPlayableSubtitles ? t.subtitles : t.subtitleUnavailable}
                        >
                          <Subtitles size={15} />
                          <select
                            value={subtitleMode}
                            onChange={changeSubtitleMode}
                            disabled={!hasPlayableSubtitles || !videoReady || !!videoError}
                            aria-label={t.subtitles}
                          >
                            <option value="off">{t.subtitlesOff}</option>
                            <option value="original">{t.originalSubtitles}</option>
                            <option value="bilingual">{t.bilingualSubtitles}</option>
                          </select>
                        </label>
                        {pipSupported && (
                          <button
                            type="button"
                            className="hudBtn"
                            onClick={togglePiP}
                            disabled={!videoReady || !!videoError}
                            title={t.pictureInPicture || 'PiP'}
                            aria-label={t.pictureInPicture || 'PiP'}
                          >
                            <PictureInPicture2 size={16} />
                          </button>
                        )}
                        <button
                          type="button"
                          className="hudBtn"
                          onClick={toggleFullscreen}
                          disabled={!videoReady || !!videoError}
                          title={isFullscreen ? (t.exitFullscreen || 'Exit fullscreen') : t.fullscreenVideo}
                          aria-label={isFullscreen ? (t.exitFullscreen || 'Exit fullscreen') : t.fullscreenVideo}
                        >
                          {isFullscreen ? <Minimize2 size={16} /> : <Maximize2 size={16} />}
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              ) : (
                <div
                  ref={photoStageRef}
                  className={`photoStage ${photoScale > 1 ? 'isZoomed' : ''} ${dragging ? 'isDragging' : ''}`}
                  onWheel={handlePhotoWheel}
                  onDoubleClick={handlePhotoDoubleClick}
                  onPointerDown={handlePhotoPointerDown}
                  onPointerMove={handlePhotoPointerMove}
                  onPointerUp={handlePhotoPointerUp}
                  onPointerCancel={handlePhotoPointerUp}
                >
                  <img
                    src={fileUrl}
                    alt={data.filename}
                    draggable={false}
                    style={{
                      transform: `translate3d(${photoOffset.x}px, ${photoOffset.y}px, 0) scale(${photoScale}) rotate(${photoRotation}deg)`,
                    }}
                  />
                  <div className="photoHud" onClick={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}>
                    <button
                      type="button"
                      className="hudBtn"
                      onClick={() => updatePhotoScale(photoScale - 0.25)}
                      disabled={photoScale <= 0.5}
                      title={t.zoomOut || 'Zoom out'}
                      aria-label={t.zoomOut || 'Zoom out'}
                    >
                      <ZoomOut size={16} />
                    </button>
                    <button
                      type="button"
                      className={`hudPillBtn ${photoScale !== 1 || photoRotation !== 0 ? 'isActive' : ''}`}
                      onClick={resetPhotoView}
                      title={t.resetView || 'Reset view'}
                    >
                      {photoZoomPct}%
                    </button>
                    <button
                      type="button"
                      className="hudBtn"
                      onClick={() => updatePhotoScale(photoScale + 0.25)}
                      disabled={photoScale >= 5}
                      title={t.zoomIn || 'Zoom in'}
                      aria-label={t.zoomIn || 'Zoom in'}
                    >
                      <ZoomIn size={16} />
                    </button>
                    <span className="hudDivider" aria-hidden="true" />
                    <button
                      type="button"
                      className="hudBtn"
                      onClick={() => rotatePhoto(-90)}
                      title={t.rotateLeft || 'Rotate left'}
                      aria-label={t.rotateLeft || 'Rotate left'}
                    >
                      <RotateCcw size={15} />
                    </button>
                    <button
                      type="button"
                      className="hudBtn"
                      onClick={() => rotatePhoto(90)}
                      title={t.rotateRight || 'Rotate right'}
                      aria-label={t.rotateRight || 'Rotate right'}
                    >
                      <RotateCw size={15} />
                    </button>
                    <span className="hudDivider" aria-hidden="true" />
                    <a
                      className="hudBtn linkIconBtn"
                      href={fileUrl}
                      download={data.filename || true}
                      title={t.downloadOriginal || 'Download'}
                      aria-label={t.downloadOriginal || 'Download'}
                    >
                      <Download size={15} />
                    </a>
                    <button
                      type="button"
                      className="hudBtn"
                      onClick={toggleFullscreen}
                      title={isFullscreen ? (t.exitFullscreen || 'Exit fullscreen') : t.fullscreenVideo}
                      aria-label={isFullscreen ? (t.exitFullscreen || 'Exit fullscreen') : t.fullscreenVideo}
                    >
                      {isFullscreen ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
                    </button>
                  </div>
                </div>
              )}
            </div>

            {showInspector && (
              <div className="viewerInfo">
                <form className="manualEditForm" onSubmit={saveAuthor}>
                  <label>{t.authorName}<input value={authorDraft} onChange={event => setAuthorDraft(event.target.value)} placeholder={t.authorName} /></label>
                  <button type="submit" disabled={busyAction === 'author'}><Save size={15} />{t.saveAuthor}</button>
                </form>
                <form className="manualEditForm tagEditForm" onSubmit={saveManualTag}>
                  <label>{t.manualTag}<input value={manualTag} onChange={event => setManualTag(event.target.value)} placeholder={t.tags} /></label>
                  <label>{t.tagCategory}<input value={manualCategory} onChange={event => setManualCategory(event.target.value)} placeholder="manual" /></label>
                  <button type="submit" disabled={busyAction === 'manual-tag' || !manualTag.trim()}><Tags size={15} />{t.addTag}</button>
                </form>
                <div className="list">
                  <div className="row"><span>{t.authorName}</span><strong>{data.author || '-'}</strong></div>
                  <div className="row"><span>{t.originalName}</span><strong>{data.display_original_name || data.original_name || data.filename}</strong></div>
                  <div className="row"><span>{t.indexedName}</span><strong>{data.filename}</strong></div>
                  <div className="row"><span>{t.sourceOriginalPath}</span><strong>{data.source_original_path || '-'}</strong></div>
                  <div className="row"><span>{t.filePath}</span><strong>{data.relative_path || data.filename}</strong></div>
                  <div className="row"><span>{t.thumbnail}</span><strong>{data.resolution || data.quality || '-'}</strong></div>
                  <div className="row"><span>{t.media}</span><strong>{data.media_type}</strong></div>
                </div>
                {isVideo && data.contact_sheet && !contactSheetMissing && (
                  <section className="videoOverview">
                    <h3>{t.videoOverview}</h3>
                    <img src={`/api/media/${data.id}/contact-sheet?r=${sheetVersion}`} alt={t.videoOverview} loading="lazy" onError={() => setContactSheetMissing(true)} />
                  </section>
                )}
                {isVideo && (!data.contact_sheet || contactSheetMissing) && (
                  <div className="hintBox compact videoOverviewAction">
                    <span>{t.videoOverviewMissing}</span>
                    <button onClick={rebuildVideoOverview} disabled={!!busyAction}><Film size={15} />{t.rebuildVideoOverview}</button>
                  </div>
                )}
                {isVideo && matchedTimestamp && (
                  <div className="matchedCueBar">
                    <button type="button" className="matchedCueBtn" onClick={() => seekVideoTo(matchedTimestamp.start_seconds)}>
                      <Play size={14} />
                      <span>{t.jumpToMatchedCue || 'Jump to matched cue'} {formatSeekTimestamp(matchedTimestamp.start_seconds)}</span>
                    </button>
                    {matchedTimestamp.snippet && <small>{matchedTimestamp.snippet}</small>}
                  </div>
                )}
                <h3>{t.tags}</h3>
                <div className="tagCloud tagFeedbackCloud">
                  {tags.map(tag => (
                    <span key={`${tag.tag}-${tag.source || ''}`} className={tag.state === 'rejected' ? 'rejectedTag' : ''}>
                      <b>{tag.tag}</b>{tag.confidence ? ` ${Math.round(Number(tag.confidence) * 100)}%` : ''}
                      <button title={t.tagCorrect} onClick={() => sendTagFeedback(tag, 'approve')}><CheckCircle2 size={13} /></button>
                      <button title={t.tagWrong} onClick={() => sendTagFeedback(tag, 'reject')}><XCircle size={13} /></button>
                    </span>
                  ))}
                </div>
                {feedbackMessage && <div className="hintBox smallHint" role="status" aria-live="polite"><span>{feedbackMessage}</span></div>}
                {timeline.length > 0 && (
                  <>
                    <h3>{t.timeline}</h3>
                    <div className="timelineList">
                      {timeline.map((segment, index) => (
                        <button
                          type="button"
                          className="timelineRow timeline-seek-btn"
                          key={`${segment.start_seconds}-${index}`}
                          onClick={() => seekVideoTo(segment.start_seconds)}
                        >
                          <span>{formatSeconds(segment.start_seconds)} - {formatSeconds(segment.end_seconds)}</span>
                          <strong>{segment.label}</strong>
                          <em>{Math.round(Number(segment.confidence || 0) * 100)}%</em>
                        </button>
                      ))}
                    </div>
                  </>
                )}
                <h3>{t.transcript}</h3>
                {hasPlayableSubtitles && <div className="hintBox smallHint"><span>{t.subtitles}</span><a href={`/api/media/${data.id}/subtitles.vtt?mode=original`} target="_blank" rel="noreferrer">WebVTT</a></div>}
                {Number(transcriptQuality.cue_count || 0) > 0 && (
                  <div className={`hintBox smallHint ${transcriptQualityWarnings.length ? 'warning' : ''}`}>
                    <strong>{t.subtitleQuality}: {transcriptQualityWarnings.length ? t.subtitleQualityReview : t.subtitleQualityGood}</strong>
                    <span>
                      {t.lowConfidenceWords} {Math.round(Number(transcriptQuality.low_confidence_word_ratio || 0) * 100)}%
                      {' · '}{t.peakReadingSpeed} {Number(transcriptQuality.max_chars_per_second || 0).toFixed(1)}
                      {' · '}{t.cueIssues} {Number(transcriptQuality.overlap_count || 0) + Number(transcriptQuality.repeated_cue_count || 0)}
                    </span>
                  </div>
                )}
                {isVideo && data.transcript?.text && !hasPlayableSubtitles && <div className="hintBox smallHint"><span>{t.textTranscriptOnly}</span></div>}
                {timedTranscriptSegments.length > 0 ? (
                  <div className="transcriptSegments">
                    <h4>{t.transcriptSegments}</h4>
                    {timedTranscriptSegments.slice(0, 200).map((segment, index) => {
                      const start = Number(segment.start ?? segment.start_seconds ?? 0);
                      const end = Number(segment.end ?? segment.end_seconds ?? 0);
                      return (
                        <button
                          type="button"
                          className="transcriptSegment timeline-seek-btn"
                          key={`${start}-${end}-${index}`}
                          onClick={() => seekVideoTo(start)}
                        >
                          <span>{formatSeconds(start)} - {formatSeconds(end)}</span>
                          <p>{segment.text}</p>
                        </button>
                      );
                    })}
                  </div>
                ) : data.transcript?.text ? <pre className="transcriptBlock">{data.transcript.text}</pre> : <div className="empty smallEmpty">{t.noTranscript}</div>}
              </div>
            )}
          </div>
        </div>
      </div>
    </ModalPortal>
  );
}
