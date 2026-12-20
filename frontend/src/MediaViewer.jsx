import React, { useEffect, useState, useRef } from 'react';
import { createPortal } from 'react-dom';
import { api } from './api.js';
import { Heart, RefreshCw, Film, Trash2, XCircle, Pause, Play, VolumeX, Volume2, Maximize2, Save, Tags, CheckCircle2 } from 'lucide-react';
import { THUMBNAIL_REVISION } from './config.js';
import { formatSeconds } from './format.js';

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

export function MediaViewer({ item, detail, loading, error, reload, onDeleted, onPatched, close, t }) {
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
  const [feedbackMessage, setFeedbackMessage] = useState('');
  const [manualTag, setManualTag] = useState('');
  const [manualCategory, setManualCategory] = useState('');
  const [authorDraft, setAuthorDraft] = useState(data.author || '');
  const [busyAction, setBusyAction] = useState('');
  const [contactSheetMissing, setContactSheetMissing] = useState(false);
  const videoRef = useRef(null);
  const videoShellRef = useRef(null);
  const closeButtonRef = useRef(null);
  const [videoPlaying, setVideoPlaying] = useState(false);
  const [videoMuted, setVideoMuted] = useState(false);
  const [videoReady, setVideoReady] = useState(false);
  const [videoError, setVideoError] = useState('');
  const [subtitleMode, setSubtitleMode] = useState(hasPlayableSubtitles ? 'original' : 'off');
  const isFavorite = tags.some(tag => tag.tag === 'Favorite' && tag.state !== 'rejected');
  useEffect(() => {
    const previousFocus = document.activeElement;
    closeButtonRef.current?.focus();
    const onKeyDown = event => {
      if (event.key === 'Escape') close();
      if (event.key !== 'Tab') return;
      const panel = closeButtonRef.current?.closest('.viewerPanel');
      const focusable = [...(panel?.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), video, [tabindex]:not([tabindex="-1"])') || [])];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => { document.removeEventListener('keydown', onKeyDown); previousFocus?.focus?.(); };
  }, []);
  useEffect(() => setAuthorDraft(data.author || ''), [data.id, data.author]);
  useEffect(() => setContactSheetMissing(false), [data.id]);
  useEffect(() => {
    setVideoPlaying(false);
    setVideoMuted(false);
    setVideoReady(false);
    setVideoError('');
    setFeedbackMessage('');
    setSubtitleMode(hasPlayableSubtitles ? 'original' : 'off');
  }, [data.id]);
  useEffect(() => {
    const video = videoRef.current;
    if (!video || data.media_type !== 'video') return undefined;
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
      }
      setVideoPlaying(!video.paused);
      setVideoMuted(video.muted || video.volume === 0);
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
  }, [data.id, data.media_type, t.videoLoadError]);
  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    const tracks = Array.from(video.textTracks || []);
    tracks.forEach((track, index) => {
      const mode = index === 0 ? 'original' : 'bilingual';
      track.mode = subtitleMode === mode ? 'showing' : 'disabled';
    });
  }, [data.id, hasPlayableSubtitles, subtitleMode, videoReady]);
  useEffect(() => {
    function handleKeyDown(event) {
      if (event.key === 'Escape') close();
    }
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [close]);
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
      setFeedbackMessage(t.thumbnailRebuilt);
      await refreshDetail();
    });
  }
  async function rebuildVideoOverview() {
    if (!data.id || data.media_type !== 'video') return;
    await runViewerAction('contact-sheet', async () => {
      await api(`/api/media/${data.id}/contact-sheet/rebuild`, { method: 'POST' });
      setContactSheetMissing(false);
      setFeedbackMessage(t.videoOverviewRebuilt);
      await refreshDetail();
    });
  }
  async function toggleVideoPlayback(event) {
    event?.preventDefault();
    event?.stopPropagation();
    const video = videoRef.current;
    if (!video || !videoReady || videoError) {
      setFeedbackMessage(videoError || t.videoNotReady);
      return;
    }
    try {
      if (video.paused) await video.play();
      else video.pause();
    } catch (exc) {
      setFeedbackMessage(exc.message || String(exc));
    }
  }
  function toggleVideoMuted(event) {
    event?.preventDefault();
    event?.stopPropagation();
    const video = videoRef.current;
    if (!video || !videoReady || videoError) {
      setFeedbackMessage(videoError || t.videoNotReady);
      return;
    }
    video.muted = !video.muted;
    setVideoMuted(video.muted);
  }
  async function enterVideoFullscreen(event) {
    event?.preventDefault();
    event?.stopPropagation();
    const video = videoRef.current;
    const target = videoShellRef.current || video;
    if (!video || !target || !videoReady || videoError) {
      setFeedbackMessage(videoError || t.videoNotReady);
      return;
    }
    try {
      if (target.requestFullscreen) {
        await target.requestFullscreen();
        return;
      }
      if (video.webkitEnterFullscreen) {
        video.webkitEnterFullscreen();
        return;
      }
      setFeedbackMessage(t.fullscreenUnavailable);
    } catch (exc) {
      setFeedbackMessage(exc.message || String(exc));
    }
  }
  function changeSubtitleMode(event) {
    const nextMode = event.target.value;
    if (nextMode !== 'off' && !hasPlayableSubtitles) {
      setSubtitleMode('off');
      setFeedbackMessage(t.subtitleUnavailable);
      return;
    }
    setSubtitleMode(nextMode);
    setFeedbackMessage(nextMode === 'off' ? t.subtitlesOff : nextMode === 'bilingual' ? t.bilingualSubtitles : t.originalSubtitles);
  }
  return (
    <ModalPortal>
    <div className="viewerBackdrop" role="dialog" aria-modal="true" aria-labelledby="media-viewer-title" onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
      <div className="viewerPanel" onMouseDown={event => event.stopPropagation()}>
        <div className="viewerHead">
          <h2 id="media-viewer-title">{t.mediaDetail}</h2>
          <div className="viewerActions">
            <button className={`iconButton ${isFavorite ? 'isFavorite' : ''}`} onClick={toggleFavorite} disabled={!!busyAction || loading} title={isFavorite ? t.unfavorite : t.favorite} aria-label={isFavorite ? t.unfavorite : t.favorite}><Heart size={18} /></button>
            <button className="iconButton" onClick={rebuildThumbnail} disabled={!!busyAction || loading} title={t.rebuildThumbnail} aria-label={t.rebuildThumbnail}><RefreshCw size={18} /></button>
            {data.media_type === 'video' && <button className="iconButton" onClick={rebuildVideoOverview} disabled={!!busyAction || loading} title={t.rebuildVideoOverview} aria-label={t.rebuildVideoOverview}><Film size={18} /></button>}
            <button className="iconButton dangerIcon" onClick={deleteMedia} disabled={!!busyAction || loading} title={t.deleteMedia} aria-label={t.deleteMedia}><Trash2 size={18} /></button>
            <button ref={closeButtonRef} type="button" className="iconButton" onClick={close} title={t.close} aria-label={t.close}><XCircle size={18} /></button>
          </div>
        </div>
        {loading && <div className="hintBox compact"><span>{t.loadingDetail}</span></div>}
        {error && <div className="alert compact" role="alert">{t.loadFailed}: {error}</div>}
        <div className="viewerBody">
          <div className="viewerMedia">
            {data.media_type === 'video' ? (
              <div className="videoShell" ref={videoShellRef}>
                <video
                  ref={videoRef}
                  src={`/api/media/${data.id}/file`}
                  controls
                  playsInline
                  preload="metadata"
                  poster={`/api/media/${data.id}/thumbnail?v=${THUMBNAIL_REVISION}`}
                  onLoadedMetadata={() => { setVideoReady(true); setVideoError(''); }}
                  onCanPlay={() => { setVideoReady(true); setVideoError(''); }}
                  onError={() => { setVideoReady(false); setVideoPlaying(false); setVideoError(t.videoLoadError); setFeedbackMessage(t.videoLoadError); }}
                  onPlay={() => setVideoPlaying(true)}
                  onPause={() => setVideoPlaying(false)}
                  onVolumeChange={event => setVideoMuted(event.currentTarget.muted || event.currentTarget.volume === 0)}
                >
                  {hasPlayableSubtitles && <track kind="subtitles" srcLang={data.transcript?.language || 'und'} label={t.originalSubtitles} src={`/api/media/${data.id}/subtitles.vtt?mode=original`} default />}
                  {hasPlayableSubtitles && <track kind="subtitles" srcLang="zh" label={t.bilingualSubtitles} src={`/api/media/${data.id}/subtitles.vtt?mode=bilingual`} />}
                </video>
                <div className="videoOverlayControls" onClick={event => event.stopPropagation()}>
                  <button type="button" onClick={toggleVideoPlayback} disabled={!videoReady || !!videoError} title={videoPlaying ? t.pauseVideo : t.playVideo} aria-label={videoPlaying ? t.pauseVideo : t.playVideo}>
                    {videoPlaying ? <Pause size={18} /> : <Play size={18} />}
                    <span>{videoPlaying ? t.pauseVideo : t.playVideo}</span>
                  </button>
                  <button type="button" onClick={toggleVideoMuted} disabled={!videoReady || !!videoError} title={videoMuted ? t.unmuteVideo : t.muteVideo} aria-label={videoMuted ? t.unmuteVideo : t.muteVideo}>
                    {videoMuted ? <VolumeX size={18} /> : <Volume2 size={18} />}
                  </button>
                  <label className={`subtitleControl ${hasPlayableSubtitles ? '' : 'isUnavailable'}`} title={hasPlayableSubtitles ? t.subtitles : t.subtitleUnavailable}>
                    <span>{t.subtitles}</span>
                    <select value={subtitleMode} onChange={changeSubtitleMode} disabled={!hasPlayableSubtitles || !videoReady || !!videoError} aria-label={t.subtitles}>
                      <option value="off">{t.subtitlesOff}</option>
                      <option value="original">{t.originalSubtitles}</option>
                      <option value="bilingual">{t.bilingualSubtitles}</option>
                    </select>
                  </label>
                  <button type="button" onClick={enterVideoFullscreen} disabled={!videoReady || !!videoError} title={t.fullscreenVideo} aria-label={t.fullscreenVideo}>
                    <Maximize2 size={18} />
                  </button>
                </div>
                {videoError && <div className="videoStateError" role="alert">{videoError}</div>}
                {!videoError && feedbackMessage && <div className="videoControlFeedback" role="status" aria-live="polite">{feedbackMessage}</div>}
              </div>
            ) : <img src={`/api/media/${data.id}/file`} alt={data.filename} />}
          </div>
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
            {data.media_type === 'video' && data.contact_sheet && !contactSheetMissing && (
              <section className="videoOverview">
                <h3>{t.videoOverview}</h3>
                <img src={`/api/media/${data.id}/contact-sheet`} alt={t.videoOverview} loading="lazy" onError={() => setContactSheetMissing(true)} />
              </section>
            )}
            {data.media_type === 'video' && (!data.contact_sheet || contactSheetMissing) && (
              <div className="hintBox compact videoOverviewAction">
                <span>{t.videoOverviewMissing}</span>
                <button onClick={rebuildVideoOverview} disabled={!!busyAction}><Film size={15} />{t.rebuildVideoOverview}</button>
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
                    <div className="timelineRow" key={`${segment.start_seconds}-${index}`}>
                      <span>{formatSeconds(segment.start_seconds)} - {formatSeconds(segment.end_seconds)}</span>
                      <strong>{segment.label}</strong>
                      <em>{Math.round(Number(segment.confidence || 0) * 100)}%</em>
                    </div>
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
            {data.media_type === 'video' && data.transcript?.text && !hasPlayableSubtitles && <div className="hintBox smallHint"><span>{t.textTranscriptOnly}</span></div>}
            {timedTranscriptSegments.length > 0 ? (
              <div className="transcriptSegments">
                <h4>{t.transcriptSegments}</h4>
                {timedTranscriptSegments.slice(0, 200).map((segment, index) => {
                  const start = Number(segment.start ?? segment.start_seconds ?? 0);
                  const end = Number(segment.end ?? segment.end_seconds ?? 0);
                  return <div className="transcriptSegment" key={`${start}-${end}-${index}`}><span>{formatSeconds(start)} - {formatSeconds(end)}</span><p>{segment.text}</p></div>;
                })}
              </div>
            ) : data.transcript?.text ? <pre className="transcriptBlock">{data.transcript.text}</pre> : <div className="empty smallEmpty">{t.noTranscript}</div>}
          </div>
        </div>
      </div>
    </div>
    </ModalPortal>
  );
}
