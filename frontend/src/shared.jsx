import { CheckCircle2, XCircle, Activity, Heart, Save, Sun, Moon } from 'lucide-react';
import { isStaleJob, isInterruptedJob, isCancelledJob, mediaAspectRatio } from './appLogic.js';
import { workflowSteps } from './navigation.js';
import React, { useState } from 'react';
import { THUMBNAIL_REVISION } from './config.js';
import { formatSeconds, mediaResolutionLabel } from './format.js';

export function Stat({ label, value, icon: Icon, tone = 'blue', sub = '', onClick }) {
  const Tag = onClick ? 'button' : 'div';
  return <Tag className={`stat ${tone} ${onClick ? 'clickable' : ''}`} onClick={onClick || undefined}><div className="statIcon"><Icon size={24} /></div><div><div className="statValue">{value ?? 0}</div><div className="statLabel">{label}</div>{sub && <div className="statSub">{sub}</div>}</div></Tag>;
}

export function JobBadge({ status, kind, label }) {
  const tone = kind || (status === 'done' ? 'completed' : status === 'failed' ? 'error' : ['warning', 'interrupted'].includes(status) ? 'warning' : status);
  const Icon = tone === 'completed' ? CheckCircle2 : tone === 'error' ? XCircle : Activity;
  return <span className={`badge ${tone} ${status}`}><Icon size={13} />{label || status}</span>;
}

export function formatDateTime(value) {
  if (!value) return '-';
  const raw = String(value).trim().replace('T', ' ').replace(/\.\d+$/, '');
  const match = raw.match(/^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})(?::(\d{2}))?$/);
  if (!match) return raw;
  const [, year, month, day, hour, minute, second = '00'] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day), Number(hour), Number(minute), Number(second)));
  try {
    return new Intl.DateTimeFormat('zh-CN', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(date).replace(/\//g, '-');
  } catch {
    return raw;
  }
}

export function sortJobsNewest(jobs) {
  return [...(jobs || [])].sort((a, b) => Number(b.id || 0) - Number(a.id || 0));
}

export function jobKindLabel(kind, t) {
  return {
    all: t.allJobs,
    attention: t.attentionJobs,
    running: t.normalJobs || t.runningJobs,
    warning: t.warningJobs,
    error: t.errorJobs,
    completed: t.completedJobs,
  }[kind] || kind;
}

export function jobDiagnostic(job, t) {
  if (isStaleJob(job)) return t.jobStaleHint;
  if (isInterruptedJob(job)) return t.jobInterruptedHint;
  if (job?.status === 'warning') return job?.message || job?.stderr || job?.stdout || t.warningJobs;
  if (isCancelledJob(job)) return t.jobCancelledHint;
  return job?.message || job?.stderr || job?.stdout || job?.created_at || '';
}

export function jobStageLabel(stage, t) {
  if (!stage) return '-';
  const stageToCommand = {
    'filename-analysis': 'analyze-filenames',
    'keyword-classification': 'classify-keywords',
    'apply-move-plan': 'apply',
    normalize: 'normalize-organized',
    'review-cleanup': 'organize-review',
    'face-report': 'face-cluster-report',
    dedupe: 'dedupe-organized',
    'index-vision': 'index-vision',
    'index-similarity': 'index-similarity',
    'index-metadata': 'index-metadata',
    'metadata-backfill': 'metadata-backfill',
    'thumbnail-repair': 'repair-thumbnails',
    transcribe: 'transcribe',
    'model-download': 'model-pull-recommended',
  };
  return t.commandNames?.[stageToCommand[stage] || stage] || stage;
}

export function jobWorkflowInfo(job, t) {
  const steps = workflowSteps[job?.command] || [];
  if (!steps.length) return null;
  const currentStage = job?.stage || '';
  const index = Math.max(0, steps.findIndex(stage => stage === currentStage));
  const doneIndex = job?.status === 'done' ? steps.length - 1 : index;
  const stepNumber = Math.min(steps.length, doneIndex + 1);
  const remaining = job?.status === 'done' ? 0 : Math.max(0, steps.length - stepNumber);
  return {
    stepNumber,
    totalSteps: steps.length,
    remaining,
    currentStage,
    label: jobStageLabel(currentStage, t),
  };
}

export function Empty({ label }) {
  return <div className="empty">{label}</div>;
}

export function displayVersion(version) {
  return version?.version || 'v2.0.0';
}

export function buildLabel(version, t) {
  const build = version?.build_commit || '';
  if (!build || build === 'dev') return '';
  return `${t.build} ${String(build).slice(0, 7)}`;
}

export function AppLogo({ size = 42 }) {
  return (
    <svg className="appLogo" width={size} height={size} viewBox="0 0 48 48" role="img" aria-label="TG Media Manager logo">
      <defs>
        <linearGradient id="tgmmLogoGradient" x1="8" y1="7" x2="42" y2="42" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#7c8cff" />
          <stop offset=".52" stopColor="#4fa9ff" />
          <stop offset="1" stopColor="#5ee6cf" />
        </linearGradient>
        <filter id="tgmmLogoGlow" x="-35%" y="-35%" width="170%" height="170%" colorInterpolationFilters="sRGB">
          <feGaussianBlur stdDeviation="3.2" result="blur" />
          <feMerge>
            <feMergeNode in="blur" />
            <feMergeNode in="SourceGraphic" />
          </feMerge>
        </filter>
      </defs>
      <rect x="4" y="4" width="40" height="40" rx="12" fill="url(#tgmmLogoGradient)" filter="url(#tgmmLogoGlow)" />
      <path d="M15 18.5c0-2 1.6-3.5 3.5-3.5h11c1.9 0 3.5 1.5 3.5 3.5v11c0 2-1.6 3.5-3.5 3.5h-11c-1.9 0-3.5-1.5-3.5-3.5v-11Z" fill="none" stroke="white" strokeWidth="2.7" />
      <path d="M20 24h8M24 20v8" stroke="white" strokeWidth="2.7" strokeLinecap="round" />
      <path d="M14 23h-3.5M37.5 23H34M14 27h-3.5M37.5 27H34" stroke="white" strokeWidth="2.4" strokeLinecap="round" opacity=".82" />
    </svg>
  );
}

export function Brand({ version, t, showBuild = false }) {
  const build = buildLabel(version, t);
  return (
    <div className="brand">
      <div className="brandMark"><AppLogo /></div>
      <div>
        <strong>TG Media Manager</strong>
        <small title={build}>{displayVersion(version)}{showBuild && build ? ` ${build}` : ''}</small>
      </div>
    </div>
  );
}

export function prettyNumber(value) {
  const number = Number(value || 0);
  return Number.isFinite(number) ? number.toLocaleString() : '0';
}

export function prettyBytes(value) {
  let size = Number(value || 0);
  if (!Number.isFinite(size) || size <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let index = 0;
  while (size >= 1024 && index < units.length - 1) {
    size /= 1024;
    index += 1;
  }
  return `${size >= 10 || index === 0 ? size.toFixed(0) : size.toFixed(1)} ${units[index]}`;
}

export function shortenTagLabel(value, max = 8) {
  const text = String(value || '');
  if (text.length <= max) return text;
  return `${text.slice(0, max - 1)}…`;
}

export function estimatedMediaTotal(summary, mediaResults) {
  const top = summary?.top || {};
  if (Number(mediaResults?.total || 0) > 0) return Number(mediaResults.total);
  const known = Number(top.actors || 0) + Number(top.keywords || 0) + Number(top.unknown || 0) + Number(top.duplicates || 0);
  return known || 0;
}

export function initialAspect(item) {
  return mediaAspectRatio(item);
}

export const MediaThumbImage = React.memo(function MediaThumbImage({ item, className = 'mediaThumb', label = '', priority = false }) {
  const aspect = initialAspect(item);
  const [failed, setFailed] = useState(false);
  const badge = label || (item.media_type === 'video' ? 'VID' : 'IMG');
  const revision = encodeURIComponent(item.updated_at || item.hash8 || item.mtime || '');
  const thumbRevision = `${revision}-${THUMBNAIL_REVISION}`;
  const durationLabel = item.media_type === 'video' && Number(item.duration || 0) > 0 ? formatSeconds(item.duration) : '';
  const resolutionLabel = mediaResolutionLabel(item);
  const isFavorite = Boolean(Number(item.favorite || 0));
  return (
    <div className={className} style={{ '--thumb-ratio': String(aspect) }}>
      {!failed ? (
        <img
          src={`/api/media/${item.id}/thumbnail?v=${thumbRevision}`}
          alt={item.filename}
          loading={priority ? 'eager' : 'lazy'}
          decoding="async"
          fetchPriority={priority ? 'high' : 'auto'}
          onError={() => setFailed(true)}
        />
      ) : <div className="thumbFallback">{badge}</div>}
      <span className="thumbKind">{badge}</span>
      {(durationLabel || resolutionLabel || isFavorite) && (
        <div className="thumbBadges" aria-hidden="true">
          {resolutionLabel && <span className="thumbBadge thumbResolution">{resolutionLabel}</span>}
          {durationLabel && <span className="thumbBadge thumbDuration">{durationLabel}</span>}
          {isFavorite && <span className="thumbBadge thumbFavorite"><Heart size={13} fill="currentColor" /></span>}
        </div>
      )}
    </div>
  );
});

export function LoginScreen({ login, error, theme, setTheme, t, version }) {
  const [password, setPassword] = useState('');
  const [submitting, setSubmitting] = useState(false);
  return (
    <main className="loginShell">
      <section className="loginPanel">
        <Brand version={version} t={t} showBuild />
        <h1>{t.login}</h1>
        <p>{t.privacyCopy}</p>
        {error && <div className="alert" role="alert">{error}</div>}
        <form className="loginForm" onSubmit={async event => { event.preventDefault(); setSubmitting(true); try { await login(password); } catch {} finally { setSubmitting(false); } }}>
          <label>{t.password}<input type="password" value={password} onChange={event => setPassword(event.target.value)} autoFocus /></label>
          <button type="submit" disabled={submitting || !password}><Save size={16} />{submitting ? t.loading : t.unlock}</button>
        </form>
        <button className="iconButton" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')} title="Theme">{theme === 'dark' ? <Sun size={18} /> : <Moon size={18} />}</button>
      </section>
    </main>
  );
}

export function CommandButton({ command, label, Icon, help, busy, start, t }) {
  const displayLabel = t.commandNames?.[command] || label;
  const displayHelp = t.commandHelp?.[command] || help;
  return <button onClick={() => start(command)} disabled={busy} title={displayHelp}><Icon size={16} /><span>{displayLabel}</span></button>;
}

export function ResultsTable({ rows, t }) {
  if (!rows?.length) return <Empty label={t.noRows} />;
  const keys = ['source', 'original_path', 'new_path', 'planned_path', 'original_name', 'canonical_actor', 'actor_candidates', 'flags', 'word', 'token', 'face_group', 'media_path'];
  return (
    <div className="tableWrap">
      <table>
        <thead><tr>{keys.map(key => <th key={key}>{key}</th>)}</tr></thead>
        <tbody>{rows.map((row, index) => <tr key={index}>{keys.map(key => <td key={key}>{row[key] || ''}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}
