import { useMediaSelection } from './useMediaSelection.js';
import React, { useState, useRef, useEffect } from 'react';
import { api } from './api.js';
import { MEDIA_PAGE_SIZE, THUMBNAIL_REVISION } from './config.js';
import { advanceInfiniteOffset, isInfiniteScrollSentinelNearViewport } from './appLogic.js';
import { MediaZoomControl, PaginationControls } from './GridControls.jsx';
import { Shuffle, Database, Search, Archive, RefreshCw } from 'lucide-react';
import { MediaGrid } from './MediaGrid.jsx';
import { MediaViewer } from './MediaViewer.jsx';
import { prettyNumber, ResultsTable, Empty } from './shared.jsx';

export function RandomFlowPanel({ mediaResults, loadRandomMedia, onDeleted, onPatched, mediaZoom, setMediaZoom, t }) {
  const [filters, setFilters] = useState({ media_type: 'all', tag: '', author: '', q: '' });
  const appliedFiltersRef = useRef(filters);
  const [loadingSearch, setLoadingSearch] = useState(false);
  const [panelError, setPanelError] = useState('');
  const [seed, setSeed] = useState(0);
  const [exhausted, setExhausted] = useState(false);
  const sentinelRef = useRef(null);
  const loadingMoreRef = useRef(false);
  const activeFilters = [filters.media_type !== 'all' ? filters.media_type : '', filters.q, filters.tag, filters.author].filter(Boolean);
  const items = mediaResults.items || [];
  const total = Number(mediaResults.total || 0);
  const nextOffsetRef = useRef(Math.max(MEDIA_PAGE_SIZE, items.length));
  const hasMore = !exhausted && items.length < total;

  async function run(event) {
    event?.preventDefault();
    const nextSeed = Math.floor(Math.random() * 2147483646) + 1;
    setSeed(nextSeed);
    appliedFiltersRef.current = filters;
    setExhausted(false);
    setPanelError('');
    setLoadingSearch(true);
    try {
      const data = await loadRandomMedia({ ...filters, seed: nextSeed, limit: MEDIA_PAGE_SIZE, offset: 0 });
      if (!data) return;
      const received = (data.items || []).length;
      nextOffsetRef.current = advanceInfiniteOffset(0, received);
      setExhausted(received === 0 || nextOffsetRef.current >= Number(data.total || 0));
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      setLoadingSearch(false);
    }
  }

  async function loadMore() {
    if (loadingMoreRef.current || loadingSearch || !hasMore) return;
    loadingMoreRef.current = true;
    setPanelError('');
    setLoadingSearch(true);
    const offset = nextOffsetRef.current;
    try {
      const data = await loadRandomMedia({
        ...appliedFiltersRef.current,
        limit: MEDIA_PAGE_SIZE,
        offset,
        seed,
        append: true,
      });
      if (!data) return;
      const received = (data.items || []).length;
      nextOffsetRef.current = advanceInfiniteOffset(offset, received);
      setExhausted(received === 0 || nextOffsetRef.current >= Number(data.total || 0));
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      loadingMoreRef.current = false;
      setLoadingSearch(false);
    }
  }

  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!sentinel || !hasMore || loadingSearch) return undefined;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) loadMore();
    }, { rootMargin: '1000px 0px' });
    observer.observe(sentinel);
    const frame = window.requestAnimationFrame(() => {
      if (isInfiniteScrollSentinelNearViewport(sentinel.getBoundingClientRect(), window.innerHeight)) {
        loadMore();
      }
    });
    return () => {
      window.cancelAnimationFrame(frame);
      observer.disconnect();
    };
  }, [hasMore, items.length, loadingSearch, seed]);

  return (
    <section className="panel randomFlowPanel">
      <div className="panelHead"><h2>{t.randomFlow}</h2><div className="panelActions"><MediaZoomControl value={mediaZoom} setValue={setMediaZoom} t={t} /><button className="panelButton" onClick={run}><Shuffle size={16} />{t.randomize}</button></div><span>{mediaResults.total || 0}</span></div>
      <form className="mediaSearchBar randomBar" onSubmit={run}>
        <select value={filters.media_type} onChange={event => setFilters({ ...filters, media_type: event.target.value })}>
          <option value="all">{t.allMedia}</option>
          <option value="photo">{t.photosOnly}</option>
          <option value="video">{t.videosOnly}</option>
        </select>
        <input value={filters.q} onChange={event => setFilters({ ...filters, q: event.target.value })} placeholder={t.mediaSearch} />
        <input value={filters.tag} onChange={event => setFilters({ ...filters, tag: event.target.value })} placeholder={t.tags} />
        <input value={filters.author} onChange={event => setFilters({ ...filters, author: event.target.value })} placeholder={t.authorName} />
        <button type="submit" disabled={loadingSearch}><Shuffle size={16} />{loadingSearch ? t.loadingMore : t.randomize}</button>
      </form>
      {activeFilters.length > 0 && <div className="hintBox smallHint"><span>{t.searchResults}: {activeFilters.join(' / ')}</span></div>}
      {panelError && <div className="alert compact" role="alert">{panelError}</div>}
      <MediaGrid items={items} onDeleted={onDeleted} onPatched={onPatched} mediaZoom={mediaZoom} t={t} />
      {hasMore ? (
        <button ref={sentinelRef} className="infiniteSentinel" type="button" disabled={loadingSearch} onClick={loadMore}>
          <strong>{loadingSearch ? t.loadingMore : t.scrollForMore}</strong>
          <small>{prettyNumber(items.length)} / {prettyNumber(total)}</small>
        </button>
      ) : (
        <div className="infiniteSentinel infiniteComplete" role="status">
          <strong>{t.noMoreMedia}</strong>
          <small>{prettyNumber(items.length)} / {prettyNumber(total)}</small>
        </div>
      )}
    </section>
  );
}

export function LibraryPanel({ results, mediaResults, mediaFilters, similarityResults, loadMedia, loadSimilarity, start, performSearch, source = 'all', query = '', searchLoading = false, setQuery, setSource, onDeleted, onPatched, mediaZoom, setMediaZoom, t }) {
  const [mediaQuery, setMediaQuery] = useState(mediaFilters.q || '');
  const [mediaType, setMediaType] = useState(mediaFilters.media_type || 'all');
  const [mediaTag, setMediaTag] = useState(mediaFilters.tag || '');
  const [mediaAuthor, setMediaAuthor] = useState(mediaFilters.author || '');
  const [loadingSearch, setLoadingSearch] = useState(false);
  const [panelError, setPanelError] = useState('');
  const [pageOffset, setPageOffset] = useState(0);
  const pageTopRef = useRef(null);
  const appliedFiltersRef = useRef({
    q: mediaFilters.q || '',
    media_type: mediaFilters.media_type || 'all',
    tag: mediaFilters.tag || '',
    author: mediaFilters.author || '',
  });
  const items = mediaResults.items || [];
  const quick = [
    ['filename_words', 'JK'],
    ['face_merge_suggestions', 'FaceGroup'],
    ['vision_labels', '水手服'],
    ['organized_duplicates', 'duplicate'],
  ];
  function quickSearch(src, value) {
    setSource(src);
    setQuery(value);
    performSearch(value, src);
  }
  useEffect(() => {
    setMediaQuery(mediaFilters.q || '');
    setMediaType(mediaFilters.media_type || 'all');
    setMediaTag(mediaFilters.tag || '');
    setMediaAuthor(mediaFilters.author || '');
    appliedFiltersRef.current = {
      q: mediaFilters.q || '',
      media_type: mediaFilters.media_type || 'all',
      tag: mediaFilters.tag || '',
      author: mediaFilters.author || '',
    };
    setPageOffset(0);
  }, [mediaFilters.q, mediaFilters.media_type, mediaFilters.tag, mediaFilters.author]);
  const activeFilters = [mediaType !== 'all' ? mediaType : '', mediaQuery, mediaTag, mediaAuthor].filter(Boolean);
  async function runMediaSearch(event) {
    event?.preventDefault();
    setPageOffset(0);
    setPanelError('');
    setLoadingSearch(true);
    try {
      const nextFilters = { q: mediaQuery, media_type: mediaType, tag: mediaTag, author: mediaAuthor };
      appliedFiltersRef.current = nextFilters;
      await loadMedia({ ...nextFilters, limit: MEDIA_PAGE_SIZE, offset: 0 });
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      setLoadingSearch(false);
    }
  }
  async function loadPage(nextOffset) {
    setPanelError('');
    setLoadingSearch(true);
    try {
      const data = await loadMedia({ ...appliedFiltersRef.current, limit: MEDIA_PAGE_SIZE, offset: nextOffset });
      if (!data) return;
      setPageOffset(nextOffset);
      requestAnimationFrame(() => pageTopRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }));
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      setLoadingSearch(false);
    }
  }
  return (
    <>
      <section className="panel" ref={pageTopRef}>
        <div className="panelHead"><h2>{t.virtualLibrary}</h2><div className="panelActions"><MediaZoomControl value={mediaZoom} setValue={setMediaZoom} t={t} /><button className="panelButton" onClick={() => start('index-metadata')}><Database size={16} />{t.rebuildIndex}</button></div><span>{prettyNumber(mediaResults.total || 0)}</span></div>
        {Number(mediaResults.total || 0) === 0 && <div className="hintBox"><span>{t.noIndexHint}</span></div>}
        <form className="mediaSearchBar" onSubmit={runMediaSearch}>
          <select value={mediaType} onChange={event => {
            const nextFilters = { q: mediaQuery, media_type: event.target.value, tag: mediaTag, author: mediaAuthor };
            setMediaType(event.target.value);
            setPageOffset(0);
            appliedFiltersRef.current = nextFilters;
            loadMedia({ ...nextFilters, limit: MEDIA_PAGE_SIZE, offset: 0 }).catch(exc => setPanelError(exc.message));
          }}>
            <option value="all">{t.allMedia}</option>
            <option value="photo">{t.photosOnly}</option>
            <option value="video">{t.videosOnly}</option>
          </select>
          <input value={mediaQuery} onChange={event => setMediaQuery(event.target.value)} placeholder={t.mediaSearch} />
          <input value={mediaTag} onChange={event => setMediaTag(event.target.value)} placeholder={t.tags} />
          <input value={mediaAuthor} onChange={event => setMediaAuthor(event.target.value)} placeholder={t.authorName} />
          <button type="submit" disabled={loadingSearch}><Search size={16} />{loadingSearch ? t.loadingMore : t.searchResults}</button>
        </form>
        {activeFilters.length > 0 && <div className="hintBox smallHint"><span>{t.activeFilters}: {activeFilters.join(' / ')}</span></div>}
        {panelError && <div className="alert compact" role="alert">{panelError}</div>}
        <MediaGrid items={items} loadMedia={loadMedia} onDeleted={onDeleted} onPatched={onPatched} mediaZoom={mediaZoom} t={t} />
        <PaginationControls offset={Number(mediaResults.offset ?? pageOffset)} total={mediaResults.total || 0} pageSize={MEDIA_PAGE_SIZE} busy={loadingSearch} onPage={loadPage} t={t} />
      </section>
      <SimilarityPanel groups={similarityResults.groups || []} start={start} refresh={loadSimilarity} onDeleted={onDeleted} t={t} />
      <section className="panel">
        <div className="panelHead"><h2>{t.library}</h2><span>{t.libraryQuickSearch}</span></div>
        <div className="hintBox"><span>{t.libraryHelp}</span></div>
        <form className="manifestSearchBar" onSubmit={event => { event.preventDefault(); performSearch(query, source); }}>
          <select value={source} onChange={event => setSource(event.target.value)} title="Search source" aria-label="Search source">
            {['all', 'manifest', 'move_plan', 'applied', 'filename_words', 'filename_analysis', 'face_groups', 'face_merge_suggestions', 'vision_labels', 'vision_move_plan', 'organized_duplicates'].map(item => <option value={item} key={item}>{t[item] || item}</option>)}
          </select>
          <input value={query} onChange={event => setQuery(event.target.value)} placeholder={t.searchPlaceholder} aria-label={t.searchPlaceholder} />
          <button type="submit" disabled={searchLoading}><Search size={15} />{searchLoading ? t.loadingMore : t.searchResults}</button>
        </form>
        <div className="quickGrid">{quick.map(([src, value]) => <button key={`${src}-${value}`} onClick={() => quickSearch(src, value)}>{src}: {value}</button>)}</div>
      </section>
      <section className="panel"><div className="panelHead"><h2>{t.searchResults}</h2><span>{results.length} rows</span></div><ResultsTable rows={results} t={t} /></section>
    </>
  );
}

export function SimilarityPanel({ groups, start, refresh, onDeleted, t }) {
  const {
    selected: viewerItem, detail: viewerDetail, detailLoading: viewerLoading,
    detailError: viewerError, selectionKey, open: openMember, reloadSelected, close,
  } = useMediaSelection();
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  async function moveCandidates(items, groupId) {
    if (deleting) return;
    setDeleting(true);
    setDeleteError('');
    let moved = 0;
    try {
      const suffix = groupId ? '?exact_group=' + groupId : '';
      for (const item of items) {
        await api('/api/media/' + item.id + suffix, { method: 'DELETE' });
        moved += 1;
        onDeleted?.(item.id);
      }
    } catch (exc) {
      setDeleteError(moved + '/' + items.length + ' · ' + exc.message);
    } finally {
      try { await refresh?.(); } catch (exc) { setDeleteError(exc.message); }
      setDeleting(false);
    }
  }
  async function deleteCandidate(item) {
    if (!item?.id || !window.confirm((t.deleteMediaConfirm || 'Move this file to recycle bin?') + `\n${item.filename || item.id}`)) return;
    await moveCandidates([item]);
  }
  async function deleteGroupCandidates(group) {
    if (group.kind !== 'exact' || !group.id || !group.items?.some(item => item.role === 'keep')) return;
    const candidates = (group.items || []).filter(item => item.role === 'candidate' && item.id);
    if (!candidates.length) return;
    if (!window.confirm(`${t.cleanCandidatesConfirm || 'Move all candidate copies in this group to recycle bin?'}\n(${candidates.length})`)) return;
    await moveCandidates(candidates, group.id);
  }
  return (
    <section className="panel">
      <div className="panelHead"><h2>{t.similarityGroups}</h2><div className="panelActions"><button className="panelButton" onClick={() => start('index-similarity')}><Archive size={16} />{t.rebuildSimilarity}</button><button className="panelButton" onClick={refresh}><RefreshCw size={16} />{t.refreshNow || 'Refresh'}</button></div><span>{groups.length}</span></div>
      {deleteError && <p role="alert">{deleteError}</p>}
      {!groups.length ? <Empty label={t.noRows} /> : <div className="similarityGrid">{groups.map(group => <SimilarityCard group={group} key={group.id} onInspect={openMember} onDeleteCandidate={deleting ? null : deleteCandidate} onDeleteGroupCandidates={deleting ? null : deleteGroupCandidates} t={t} />)}</div>}
      {viewerItem && (
        <MediaViewer
          key={selectionKey}
          item={viewerItem}
          detail={viewerDetail}
          loading={viewerLoading}
          error={viewerError}
          reload={reloadSelected}
          onDeleted={() => refresh?.()}
          onPatched={() => {}}
          close={close}
          t={t}
        />
      )}
    </section>
  );
}

export function SimilarityCard({ group, onInspect, onDeleteCandidate, onDeleteGroupCandidates, t }) {
  const candidateCount = (group.items || []).filter(item => item.role === 'candidate' && item.id).length;
  return (
    <article className="similarityCard">
      <div className="similarityHead">
        <strong>{group.kind}</strong>
        <div className="panelActions">
          <span>{group.members}</span>
          {group.kind === 'exact' && group.items?.some(item => item.role === 'keep') && candidateCount > 0 && onDeleteGroupCandidates && (
            <button type="button" className="panelButton dangerButton" onClick={() => onDeleteGroupCandidates(group)}>
              {t?.cleanCandidates || 'Clean low-quality copies'} ({candidateCount})
            </button>
          )}
        </div>
      </div>
      <div className="similarityItems">
        {(group.items || []).slice(0, 4).map(item => (
          <div className="similarityItem" key={item.id}>
            <button type="button" className="similarityInspectBtn" onClick={() => onInspect?.(item)}>
              <img src={`/api/media/${item.id}/thumbnail?v=${THUMBNAIL_REVISION}`} alt={item.filename} loading="lazy" decoding="async" onError={event => { event.currentTarget.style.display = 'none'; }} />
              <div><strong>{item.role}</strong><span>{item.filename}</span></div>
            </button>
            {item.role === 'candidate' && onDeleteCandidate && (
              <button
                type="button"
                className="panelButton dangerButton similarityDeleteBtn"
                onClick={() => onDeleteCandidate(item)}
              >
                {t?.moveToTrash || 'Move to Trash'}
              </button>
            )}
          </div>
        ))}
      </div>
    </article>
  );
}
