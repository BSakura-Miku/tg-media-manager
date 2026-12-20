import React, { useState } from 'react';
import { sortJobsNewest, jobKindLabel, jobWorkflowInfo, jobDiagnostic, JobBadge, Empty, formatDateTime } from './shared.jsx';
import { jobNeedsAttention, jobKind } from './appLogic.js';
import { Archive, Play, RefreshCw } from 'lucide-react';

export function jobPercent(job) {
  const value = Number(job.progress || 0);
  const processed = Number(job.processed || 0);
  const total = Number(job.total || 0);
  const derived = total > 0 ? Math.floor((processed / total) * 100) : 0;
  if (job.status === 'done' || (job.status === 'warning' && total > 0 && processed >= total)) return 100;
  return Math.max(0, Math.min(100, Math.max(value, derived)));
}

export function JobsPanel({ jobs, selectedJobId, openJob, t }) {
  const [filter, setFilter] = useState('attention');
  const sorted = sortJobsNewest(jobs);
  const filters = ['attention', 'all', 'running', 'warning', 'error', 'completed'];
  const counts = filters.reduce((acc, key) => {
    acc[key] = key === 'all'
      ? sorted.length
      : key === 'attention'
        ? sorted.filter(jobNeedsAttention).length
        : sorted.filter(job => jobKind(job) === key).length;
    return acc;
  }, {});
  const filtered = filter === 'all'
    ? sorted
    : filter === 'attention'
      ? sorted.filter(jobNeedsAttention)
      : sorted.filter(job => jobKind(job) === filter);
  const groups = [
    ['running', filtered.filter(job => jobKind(job) === 'running')],
    ['warning', filtered.filter(job => jobKind(job) === 'warning')],
    ['error', filtered.filter(job => jobKind(job) === 'error')],
    ['completed', filtered.filter(job => jobKind(job) === 'completed')],
    ['other', filtered.filter(job => !['running', 'warning', 'error', 'completed'].includes(jobKind(job)))],
  ].filter(([, rows]) => rows.length);
  return <div className="panel"><div className="panelHead"><h2>{t.jobs}</h2><span>{jobs.length}</span></div>
    <div className="statusTabs" role="group" aria-label={t.jobs}>
      {filters.map(key => <button key={key} aria-pressed={filter === key} className={filter === key ? 'active' : ''} onClick={() => setFilter(key)}>{jobKindLabel(key, t)}<span>{counts[key] || 0}</span></button>)}
    </div>
    <div className="hintBox compact"><span>{t.jobHistoryHint}</span></div>
    <div className="jobGroups">{groups.map(([kind, rows]) => (
    <section className="jobGroup" key={kind}>
      <div className="jobGroupHead"><strong>{kind === 'other' ? t.otherJobs : jobKindLabel(kind, t)}</strong><span>{rows.length}</span></div>
      <div className="jobs">{rows.map(job => {
        const pct = jobPercent(job);
        const processed = Number(job.processed || 0);
        const total = Number(job.total || 0);
        const workflow = jobWorkflowInfo(job, t);
        const kind = jobKind(job);
        const diagnostic = jobDiagnostic(job, t);
        return (
          <button className={`job ${kind} ${selectedJobId === job.id ? 'selected' : ''}`} key={job.id} data-job-id={job.id} data-job-kind={kind} onClick={() => openJob(job.id)}>
            <div className="jobMain">
              <strong>#{job.id} {t.commandNames?.[job.command] || job.command}</strong>
              <p>{workflow ? `${workflow.label} · ${t.workflowStep} ${workflow.stepNumber}/${workflow.totalSteps} · ${t.remainingSteps} ${workflow.remaining}` : (job.stage || job.message || job.created_at)}</p>
              {diagnostic && kind !== 'running' && <small className="jobDiagnostic">{diagnostic}</small>}
              {job.current_item && <small>{job.current_item}</small>}
              <i className="jobProgress"><b style={{ width: `${pct}%` }} /></i>
              <small>{t.currentStepProgress}: {pct}% {total ? `${processed}/${total}` : ''} {Number(job.failed_count || 0) ? `${t.failedShort} ${job.failed_count}` : ''}</small>
            </div>
            <JobBadge status={job.status} kind={kind} label={jobKindLabel(kind, t)} />
          </button>
        );
      })}</div>
    </section>
  ))}</div></div>;
}

export function jobNextStep(command, t) {
  if (command === 'face-scan-sample') return t.faceSampleNext;
  if (command === 'extract-frames-sample') return t.frameSampleNext;
  if (command === 'vision-scan-sample') return t.visionSampleNext;
  return '';
}

export function jobNextActions(command, t, start, setActive) {
  if (command === 'face-scan-sample') {
    return [
      [t.commandNames['face-cluster-balanced'], () => start('face-cluster-balanced')],
      [t.commandNames['face-cluster-report'], () => start('face-cluster-report')],
      [t.openFaces, () => setActive('faces')],
    ];
  }
  if (command === 'extract-frames-sample') {
    return [
      [t.commandNames['face-scan-sample'], () => start('face-scan-sample')],
      [t.commandNames['vision-scan-sample'], () => start('vision-scan-sample')],
    ];
  }
  if (command === 'vision-scan-sample') {
    return [
      [t.commandNames['apply-vision-labels-dry-run'], () => start('apply-vision-labels-dry-run')],
      [t.commandNames['apply-vision-labels'], () => start('apply-vision-labels')],
    ];
  }
  return [];
}

export function LogPanel({ selectedJob, jobLog, start, cancelJob, cancelingJobId, hasRunning, busy, setActive, t }) {
  const next = selectedJob ? jobNextStep(selectedJob.command, t) : '';
  const actions = selectedJob ? jobNextActions(selectedJob.command, t, start, setActive) : [];
  const canStop = selectedJob && ['queued', 'running'].includes(selectedJob.status);
  const canResume = selectedJob && ['cancelled', 'failed', 'interrupted', 'warning'].includes(selectedJob.status);
  const isCanceling = selectedJob && cancelingJobId === selectedJob.id;
  const canRetryFrames = selectedJob && ['failed', 'cancelled', 'interrupted', 'warning'].includes(selectedJob.status) && (
    String(selectedJob.command || '').includes('extract-frames') ||
    String(selectedJob.stage || '').includes('frame') ||
    String(jobLog?.stdout || '').toLowerCase().includes('frame') ||
    String(jobLog?.stderr || '').toLowerCase().includes('frame')
  );
  const pct = selectedJob ? jobPercent(selectedJob) : 0;
  const workflow = selectedJob ? jobWorkflowInfo(selectedJob, t) : null;
  const kind = selectedJob ? jobKind(selectedJob) : '';
  const diagnostic = selectedJob ? jobDiagnostic(selectedJob, t) : '';
  return <div className="panel"><div className="panelHead"><h2>{selectedJob ? `Job #${selectedJob.id}` : t.jobLog}</h2><span>{selectedJob?.status || t.selectJob}</span></div>{!selectedJob ? <Empty label={t.selectJobHint} /> : <div className="logBlock">
    <div className="jobDetailHero">
      <strong>{pct}%</strong>
      <i className="jobProgress"><b style={{ width: `${pct}%` }} /></i>
      <span>{workflow ? `${workflow.label} · ${t.workflowStep} ${workflow.stepNumber}/${workflow.totalSteps} · ${t.remainingSteps} ${workflow.remaining}` : (selectedJob.stage || selectedJob.message || '-')}</span>
    </div>
    {diagnostic && kind !== 'running' && <div className={`hintBox compact ${kind}`}><span>{diagnostic}</span></div>}
    <div className="nextActions">
      {canStop && <button disabled={isCanceling} onClick={() => cancelJob(selectedJob.id)}><Archive size={15} />{isCanceling ? t.cancelRequested : (t.stopJob || 'Stop')}</button>}
      {canResume && <button disabled={busy || hasRunning} onClick={() => start(selectedJob.command)}><Play size={15} />{t.resumeJob || 'Resume'}</button>}
      {canRetryFrames && <button disabled={busy || hasRunning} onClick={() => start('extract-frames-retry-failed')}><RefreshCw size={15} />{t.commandNames?.['extract-frames-retry-failed'] || 'Retry Frames'}</button>}
    </div>
    <div className="list" data-job-detail={selectedJob.id}>
      <div className="row"><span>{t.command}</span><strong>{selectedJob.command}</strong></div>
      <div className="row"><span>status</span><strong>{jobKindLabel(kind, t)} · {selectedJob.status}</strong></div>
      <div className="row"><span>stage</span><strong>{selectedJob.stage || '-'}</strong></div>
      {workflow && <div className="row"><span>{t.workflowProgress}</span><strong>{workflow.stepNumber}/{workflow.totalSteps} · {t.remainingSteps} {workflow.remaining}</strong></div>}
      <div className="row"><span>processed</span><strong>{selectedJob.processed || 0}/{selectedJob.total || 0}</strong></div>
      <div className="row"><span>current</span><strong>{selectedJob.current_item || '-'}</strong></div>
      <div className="row"><span>failed/skipped</span><strong>{selectedJob.failed_count || 0}/{selectedJob.skipped_count || 0}</strong></div>
      <div className="row"><span>heartbeat</span><strong>{formatDateTime(selectedJob.heartbeat_at)}</strong></div>
      <div className="row"><span>{t.started}</span><strong>{formatDateTime(selectedJob.started_at)}</strong></div>
      <div className="row"><span>{t.finished}</span><strong>{formatDateTime(selectedJob.finished_at)}</strong></div>
    </div>
    {next && <div className="hintBox"><strong>{t.jobNextStep}</strong><span>{next}</span>{actions.length > 0 && <div className="nextActions">{actions.map(([label, action]) => <button key={label} disabled={busy || hasRunning} onClick={action}><Play size={15} />{label}</button>)}</div>}</div>}
    <h3>stdout</h3><pre>{jobLog?.stdout || '(empty)'}</pre><h3>stderr</h3><pre>{jobLog?.stderr || '(empty)'}</pre></div>}</div>;
}
