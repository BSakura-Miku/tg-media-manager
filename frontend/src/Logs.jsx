import React, { useState } from 'react';
import { sortJobsNewest, jobKindLabel, formatDateTime, jobDiagnostic, JobBadge } from './shared.jsx';
import { jobKind } from './appLogic.js';

export function LogsPanel({ jobs, applied, openJob, setActive, t }) {
  const [filter, setFilter] = useState('all');
  const sorted = sortJobsNewest(jobs);
  const filters = ['all', 'running', 'warning', 'error', 'completed'];
  const counts = filters.reduce((acc, key) => {
    acc[key] = key === 'all' ? sorted.length : sorted.filter(job => jobKind(job) === key).length;
    return acc;
  }, {});
  const visible = filter === 'all' ? sorted : sorted.filter(job => jobKind(job) === filter);
  return <section className="panel"><div className="panelHead"><h2>{t.recentLogs}</h2><span>{t.latestFirst} · {applied.rows} {t.moveLogRows}</span></div>
    <div className="statusTabs" role="group" aria-label={t.recentLogs}>
      {filters.map(key => <button key={key} aria-pressed={filter === key} className={filter === key ? 'active' : ''} onClick={() => setFilter(key)}>{jobKindLabel(key, t)}<span>{counts[key] || 0}</span></button>)}
    </div>
    <div className="jobs">{visible.map(job => {
    const kind = jobKind(job);
    const stamp = formatDateTime(job.finished_at || job.heartbeat_at || job.started_at || job.created_at);
    return <button className={`job logJob ${kind}`} key={job.id} onClick={() => { openJob(job.id); setActive('jobs'); }}><div className="jobMain"><strong>#{job.id} {t.commandNames?.[job.command] || job.command}</strong><p>{jobDiagnostic(job, t)}</p><small>{stamp}</small></div><JobBadge status={job.status} kind={kind} label={jobKindLabel(kind, t)} /></button>;
  })}</div></section>;
}
