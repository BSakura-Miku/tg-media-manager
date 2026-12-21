import React, { useState, useRef, useEffect } from 'react';
import { DEFAULT_MEDIA_FILTERS, addRecentSearch, buildQuickFindPreset, buildFreshQuickFindPreset, extractQuickFindAutoFilters } from './appLogic.js';
import { api } from './api.js';
import { compactSearchParams, MEDIA_PAGE_SIZE } from './config.js';
import { MediaZoomControl, PaginationControls } from './GridControls.jsx';
import { Search, Save, XCircle } from 'lucide-react';
import { prettyNumber } from './shared.jsx';
import { MediaGrid } from './MediaGrid.jsx';

export function QuickFindPanel({ mediaResults, mediaFilters, savedSearches, saveSearch, deleteSavedSearch, loadMedia, onDeleted, onPatched, mediaZoom, setMediaZoom, t }) {
  const [filters, setFilters] = useState({ ...DEFAULT_MEDIA_FILTERS, semantic: 'true', ...(mediaFilters || {}) });
  const filtersRef = useRef(filters);
  const appliedFiltersRef = useRef(filters);
  const autoFiltersRef = useRef({ min_duration: '', resolution: '', tag: '' });
  const [saveName, setSaveName] = useState('');
  const [loading, setLoading] = useState(false);
  const [panelError, setPanelError] = useState('');
  const [saving, setSaving] = useState(false);
  const [pageOffset, setPageOffset] = useState(0);
  const [parsed, setParsed] = useState(null);
  const [understanding, setUnderstanding] = useState(null);
  const pageTopRef = useRef(null);
  const [recentSearches, setRecentSearches] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem('recentSmartSearches') || '[]');
    } catch {
      return [];
    }
  });
  useEffect(() => {
    const text = String(filters.q || '').trim();
    if (!text) {
      setParsed(null);
      setUnderstanding(null);
      return undefined;
    }
    const controller = new AbortController();
    const id = setTimeout(() => {
      api(`/api/search/parse?${compactSearchParams({ q: text })}`, { signal: controller.signal })
        .then(data => {
          setParsed(data.parsed || data.understanding?.parsed || null);
          setUnderstanding(data.understanding || null);
        })
        .catch(exc => {
          if (exc.name !== 'AbortError') {
            setParsed(null);
            setUnderstanding(null);
          }
        });
    }, 220);
    return () => {
      clearTimeout(id);
      controller.abort();
    };
  }, [filters.q]);
  function rememberSearch(text) {
    const trimmed = String(text || '').trim();
    if (!trimmed) return;
    setRecentSearches(current => {
      const next = addRecentSearch(current, trimmed);
      localStorage.setItem('recentSmartSearches', JSON.stringify(next));
      return next;
    });
  }
  function replaceFilters(next) {
    filtersRef.current = next;
    setFilters(next);
  }
  function effectiveFilters(base = filters) {
    const p = parsed || {};
    return {
      ...base,
      media_type: base.media_type && base.media_type !== 'all' ? base.media_type : (p.media_type || base.media_type || 'all'),
      tag: base.tag || '',
      author: base.author || p.author || '',
      face_group: base.face_group || p.face_group || '',
      favorite: base.favorite || p.favorite || '',
      has_subtitles: base.has_subtitles || p.has_subtitles || '',
      min_duration: base.min_duration || p.min_duration || '',
      max_duration: base.max_duration || p.max_duration || '',
      resolution: base.resolution || p.resolution || '',
      semantic: base.semantic || 'true',
    };
  }
  async function run(event) {
    event?.preventDefault();
    setPanelError('');
    setLoading(true);
    try {
      const next = effectiveFilters();
      replaceFilters(next);
      appliedFiltersRef.current = next;
      rememberSearch(next.q);
      setPageOffset(0);
      await loadMedia({ ...next, limit: MEDIA_PAGE_SIZE, offset: 0 });
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      setLoading(false);
    }
  }
  function update(key, value) {
    if (key === 'min_duration' || key === 'resolution' || key === 'tag') {
      autoFiltersRef.current = { ...autoFiltersRef.current, [key]: '' };
    }
    setFilters(current => {
      const next = { ...current, [key]: value };
      filtersRef.current = next;
      return next;
    });
  }
  function applySemanticPreset(value, base = filtersRef.current) {
    const next = buildQuickFindPreset(value, base, autoFiltersRef.current);
    autoFiltersRef.current = extractQuickFindAutoFilters(value);
    replaceFilters(next);
    return next;
  }
  async function runPreset(value) {
    const next = buildFreshQuickFindPreset(value);
    autoFiltersRef.current = extractQuickFindAutoFilters(value);
    replaceFilters(next);
    appliedFiltersRef.current = next;
    setPanelError('');
    setLoading(true);
    try {
      rememberSearch(next.q);
      setPageOffset(0);
      await loadMedia({ ...next, limit: MEDIA_PAGE_SIZE, offset: 0 });
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      setLoading(false);
    }
  }
  async function saveCurrentSearch() {
    const name = saveName.trim() || [filters.q, filters.tag, filters.author, filters.face_group].filter(Boolean).join(' / ') || t.savedSearch;
    setSaving(true);
    setPanelError('');
    try {
      await saveSearch(name, effectiveFilters());
      setSaveName('');
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      setSaving(false);
    }
  }
  async function loadPage(nextOffset) {
    setPanelError('');
    setLoading(true);
    try {
      const next = appliedFiltersRef.current;
      const data = await loadMedia({ ...next, limit: MEDIA_PAGE_SIZE, offset: nextOffset });
      if (!data) return;
      setPageOffset(nextOffset);
      requestAnimationFrame(() => pageTopRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }));
    } catch (exc) {
      setPanelError(exc.message);
    } finally {
      setLoading(false);
    }
  }
  const shortcuts = [
    '找 10 分钟以上 室内 制服 露脸的视频',
    '找 4K COS 角色 图片',
    '有字幕的视频',
    '自拍露脸 黑丝白丝',
    '户外 露出 短视频',
  ];
  const parsedItems = parsed?.explain || [];
  const intent = understanding?.intent || {};
  const intentGroups = [
    [t.intentMust, intent.must || [], 'must'],
    [t.intentPrefer, intent.prefer || [], 'prefer'],
    [t.intentExclude, intent.exclude || [], 'exclude'],
    [t.intentExclude, intent.exclude_terms || [], 'exclude'],
  ].filter(([, values]) => values.length);
  return (
    <section className="galleryHeroPanel quickFindPanel smartSearchPanel" ref={pageTopRef}>
      <div className="panelHead smartHero">
        <div><h2>{t.quickFindTitle}</h2><p>{t.quickFindHint}</p></div>
        <MediaZoomControl value={mediaZoom} setValue={setMediaZoom} t={t} />
      </div>
      <form className="quickFindForm smartSearchForm" onSubmit={run}>
        <input className="quickFindInput" value={filters.q} onChange={event => applySemanticPreset(event.target.value)} placeholder={t.mediaSearch} autoComplete="off" />
        <button type="submit" disabled={loading}><Search size={16} />{loading ? t.loadingMore : t.searchNow}</button>
      </form>
      <div className="smartSearchMeta">
        <label className="inlineCheck"><input type="checkbox" checked={!!filters.semantic} onChange={event => update('semantic', event.target.checked ? 'true' : '')} />{t.semanticMode}</label>
        <span>{t.semanticFallbackHint}</span>
      </div>
      {(!!parsedItems.length || !!intentGroups.length) && <div className="parsedBox aiUnderstandingBox">
        <div className="aiUnderstandingHead">
          <strong>{t.aiUnderstanding}</strong>
          {understanding?.provider && <span>{t.intentProvider}: {understanding.provider}</span>}
          {typeof understanding?.confidence === 'number' && <span>{t.intentConfidence}: {Math.round(understanding.confidence * 100)}%</span>}
        </div>
        {!!parsedItems.length && <div className="aiIntentLine"><b>{t.understoodQuery}</b>{parsedItems.map(item => <span key={item}>{item}</span>)}</div>}
        {intentGroups.map(([label, values, kind], index) => (
          <div className={`aiIntentLine ${kind}`} key={`${label}-${kind}-${index}`}>
            <b>{label}</b>
            {values.map(item => <span key={`${label}-${item}`}>{item}</span>)}
          </div>
        ))}
      </div>}
      <div className="quickChips suggestionChips">
        {shortcuts.map(value => <button key={value} type="button" disabled={loading} onClick={() => runPreset(value)}>{value}</button>)}
      </div>
      <details className="quickAdvanced">
        <summary>{t.advancedFilters}</summary>
        <div className="quickFindForm compactFilters">
          <select value={filters.media_type} onChange={event => update('media_type', event.target.value)}>
            <option value="all">{t.allMedia}</option>
            <option value="photo">{t.photosOnly}</option>
            <option value="video">{t.videosOnly}</option>
          </select>
          <input value={filters.tag} onChange={event => update('tag', event.target.value)} placeholder={t.tags} />
          <input value={filters.author} onChange={event => update('author', event.target.value)} placeholder={t.authorName} />
          <input value={filters.face_group} onChange={event => update('face_group', event.target.value)} placeholder={t.faceGroupFilter} />
          <select value={filters.favorite} onChange={event => update('favorite', event.target.value)}>
            <option value="">{t.favoriteAny}</option>
            <option value="true">{t.favoriteOnly}</option>
            <option value="false">{t.favoriteExclude}</option>
          </select>
          <select value={filters.has_subtitles} onChange={event => update('has_subtitles', event.target.value)}>
            <option value="">{t.subtitleAny}</option>
            <option value="true">{t.subtitleOnly}</option>
            <option value="false">{t.subtitleMissing}</option>
          </select>
          <input type="number" min="0" value={filters.min_duration} onChange={event => update('min_duration', event.target.value)} placeholder={t.minDurationSeconds} />
          <input type="number" min="0" value={filters.max_duration} onChange={event => update('max_duration', event.target.value)} placeholder={t.maxDurationSeconds} />
          <input value={filters.resolution} onChange={event => update('resolution', event.target.value)} placeholder={t.resolutionFilter} />
        </div>
      </details>
      <div className="savedSearchBox">
        <div className="saveSearchForm">
          <input value={saveName} onChange={event => setSaveName(event.target.value)} placeholder={t.savedSearchName} />
          <button className="panelButton" type="button" disabled={saving} onClick={saveCurrentSearch}><Save size={16} />{t.saveSearch}</button>
        </div>
        {!!recentSearches.length && <div className="savedSearchList recentSearchList"><strong>{t.recentSearches}</strong>
          {recentSearches.map(item => <button type="button" className="recentSearchChip" key={item} disabled={loading} onClick={() => runPreset(item)}>{item}</button>)}
        </div>}
        {!!savedSearches?.length && <div className="savedSearchList">
          {savedSearches.map(item => (
            <span className="savedSearchChip" key={item.id}>
              <button type="button" onClick={() => { const next = { ...DEFAULT_MEDIA_FILTERS, ...(item.filters || {}) }; autoFiltersRef.current = { min_duration: '', resolution: '', tag: '' }; replaceFilters(next); appliedFiltersRef.current = next; setPageOffset(0); loadMedia({ ...next, limit: MEDIA_PAGE_SIZE, offset: 0 }).catch(exc => setPanelError(exc.message)); }}>{item.name}</button>
              <button type="button" title={t.deleteSavedSearch} aria-label={t.deleteSavedSearch} onClick={() => deleteSavedSearch(item.id).catch(exc => setPanelError(exc.message))}><XCircle size={13} /></button>
            </span>
          ))}
        </div>}
      </div>
      {panelError && <div className="alert compact" role="alert">{panelError}</div>}
      <div className="panelHead compactHead"><h2>{t.searchResults}</h2><span>{prettyNumber(mediaResults.total || 0)}</span></div>
      <MediaGrid items={mediaResults.items || []} onDeleted={onDeleted} onPatched={onPatched} mediaZoom={mediaZoom} t={t} />
      <PaginationControls offset={Number(mediaResults.offset ?? pageOffset)} total={mediaResults.total || 0} pageSize={MEDIA_PAGE_SIZE} busy={loading} onPage={loadPage} t={t} />
    </section>
  );
}
