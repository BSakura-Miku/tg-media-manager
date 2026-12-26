import { Recovery } from './Recovery.jsx';
import React, { useState, useRef, useEffect, useMemo } from 'react';
import { pageFromLocation, navPages, navGroups, commands } from './navigation.js';
import { DEFAULT_MEDIA_FILTERS, pageHash, appendUniqueMediaItems, missingVisionSwitches } from './appLogic.js';
import { i18n } from './i18n.js';
import { isAbortError, api } from './api.js';
import { MEDIA_PAGE_SIZE, compactSearchParams } from './config.js';
import { Brand, LoginScreen, AppLogo, CommandButton } from './shared.jsx';
import { X, Menu, Search, Bell, LockKeyhole, Grid3X3, Languages, Sun, Moon, RefreshCw } from 'lucide-react';
import { DashboardPanel, WorkflowPanel, CommandGuide, BucketPanel, VisionPanel, SourcePanel } from './Dashboard.jsx';
import { JobsPanel, LogPanel } from './Jobs.jsx';
import { QuickFindPanel } from './QuickFind.jsx';
import { LibraryPanel, RandomFlowPanel } from './Library.jsx';
import { TagGraphPanel } from './TagGraph.jsx';
import { ModelsPanel, SettingsPanel } from './Settings.jsx';
import { DiagnosticsPanel } from './Diagnostics.jsx';
import { AuthorsPanel, FaceGroupsPanel } from './Collections.jsx';
import { LogsPanel } from './Logs.jsx';

export function App() {
  const [statusRevision, refreshStatus] = React.useReducer(value => value + 1, 0);
  const [summary, setSummary] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [active, setActiveState] = useState(pageFromLocation);
  const [navOpen, setNavOpen] = useState(false);
  const [isCompactNav, setIsCompactNav] = useState(() => window.matchMedia('(max-width: 760px)').matches);
  const [busy, setBusy] = useState(false);
  const [selectedJob, setSelectedJob] = useState(null);
  const [jobLog, setJobLog] = useState(null);
  const [query, setQuery] = useState('');
  const [source, setSource] = useState('all');
  const [results, setResults] = useState([]);
  const [mediaResults, setMediaResults] = useState({ total: 0, items: [] });
  const [randomResults, setRandomResults] = useState({ total: 0, items: [] });
  const [mediaFilters, setMediaFilters] = useState(DEFAULT_MEDIA_FILTERS);
  const [savedSearches, setSavedSearches] = useState([]);
  const [similarityResults, setSimilarityResults] = useState({ groups: [] });
  const [tagGraph, setTagGraph] = useState({ nodes: [], edges: [] });
  const [diagnostics, setDiagnostics] = useState(null);
  const [diagnosticsLoading, setDiagnosticsLoading] = useState(false);
  const [authors, setAuthors] = useState([]);
  const [faces, setFaces] = useState([]);
  const [faceSuggestions, setFaceSuggestions] = useState([]);
  const [faceAuthorSuggestions, setFaceAuthorSuggestions] = useState([]);
  const [settings, setSettings] = useState(null);
  const [models, setModels] = useState({ root: '/models', models: [] });
  const [modelDrafts, setModelDrafts] = useState({});
  const [manifestDraft, setManifestDraft] = useState('');
  const [monitor, setMonitor] = useState(null);
  const [directories, setDirectories] = useState([]);
  const [browsePath, setBrowsePath] = useState('/media');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [searchLoading, setSearchLoading] = useState(false);
  const [cancelingJobId, setCancelingJobId] = useState(null);
  const modelDraftDirtyRef = useRef(false);
  const manifestDraftDirtyRef = useRef(false);
  const settingsDirtyRef = useRef(false);
  const savedSettingsRef = useRef(null);
  const requestControllersRef = useRef(new Map());
  const requestSequenceRef = useRef(new Map());
  const diagnosticsInFlightRef = useRef(false);
  const [auth, setAuth] = useState({ enabled: false, authenticated: false, local_only: true, checking: true });
  const [version, setVersion] = useState(null);
  const [theme, setTheme] = useState(() => localStorage.getItem('theme') || 'dark');
  const [language, setLanguage] = useState(() => localStorage.getItem('language') || 'zh-CN');
  const [mediaZoom, setMediaZoom] = useState(() => {
    const value = Number(localStorage.getItem('mediaZoom') || 280);
    return Number.isFinite(value) ? Math.max(180, Math.min(420, value)) : 280;
  });
  const t = i18n[language] || i18n['zh-CN'];

  function setActive(page, { replace = false } = {}) {
    const next = navPages.has(page) ? page : 'quickFind';
    setActiveState(next);
    setNavOpen(false);
    const hash = pageHash(next);
    if (window.location.hash === hash) return;
    const url = `${window.location.pathname}${window.location.search}${hash}`;
    window.history[replace ? 'replaceState' : 'pushState']({ page: next }, '', url);
  }

  async function runLatestRequest(key, request, commit) {
    requestControllersRef.current.get(key)?.abort();
    const controller = new AbortController();
    const sequence = Number(requestSequenceRef.current.get(key) || 0) + 1;
    requestControllersRef.current.set(key, controller);
    requestSequenceRef.current.set(key, sequence);
    try {
      const data = await request(controller.signal);
      if (controller.signal.aborted || requestSequenceRef.current.get(key) !== sequence) return null;
      commit?.(data);
      return data;
    } catch (exc) {
      if (isAbortError(exc) || controller.signal.aborted) return null;
      throw exc;
    } finally {
      if (requestSequenceRef.current.get(key) === sequence) requestControllersRef.current.delete(key);
    }
  }

  function loadSummary() {
    return runLatestRequest('summary', signal => api('/api/summary', { signal }), setSummary);
  }

  function loadJobs() {
    return runLatestRequest('jobs', signal => api('/api/jobs?limit=120', { signal }), data => {
      const rows = data || [];
      setJobs(rows);
      if (selectedJob?.id) {
        const latest = rows.find(job => job.id === selectedJob.id);
        if (latest && latest.status !== selectedJob.status) openJob(latest.id).catch(() => {});
      }
    });
  }

  function loadSavedSearches() {
    return runLatestRequest('saved-searches', signal => api('/api/saved-searches', { signal }), data => setSavedSearches(data || []));
  }

  function loadAuthors() {
    return runLatestRequest('authors', signal => api('/api/authors', { signal }), data => setAuthors(data || []));
  }

  function loadFaces() {
    return runLatestRequest(
      'faces',
      signal => Promise.all([
        api('/api/face-groups', { signal }).catch(exc => { if (isAbortError(exc)) throw exc; return []; }),
        api('/api/face-merge-suggestions', { signal }).catch(exc => { if (isAbortError(exc)) throw exc; return []; }),
        api('/api/face-author-suggestions', { signal }).catch(exc => { if (isAbortError(exc)) throw exc; return []; }),
      ]),
      ([groups, suggestions, authorSuggestions]) => {
        setFaces(groups || []);
        setFaceSuggestions(suggestions || []);
        setFaceAuthorSuggestions(authorSuggestions || []);
      },
    );
  }

  function loadDiagnostics(forceRefresh = false) {
    if (!forceRefresh && diagnosticsInFlightRef.current) return Promise.resolve(null);
    const url = forceRefresh ? '/api/diagnostics?refresh=true' : '/api/diagnostics';
    diagnosticsInFlightRef.current = true;
    setDiagnosticsLoading(true);
    return runLatestRequest('diagnostics', signal => api(url, { signal }), setDiagnostics).finally(() => {
      if (!requestControllersRef.current.has('diagnostics')) {
        diagnosticsInFlightRef.current = false;
        setDiagnosticsLoading(false);
      }
    });
  }

  function loadMonitor() {
    return runLatestRequest('monitor', signal => api('/api/monitor', { signal }), setMonitor);
  }

  function loadSettings({ force = false } = {}) {
    if (settingsDirtyRef.current && !force) return Promise.resolve(null);
    return runLatestRequest('settings', signal => api('/api/settings', { signal }), data => {
      if (settingsDirtyRef.current && !force) return;
      savedSettingsRef.current = data;
      setSettings(data);
      setBrowsePath(data?.media_root || '/media');
    });
  }

  function loadVersion() {
    return runLatestRequest('version', signal => api('/api/version', { signal }), setVersion);
  }

  function updateSettings(value) {
    settingsDirtyRef.current = true;
    setSettings(value);
  }

  function abortInactivePageRequests(page) {
    const pageKeys = new Set(['jobs', 'job-detail', 'saved-searches', 'media-list', 'media-append', 'library-search', 'random-media', 'random-media-append', 'tag-graph', 'similarity', 'models', 'diagnostics', 'authors', 'faces', 'settings', 'monitor', 'directory-browser']);
    const allowed = new Set({
      dashboard: ['jobs', 'media-list', 'tag-graph'],
      jobs: ['jobs', 'job-detail'],
      logs: ['jobs'],
      quickFind: ['saved-searches', 'media-list', 'media-append'],
      library: ['media-list', 'media-append', 'library-search', 'similarity'],
      tagGraph: ['tag-graph'],
      randomFlow: ['random-media', 'random-media-append'],
      models: ['models'],
      diagnostics: ['diagnostics', 'models'],
      authors: ['authors'],
      faces: ['faces'],
      settings: ['settings', 'monitor', 'directory-browser'],
    }[page] || []);
    pageKeys.forEach(key => {
      if (!allowed.has(key)) requestControllersRef.current.get(key)?.abort();
    });
  }

  async function refreshActivePage() {
    if (!auth.authenticated || document.visibilityState === 'hidden') return;
    abortInactivePageRequests(active);
    const tasks = [];
    if (active === 'recovery') refreshStatus();
    else if (active === 'dashboard') tasks.push(loadSummary(), loadJobs(), loadTagGraph(), loadMedia({ limit: 12, offset: 0 }));
    else if (active === 'jobs' || active === 'logs') tasks.push(loadJobs());
    else if (active === 'quickFind') tasks.push(loadSavedSearches(), loadMedia({ ...mediaFilters, limit: MEDIA_PAGE_SIZE, offset: Number(mediaResults.offset || 0) }));
    else if (active === 'library') tasks.push(loadMedia({ ...mediaFilters, limit: MEDIA_PAGE_SIZE, offset: 0 }), loadSimilarity());
    else if (active === 'tagGraph') tasks.push(loadTagGraph());
    else if (active === 'randomFlow' && !(randomResults.items || []).length) tasks.push(loadRandomMedia({ limit: MEDIA_PAGE_SIZE, offset: 0, seed: 0 }));
    else if (active === 'models') tasks.push(loadModels());
    else if (active === 'diagnostics') tasks.push(loadDiagnostics(), loadModels());
    else if (active === 'authors') tasks.push(loadAuthors());
    else if (active === 'faces') tasks.push(loadFaces());
    else if (active === 'settings') tasks.push(loadSettings(), loadMonitor());
    await Promise.all(tasks);
  }

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('theme', theme);
  }, [theme]);

  useEffect(() => {
    localStorage.setItem('language', language);
    document.documentElement.lang = language;
  }, [language]);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [active]);

  useEffect(() => {
    const syncLocation = () => setActiveState(pageFromLocation());
    window.addEventListener('popstate', syncLocation);
    window.addEventListener('hashchange', syncLocation);
    if (!window.location.hash) setActive('quickFind', { replace: true });
    return () => {
      window.removeEventListener('popstate', syncLocation);
      window.removeEventListener('hashchange', syncLocation);
    };
  }, []);

  useEffect(() => {
    localStorage.setItem('mediaZoom', String(mediaZoom));
  }, [mediaZoom]);

  useEffect(() => {
    const query = window.matchMedia('(max-width: 760px)');
    const sync = event => {
      setIsCompactNav(event.matches);
      if (!event.matches) setNavOpen(false);
    };
    query.addEventListener('change', sync);
    return () => query.removeEventListener('change', sync);
  }, []);

  useEffect(() => {
    if (!navOpen) return undefined;
    const previousOverflow = document.body.style.overflow;
    const closeOnEscape = event => {
      if (event.key === 'Escape') setNavOpen(false);
    };
    document.body.style.overflow = 'hidden';
    window.addEventListener('keydown', closeOnEscape);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener('keydown', closeOnEscape);
    };
  }, [navOpen]);

  useEffect(() => {
    const controller = new AbortController();
    api('/api/auth/status', { signal: controller.signal }).then(status => {
      setAuth({ ...status, checking: false });
      loadVersion().catch(() => {});
      if (status.authenticated) {
        loadSummary().catch(exc => setError(exc.message));
      }
    }).catch(exc => { if (!isAbortError(exc)) setError(exc.message); });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!auth.authenticated) return undefined;
    refreshActivePage().catch(exc => { if (!isAbortError(exc)) setError(exc.message); });
    return undefined;
  }, [auth.authenticated, active]);

  useEffect(() => {
    if (!auth.authenticated || !['jobs', 'logs'].includes(active) || !jobs.some(job => ['queued', 'running'].includes(job.status))) return undefined;
    const poll = () => {
      if (document.visibilityState === 'hidden') return;
      loadJobs().then(() => {
        if (active === 'jobs' && selectedJob?.id) openJob(selectedJob.id).catch(() => {});
      }).catch(() => {});
    };
    const id = setInterval(poll, 3000);
    return () => clearInterval(id);
  }, [auth.authenticated, active, selectedJob?.id, jobs.some(job => ['queued', 'running'].includes(job.status))]);

  useEffect(() => {
    if (!auth.authenticated) return undefined;
    const handleVisibility = () => {
      if (document.visibilityState === 'visible') refreshActivePage().catch(() => {});
    };
    document.addEventListener('visibilitychange', handleVisibility);
    return () => document.removeEventListener('visibilitychange', handleVisibility);
  }, [auth.authenticated, active]);

  useEffect(() => () => {
    requestControllersRef.current.forEach(controller => controller.abort());
    requestControllersRef.current.clear();
  }, []);

  async function login(password) {
    setError('');
    try {
      await api('/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password }) });
      const status = await api('/api/auth/status');
      setAuth({ ...status, checking: false });
      await Promise.all([loadVersion(), loadSummary(), loadSavedSearches(), loadMedia()]);
    } catch (exc) {
      setError(exc.message);
      throw exc;
    }
  }

  async function changePassword(currentPassword, newPassword) {
    setError('');
    await api('/api/auth/change-password', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    setMessage(t.passwordChanged);
    const status = await api('/api/auth/status');
    setAuth({ ...status, checking: false });
  }

  async function lockPrivacy() {
    setSelectedJob(null);
    setJobLog(null);
    setQuery('');
    setActive('quickFind');
    if (!auth.enabled) return;
    await api('/api/auth/logout', { method: 'POST' }).catch(() => {});
    const status = await api('/api/auth/status').catch(() => ({ enabled: true, authenticated: false, local_only: true }));
    setAuth(status);
  }

  async function start(command) {
    if (command.startsWith('vlm-tag-') && !window.confirm(t.confirmVlm)) return;
    if (command.startsWith('workflow-')) {
      const ok = window.confirm(t.workflowConfirm);
      if (!ok) return;
    }
    if (command.startsWith('apply') && command !== 'apply-face-groups-dry-run') {
      const ok = window.confirm(command === 'apply-include-review' ? t.applyAllConfirm : t.applyConfirm);
      if (!ok) return;
    }
    setBusy(true);
    setError('');
    setMessage('');
    try {
      const created = await api('/api/jobs', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ command }) });
      await loadJobs();
      await openJob(created.id);
      setActive('jobs');
    } catch (exc) {
      setError(exc.message);
    } finally {
      setBusy(false);
    }
  }

  async function openJob(id) {
    return runLatestRequest(
      'job-detail',
      signal => Promise.all([api(`/api/jobs/${id}`, { signal }), api(`/api/jobs/${id}/log`, { signal })]),
      ([job, log]) => {
        setSelectedJob(job);
        setJobLog(log);
      },
    );
  }

  async function cancelJob(id) {
    const ok = window.confirm(language === 'zh-CN' ? '停止当前任务？已写入的缓存会保留，下次可以继续。' : 'Stop this job? Completed cache files will be kept and can be resumed later.');
    if (!ok) return;
    setCancelingJobId(id);
    setError('');
    try {
      await api(`/api/jobs/${id}/cancel`, { method: 'POST' });
      setMessage(t.cancelRequested);
      await loadJobs();
      await openJob(id);
    } catch (exc) {
      setError(exc.message);
    } finally {
      setCancelingJobId(null);
    }
  }

  async function runSearch(event) {
    event?.preventDefault();
    return performSearch(query, source);
  }

  async function performSearch(nextQuery, nextSource) {
    setError('');
    setSearchLoading(true);
    try {
      const data = await runLatestRequest('library-search', signal => api(`/api/search?q=${encodeURIComponent(nextQuery)}&source=${encodeURIComponent(nextSource)}&limit=200`, { signal }));
      if (!data) return;
      setResults(data.results);
      setActive('library');
    } catch (exc) {
      setError(exc.message);
    } finally {
      setSearchLoading(false);
    }
  }

  async function loadMedia(params = {}) {
    const filters = {
      q: params.q ?? '',
      media_type: params.media_type ?? 'all',
      tag: params.tag ?? '',
      author: params.author ?? '',
      face_group: params.face_group ?? '',
      favorite: params.favorite ?? '',
      has_subtitles: params.has_subtitles ?? '',
      min_duration: params.min_duration ?? '',
      max_duration: params.max_duration ?? '',
      resolution: params.resolution ?? '',
      semantic: params.semantic ?? '',
    };
    const search = compactSearchParams({
      q: filters.q,
      media_type: filters.media_type,
      tag: filters.tag,
      author: filters.author,
      face_group: filters.face_group,
      favorite: filters.favorite,
      has_subtitles: filters.has_subtitles,
      min_duration: filters.min_duration,
      max_duration: filters.max_duration,
      resolution: filters.resolution,
      semantic: filters.semantic ? 'true' : '',
      randomize: params.randomize ? 'true' : '',
      seed: String(params.seed || 0),
      limit: String(params.limit || MEDIA_PAGE_SIZE),
      offset: String(params.offset || 0),
    });
    if (!params.append) setMediaFilters(filters);
    const requestKey = params.append ? 'media-append' : 'media-list';
    const data = await runLatestRequest(requestKey, signal => api(`/api/media?${search.toString()}`, { signal }));
    if (!data) return null;
    if (params.append) {
      const preview = appendUniqueMediaItems(mediaResults.items, data.items);
      setMediaResults(current => {
        const merged = appendUniqueMediaItems(current.items, data.items);
        return { ...data, items: merged.items };
      });
      return { ...data, added_count: preview.addedCount };
    }
    const page = { ...data, offset: Number(params.offset || 0) };
    setMediaResults(page);
    return page;
  }

  async function loadRandomMedia(params = {}) {
    if (!params.append) requestControllersRef.current.get('random-media-append')?.abort();
    const search = compactSearchParams({
      q: params.q || '',
      media_type: params.media_type || 'all',
      tag: params.tag || '',
      author: params.author || '',
      face_group: params.face_group || '',
      favorite: params.favorite || '',
      has_subtitles: params.has_subtitles || '',
      min_duration: params.min_duration || '',
      max_duration: params.max_duration || '',
      resolution: params.resolution || '',
      randomize: 'true',
      seed: String(params.seed || 0),
      after_id: params.append ? randomResults.items?.at(-1)?.id : undefined,
      limit: String(params.limit || MEDIA_PAGE_SIZE),
      offset: String(params.offset || 0),
    });
    const requestKey = params.append ? 'random-media-append' : 'random-media';
    const data = await runLatestRequest(requestKey, signal => api(`/api/media?${search.toString()}`, { signal }));
    if (!data) return null;
    if (params.append) {
      const preview = appendUniqueMediaItems(randomResults.items, data.items);
      setRandomResults(current => {
        const merged = appendUniqueMediaItems(current.items, data.items);
        return { ...data, items: merged.items };
      });
      return { ...data, added_count: preview.addedCount };
    } else {
      setRandomResults({ ...data, offset: Number(params.offset || 0) });
    }
    return { ...data, offset: Number(params.offset || 0) };
  }

  function removeMediaFromLists(mediaId) {
    const remove = current => {
      const items = (current.items || []).filter(item => item.id !== mediaId);
      const delta = (current.items || []).length - items.length;
      return { ...current, items, total: Math.max(0, Number(current.total || 0) - delta) };
    };
    setMediaResults(remove);
    setRandomResults(remove);
  }

  function patchMediaInLists(media) {
    if (!media?.id) return;
    const patch = current => ({
      ...current,
      items: (current.items || []).map(item => item.id === media.id ? { ...item, ...media } : item),
    });
    setMediaResults(patch);
    setRandomResults(patch);
  }

  async function openFilteredMedia(filters) {
    await loadMedia({ ...DEFAULT_MEDIA_FILTERS, ...filters, limit: 100, offset: 0 });
    setActive('library');
  }

  async function loadTagGraph(params = {}) {
    const search = new URLSearchParams({
      limit_nodes: String(params.limit_nodes || 90),
      limit_edges: String(params.limit_edges || 220),
      min_edge: String(params.min_edge || 2),
    });
    return runLatestRequest('tag-graph', signal => api(`/api/tags/graph?${search.toString()}`, { signal }), setTagGraph);
  }

  async function loadSimilarity() {
    return runLatestRequest('similarity', signal => api('/api/media/similarity-groups?limit=80', { signal }), setSimilarityResults);
  }

  async function loadModels() {
    return runLatestRequest('models', signal => api('/api/models', { signal }), data => {
      setModels(data);
      if (!manifestDraftDirtyRef.current) setManifestDraft(data?.manifest_url || '');
      if (!modelDraftDirtyRef.current) setModelDrafts(Object.fromEntries((data?.models || []).map(model => [model.id, { url: model.source_url || '', sha256: model.sha256 || '' }])));
    });
  }

  async function saveSearch(name, filters) {
    setError('');
    const saved = await api('/api/saved-searches', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, filters }),
    });
    setSavedSearches(current => [saved, ...current]);
    return saved;
  }

  async function deleteSavedSearch(searchId) {
    setError('');
    await api(`/api/saved-searches/${searchId}`, { method: 'DELETE' });
    setSavedSearches(current => current.filter(item => item.id !== searchId));
  }

  async function saveSettings(next) {
    setError('');
    setMessage('');
    try {
      const encoders = ['openclip_model', 'openclip_pretrained', 'openclip_strong_model', 'openclip_strong_pretrained'];
      if (encoders.some(key => next[key] !== savedSettingsRef.current?.[key])) {
        const missing = missingVisionSwitches(await api('/api/models'), next);
        if (missing.length && !window.confirm([t.missingVisionSwitch, ...missing].join('\n'))) return;
      }
      const saved = await api('/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(next) });
      savedSettingsRef.current = saved;
      setSettings(saved);
      settingsDirtyRef.current = false;
      setLanguage(saved.language || language);
      setMessage(t.settingsSaved);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function browse(path) {
    setError('');
    try {
      const data = await runLatestRequest('directory-browser', signal => api(`/api/directories?path=${encodeURIComponent(path)}`, { signal }));
      if (!data) return;
      setBrowsePath(data.path);
      setDirectories(data.directories || []);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function nameFace(faceGroup, actorName) {
    if (!actorName.trim()) return;
    setError('');
    try {
      await api('/api/face-groups/name', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ face_group: faceGroup, actor_name: actorName.trim() }) });
      await loadFaces();
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function mergeFace(sourceGroup, targetGroup) {
    if (!sourceGroup || !targetGroup || sourceGroup === targetGroup) return;
    const ok = window.confirm(`${sourceGroup} -> ${targetGroup}`);
    if (!ok) return;
    setError('');
    try {
      await api('/api/face-groups/merge', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ source_group: sourceGroup, target_group: targetGroup }) });
      await loadFaces();
      setMessage(`${sourceGroup} -> ${targetGroup}`);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function mergeNamedFaces(actorName = '') {
    const ok = window.confirm(t.mergeSameNameConfirm);
    if (!ok) return;
    setError('');
    try {
      await api('/api/face-groups/merge-named', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actor_name: actorName }) });
      await loadFaces();
      setMessage(t.mergeSameNameDone);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function renameAuthor(oldName, newName) {
    if (!oldName || !newName.trim() || oldName === newName.trim()) return;
    const ok = window.confirm(`${oldName} -> ${newName.trim()}`);
    if (!ok) return;
    setError('');
    try {
      await api('/api/authors/rename', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ old_name: oldName, new_name: newName.trim() }) });
      await loadAuthors();
      setMessage(`${oldName} -> ${newName.trim()}`);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function excludeAuthor(actorName) {
    const ok = window.confirm(`${t.excludeAuthor}: ${actorName}`);
    if (!ok) return;
    setError('');
    try {
      await api('/api/authors/exclude', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ actor_name: actorName }) });
      await loadAuthors();
      setMessage(`${t.excludeAuthor}: ${actorName}`);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function syncAuthors() {
    setError('');
    try {
      await api('/api/authors/sync', { method: 'POST' });
      await loadAuthors();
      setMessage(t.syncAuthorsDone);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function pullModel(modelId) {
    const command = `model-pull-${modelId}`;
    await start(command);
  }

  async function saveModelSource(modelId, draft) {
    setError('');
    try {
      const data = await api('/api/models/source', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ model_id: modelId, url: draft?.url || '', sha256: draft?.sha256 || '' }),
      });
      modelDraftDirtyRef.current = false;
      setModels(data);
      setMessage(t.modelSourceSaved);
      await loadModels();
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function saveManifestSource(url) {
    setError('');
    try {
      const data = await api('/api/models/manifest-source', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: url || '' }),
      });
      manifestDraftDirtyRef.current = false;
      setModels(data);
      setManifestDraft(data?.manifest_url || '');
      setMessage(t.modelSourceSaved);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function deleteModel(modelId) {
    const ok = window.confirm(t.deleteModelConfirm);
    if (!ok) return;
    setError('');
    try {
      await api(`/api/models/${encodeURIComponent(modelId)}`, { method: 'DELETE' });
      await loadModels();
      setMessage(t.cacheDeleted);
    } catch (exc) {
      setError(exc.message);
    }
  }

  async function checkMonitorNow() {
    setError('');
    try {
      await api('/api/monitor/check', { method: 'POST' });
      setMessage(t.checkNow);
      await loadMonitor();
    } catch (exc) {
      setError(exc.message);
    }
  }

  const top = summary?.top || {};
  const applied = summary?.applied || { rows: 0, status: {} };
  const leftovers = summary?.source_leftovers || {};
  const vision = summary?.vision || {};
  const analysis = summary?.analysis || {};
  const hasRunning = useMemo(() => jobs.some(job => job.status === 'running' || job.status === 'queued'), [jobs]);
  const pageDescription = {
    dashboard: t.workbenchHint,
    quickFind: t.quickFindHint,
    library: t.libraryHelp,
    randomFlow: t.randomMedia,
    authors: t.authorHint,
    faces: t.faceMergeSuggestions,
    tagGraph: t.tagGraphHelp,
    models: t.modelHint,
    diagnostics: t.diagnosticsHint,
    jobs: t.jobHistoryHint,
    logs: t.latestFirst,
    settings: t.privacyCopy,
  }[active] || '';

  if (auth.checking) return <main className="loginShell"><section className="loginPanel"><Brand version={version} t={t} /><p>{t.loading}</p></section></main>;
  if (auth.enabled && !auth.authenticated) {
    return <LoginScreen login={login} error={error} theme={theme} setTheme={setTheme} t={t} version={version} />;
  }

  return (
    <main className={navOpen ? 'navOpen' : ''}>
      <div className="mobileTopBar">
        <button className="mobileMenuButton" type="button" aria-label={navOpen ? t.closeMenu : t.openMenu} aria-controls="app-navigation" aria-expanded={navOpen} onClick={() => setNavOpen(current => !current)}>
          {navOpen ? <X size={22} /> : <Menu size={22} />}
        </button>
        <AppLogo size={34} />
        <div><strong>TG Media Manager</strong><span>{t[active] || t.title}</span></div>
      </div>
      <button className="navScrim" type="button" aria-label={t.closeMenu} tabIndex={navOpen ? 0 : -1} onClick={() => setNavOpen(false)} />
      <aside id="app-navigation" className="appSidebar" aria-hidden={isCompactNav && !navOpen} inert={isCompactNav && !navOpen}>
        <Brand version={version} t={t} />
        <nav aria-label={t.title}>
          {navGroups.map(([groupKey, items]) => (
            <div className="navGroup" key={groupKey}>
              <span className="navGroupLabel">{t[groupKey]}</span>
              {items.map(([id, labelKey, Icon]) => <button className={active === id ? 'active' : ''} aria-current={active === id ? 'page' : undefined} key={id} onClick={() => setActive(id)}><Icon size={16} /> {t[labelKey]}</button>)}
            </div>
          ))}
        </nav>
        {summary?.root && (
          <div className="sidebarFooter">
            <strong>{t.localOnly || 'Local library'}</strong>
            <span>{summary.root}{summary.output_root && summary.output_root !== summary.root ? ` → ${summary.output_root}` : ''}</span>
          </div>
        )}
      </aside>

      <section className="content">
        <header>
          <div className="pageTitle">
            <h1>{t[active] || t.title}</h1>
            {pageDescription && <p>{pageDescription}</p>}
          </div>
          <div className="headerActions">
            <button className="iconButton" title={t.lockAction} aria-label={t.lockAction} onClick={lockPrivacy}><LockKeyhole size={17} /></button>
            <button className="iconButton" onClick={() => setLanguage(language === 'zh-CN' ? 'en' : 'zh-CN')} title={t.language} aria-label={t.language}><Languages size={17} /></button>
            <button className="iconButton" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} title="Theme" aria-label="Theme">{theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}</button>
            <button className="iconButton" onClick={() => refreshActivePage().catch(exc => setError(exc.message))} title="Refresh" aria-label="Refresh"><RefreshCw size={17} /></button>
          </div>
        </header>

        {error && <div className="alert" role="alert">{error}</div>}
        {message && <div className="notice" aria-live="polite">{message}</div>}

        {active === 'recovery' && <Recovery revision={statusRevision} reload={refreshStatus} t={t} />}
        {active === 'dashboard' && (
          <>
            <DashboardPanel
              summary={summary}
              jobs={jobs}
              mediaResults={mediaResults}
              tagGraph={tagGraph}
              loadMedia={loadMedia}
              onDeleted={removeMediaFromLists}
              onPatched={patchMediaInLists}
              openJob={openJob}
              setActive={setActive}
              t={t}
            />
            <WorkflowPanel t={t} start={start} busy={busy} />
            <details className="panel advancedPanel">
              <summary><span>{t.advancedCommands}</span><small>{t.commandGuide}</small></summary>
              <CommandGuide t={t} />
              <div className="panelHead"><h2>{t.runJobs}</h2><span>{busy ? t.starting : hasRunning ? t.running : t.ready}</span></div>
              <div className="commandGrid">{commands.map(([command, label, Icon, help]) => <CommandButton key={command} command={command} label={label} Icon={Icon} help={help} busy={busy} start={start} t={t} />)}</div>
            </details>
            <section className="twoCol"><BucketPanel title={t.keywordBuckets} rows={summary?.keywords || []} /><VisionPanel vision={vision} t={t} /><SourcePanel leftovers={leftovers} title={t.sourceLeftovers} /></section>
          </>
        )}

        {active === 'jobs' && <section className="twoCol jobsLayout"><JobsPanel jobs={jobs} selectedJobId={selectedJob?.id} openJob={openJob} t={t} /><LogPanel selectedJob={selectedJob} jobLog={jobLog} start={start} cancelJob={cancelJob} cancelingJobId={cancelingJobId} hasRunning={hasRunning} busy={busy} setActive={setActive} t={t} /></section>}
        {active === 'quickFind' && <QuickFindPanel mediaResults={mediaResults} mediaFilters={mediaFilters} savedSearches={savedSearches} saveSearch={saveSearch} deleteSavedSearch={deleteSavedSearch} loadMedia={loadMedia} onDeleted={removeMediaFromLists} onPatched={patchMediaInLists} mediaZoom={mediaZoom} setMediaZoom={setMediaZoom} t={t} />}
        {active === 'library' && <LibraryPanel results={results} mediaResults={mediaResults} mediaFilters={mediaFilters} similarityResults={similarityResults} loadMedia={loadMedia} loadSimilarity={loadSimilarity} start={start} performSearch={performSearch} source={source} query={query} searchLoading={searchLoading} setQuery={setQuery} setSource={setSource} onDeleted={removeMediaFromLists} onPatched={patchMediaInLists} mediaZoom={mediaZoom} setMediaZoom={setMediaZoom} t={t} />}
        {active === 'tagGraph' && <TagGraphPanel graph={tagGraph} loadTagGraph={loadTagGraph} openFilteredMedia={openFilteredMedia} t={t} />}
        {active === 'randomFlow' && <RandomFlowPanel mediaResults={randomResults} loadRandomMedia={loadRandomMedia} onDeleted={removeMediaFromLists} onPatched={patchMediaInLists} mediaZoom={mediaZoom} setMediaZoom={setMediaZoom} t={t} />}
        {active === 'models' && <ModelsPanel catalog={models} drafts={modelDrafts} setDrafts={setModelDrafts} manifestDraft={manifestDraft} setManifestDraft={setManifestDraft} modelDraftDirtyRef={modelDraftDirtyRef} manifestDraftDirtyRef={manifestDraftDirtyRef} saveModelSource={saveModelSource} saveManifestSource={saveManifestSource} pullModel={pullModel} deleteModel={deleteModel} start={start} busy={busy || hasRunning} t={t} />}
        {active === 'diagnostics' && <DiagnosticsPanel diagnostics={diagnostics} loading={diagnosticsLoading} refresh={loadDiagnostics} start={start} busy={busy || hasRunning} t={t} />}
        {active === 'authors' && <AuthorsPanel authors={authors} renameAuthor={renameAuthor} excludeAuthor={excludeAuthor} syncAuthors={syncAuthors} onDeleted={removeMediaFromLists} onPatched={patchMediaInLists} mediaZoom={mediaZoom} t={t} />}
        {active === 'faces' && <FaceGroupsPanel faces={faces} suggestions={faceSuggestions} authorSuggestions={faceAuthorSuggestions} start={start} busy={busy || hasRunning} nameFace={nameFace} mergeFace={mergeFace} mergeNamedFaces={mergeNamedFaces} onDeleted={removeMediaFromLists} onPatched={patchMediaInLists} mediaZoom={mediaZoom} t={t} />}
        {active === 'logs' && <LogsPanel jobs={jobs} applied={applied} openJob={openJob} setActive={setActive} t={t} />}
        {active === 'settings' && <SettingsPanel settings={settings} setSettings={updateSettings} saveSettings={saveSettings} changePassword={changePassword} browse={browse} directories={directories} browsePath={browsePath} setBrowsePath={setBrowsePath} monitor={monitor} checkMonitorNow={checkMonitorNow} t={t} />}
      </section>
    </main>
  );
}
