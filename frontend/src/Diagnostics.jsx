import { RefreshCw, Camera } from 'lucide-react';
import { Empty, prettyNumber } from './shared.jsx';
import React from 'react';

export function DiagnosticsPanel({ diagnostics, refresh, start, busy, t }) {
  const coverage = diagnostics?.coverage || [];
  const recommendations = diagnostics?.recommendations || [];
  const thumb = diagnostics?.thumbnail_health || {};
  const privacy = diagnostics?.privacy || {};
  const missingModels = diagnostics?.models?.missing || [];
  const failures = diagnostics?.recent_failed_jobs || [];
  return (
    <>
      <section className="panel diagnosticsHero">
        <div>
          <h2>{t.diagnosticsTitle}</h2>
          <p>{t.diagnosticsHint}</p>
        </div>
        <button className="panelButton" onClick={refresh}><RefreshCw size={16} />{t.refreshState || t.ready}</button>
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.localRuntimeStatus}</h2><span>{privacy.local_only ? t.localOnly : 'remote'}</span></div>
        <div className="diagnosticsGrid">
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.mediaRoot}</strong><span>{privacy.media_root || diagnostics?.root || '-'}</span></div><p>{t.localOnly}</p></article>
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.databasePath}</strong><span>{privacy.database_path || '-'}</span></div><p>SQLite / WAL</p></article>
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.modelRoot}</strong><span>{privacy.model_root || '/models'}</span></div><p>{t.modelHint}</p></article>
          <article className="diagnosticCard"><div className="diagnosticTop"><strong>{t.remoteModels}</strong><span>{privacy.remote_models_enabled ? 'on' : 'off'}</span></div><p>{t.privacyCopy}</p></article>
        </div>
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.coverage}</h2><span>{diagnostics?.generated_at || '-'}</span></div>
        {!coverage.length ? <Empty label={t.noRows} /> : <div className="diagnosticsGrid">
          {coverage.map(item => (
            <article className="diagnosticCard" key={item.id}>
              <div className="diagnosticTop"><strong>{item.label}</strong><span>{item.percent}%</span></div>
              <div className="coverageTrack"><i style={{ width: `${item.percent}%` }} /></div>
              <p>{prettyNumber(item.ready)} / {prettyNumber(item.total)}</p>
              {item.action && <button className="panelButton" disabled={busy} onClick={() => start(item.action)}>{t.runAction}: {t.commandNames?.[item.action] || item.action}</button>}
            </article>
          ))}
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
    </>
  );
}
