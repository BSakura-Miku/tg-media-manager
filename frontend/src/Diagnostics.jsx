import { RefreshCw, Camera, Search, XCircle } from 'lucide-react';
import { Empty, prettyNumber } from './shared.jsx';
import { api } from './api.js';
import { diagnosticsBucketMeta } from './appLogic.js';
import { MediaGrid } from './MediaGrid.jsx';
import { ModalPortal } from './MediaViewer.jsx';
import React, { useState } from 'react';

export function DiagnosticsPanel({ diagnostics, loading = false, refresh, start, busy, t }) {
  const coverage = diagnostics?.coverage || [];
  const recommendations = diagnostics?.recommendations || [];
  const thumb = diagnostics?.thumbnail_health || {};
  const privacy = diagnostics?.privacy || {};
  const missingModels = diagnostics?.models?.missing || [];
  const failures = diagnostics?.recent_failed_jobs || [];
  const [inspectBucket, setInspectBucket] = useState(null);
  const [inspectData, setInspectData] = useState(null);
  const [inspectLoading, setInspectLoading] = useState(false);
  const [inspectError, setInspectError] = useState('');
  async function openBucket(idOrBucket, fallbackTitle) {
    const meta = diagnosticsBucketMeta(idOrBucket);
    const bucket = meta?.bucket || idOrBucket;
    const title = t.locale === 'zh-CN' ? (meta?.labelZh || fallbackTitle) : (meta?.labelEn || fallbackTitle);
    setInspectBucket({ bucket, title });
    setInspectLoading(true);
    setInspectError('');
    try {
      const data = await api(`/api/diagnostics/bucket/${encodeURIComponent(bucket)}?limit=80`);
      setInspectData(data);
    } catch (exc) {
      setInspectError(exc.message || String(exc));
      setInspectData(null);
    } finally {
      setInspectLoading(false);
    }
  }
  return (
    <>
      <section className="panel diagnosticsHero">
        <div>
          <h2>{t.diagnosticsTitle}</h2>
          <p>{t.diagnosticsHint}</p>
        </div>
        <button className="panelButton" disabled={loading} onClick={() => refresh(true)}><RefreshCw size={16} />{loading ? t.loadingMore : (t.refreshNow || 'Refresh')}</button>
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.localRuntimeStatus}</h2><span>{diagnostics ? (privacy.local_only ? t.localOnly : 'remote') : (loading ? t.loadingMore : '-')}</span></div>
        <div className="diagnosticsGrid">
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.mediaRoot}</strong><span>{privacy.media_root || diagnostics?.root || '-'}</span></div><p>{t.localOnly}</p></article>
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.databasePath}</strong><span>{privacy.database_path || '-'}</span></div><p>SQLite / WAL</p></article>
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.modelRoot}</strong><span>{privacy.model_root || '/models'}</span></div><p>{t.modelHint}</p></article>
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.remoteModels}</strong><span>{privacy.remote_models_enabled ? 'on' : 'off'}</span></div><p>{t.privacyCopy}</p></article>
        </div>
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.coverage}</h2><span>{diagnostics?.generated_at || '-'}</span></div>
        {!coverage.length ? (loading ? <div className="hintBox compact"><span>{t.loadingMore}</span></div> : <Empty label={t.noRows} />) : <div className="diagnosticsGrid">
          {coverage.map(item => {
            const bucketMeta = diagnosticsBucketMeta(item.id);
            const missingCount = Math.max(0, Number(item.total || 0) - Number(item.ready || 0));
            return (
              <article className="diagnosticCard" key={item.id}>
                <div className="diagnosticTop"><strong>{item.label}</strong><span>{item.percent}%</span></div>
                <div className="coverageTrack"><i style={{ width: `${item.percent}%` }} /></div>
                <p>{prettyNumber(item.ready)} / {prettyNumber(item.total)}</p>
                <div className="diagnosticActions">
                  {item.action && <button className="panelButton" disabled={busy} onClick={() => start(item.action)}>{t.runAction}: {t.commandNames?.[item.action] || item.action}</button>}
                  {bucketMeta && missingCount > 0 && <button type="button" className="panelButton" onClick={() => openBucket(item.id, item.label)}><Search size={14} />{t.inspectMissing || 'Inspect'}</button>}
                </div>
              </article>
            );
          })}
        </div>}
      </section>
      <section className="panel">
        <div className="panelHead">
          <div><h2>{t.thumbnailHealth}</h2><p>{t.thumbnailHealthHint}</p></div>
          <button className="panelButton" disabled={busy} onClick={() => start('repair-thumbnails')}><Camera size={16} />{t.commandNames?.['repair-thumbnails'] || 'Repair Thumbnails'}</button>
        </div>
        <div className="diagnosticsGrid">
          {[
            ['cached_files', 'Cached'],
            ['sample_checked', 'Checked'],
            ['sample_healthy', 'Healthy'],
            ['sample_unhealthy', 'Unhealthy'],
            ['sample_missing', 'Missing'],
          ].map(([key, label]) => (
            <article className={`diagnosticCard ${key === 'sample_unhealthy' && Number(thumb[key] || 0) ? 'error' : ''}`} key={key}>
              <div className="diagnosticTop"><strong>{label}</strong><span>{prettyNumber(thumb[key] || 0)}</span></div>
              <p>{thumb.cache || 'media_thumbs_v8'}</p>
            </article>
          ))}
        </div>
        {thumb.error && <div className="hintBox error"><span>{thumb.error}</span></div>}
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.missingModels}</h2><span>{missingModels.length}</span></div>
        {!missingModels.length ? <Empty label={t.ready} /> : <div className="diagnosticsGrid">
          {missingModels.map(model => (
            <article className={`diagnosticCard ${model.recommended ? 'warning' : ''}`} key={model.id}>
              <div className="diagnosticTop"><strong>{model.name || model.id}</strong><span>{model.status}</span></div>
              <p>{model.category}{model.recommended ? ` · ${t.downloadRecommended}` : ''}</p>
            </article>
          ))}
        </div>}
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.recentFailures}</h2><span>{failures.length}</span></div>
        {!failures.length ? <Empty label={t.noFailures} /> : <div className="recommendationList">
          {failures.map(job => (
            <div className="hintBox error" key={job.id}>
              <strong>#{job.id} {t.commandNames?.[job.command] || job.command}</strong>
              <span>{job.stage || job.message || job.stderr || '-'}</span>
            </div>
          ))}
        </div>}
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.nextActions}</h2><span>{recommendations.length}</span></div>
        {!recommendations.length ? <Empty label={t.ready} /> : <div className="recommendationList">
          {recommendations.map((item, index) => (
            <div className={`hintBox ${item.level}`} key={`${item.command}-${index}`}>
              <strong>{item.title}</strong>
              <span>{item.detail}</span>
              {item.command && <button className="panelButton" disabled={busy} onClick={() => start(item.command)}>{t.runAction}: {t.commandNames?.[item.command] || item.command}</button>}
            </div>
          ))}
        </div>}
      </section>
      {inspectBucket && (
        <ModalPortal>
          <div className="viewerBackdrop" role="dialog" aria-modal="true" onMouseDown={event => { if (event.target === event.currentTarget) setInspectBucket(null); }}>
            <div className="viewerPanel diagnosticsModal" onMouseDown={event => event.stopPropagation()}>
              <div className="viewerHead">
                <h2>{inspectBucket.title} ({prettyNumber(inspectData?.total || 0)})</h2>
                <button type="button" className="iconButton" onClick={() => setInspectBucket(null)} aria-label={t.close}><XCircle size={18} /></button>
              </div>
              {inspectLoading && <div className="hintBox compact"><span>{t.loading}</span></div>}
              {inspectError && <div className="alert compact" role="alert">{inspectError}</div>}
              {!inspectLoading && !inspectError && (
                <MediaGrid
                  items={inspectData?.items || []}
                  mediaZoom={240}
                  onDeleted={() => openBucket(inspectBucket.bucket, inspectBucket.title)}
                  onPatched={() => {}}
                  t={t}
                />
              )}
            </div>
          </div>
        </ModalPortal>
      )}
    </>
  );
}
