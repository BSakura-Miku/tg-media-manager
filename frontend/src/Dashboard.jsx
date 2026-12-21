import { useMediaSelection } from './useMediaSelection.js';
import { estimatedMediaTotal, prettyNumber, Stat, Empty, MediaThumbImage, prettyBytes } from './shared.jsx';
import { FolderOpen, Tags, Users, ScanFace, CheckCircle2, Film, ImageIcon, HardDrive, Search, Archive, Play, Camera, Mic, Sparkles } from 'lucide-react';
import React from 'react';
import { MediaViewer } from './MediaViewer.jsx';
import { stepMediaIndex } from './appLogic.js';
import { jobPercent } from './Jobs.jsx';
import { formatSeconds } from './format.js';

export function BucketPanel({ title, rows }) {
  return <div className="panel"><div className="panelHead"><h2>{title}</h2><span>{rows.length}</span></div><div className="list">{rows.map(item => <div className="row" key={item.name}><span>{item.name}</span><strong>{item.files}</strong></div>)}</div></div>;
}

export function DashboardPanel({ summary, jobs, mediaResults, tagGraph, loadMedia, onDeleted, onPatched, openJob, setActive, t }) {
  const top = summary?.top || {};
  const keywords = summary?.keywords || [];
  const actors = summary?.actors_sample || [];
  const runningJobs = jobs.filter(job => job.status === 'running' || job.status === 'queued');
  const items = (mediaResults.items || []).slice(0, 6);
  const mediaTotal = estimatedMediaTotal(summary, mediaResults);
  const videoCount = summary?.media_types?.video ?? mediaResults.video_total ?? 0;
  const photoCount = summary?.media_types?.photo ?? mediaResults.photo_total ?? 0;
  const stats = [
    [t.totalMedia, mediaTotal, FolderOpen, 'blue', `${t.videos} ${prettyNumber(videoCount)} / ${t.photos} ${prettyNumber(photoCount)}`, () => setActive('library')],
    [t.totalTags, keywords.length || top.keywords, Tags, 'purple', `${t.keywords} ${prettyNumber(top.keywords || 0)}`, () => setActive('tagGraph')],
    [t.totalAuthors, actors.length || top.actors, Users, 'green', `${t.actors} ${prettyNumber(top.actors || 0)}`, () => setActive('authors')],
    [t.faces, top.faces || summary?.vision?.face_group_rows || 0, ScanFace, 'orange', `${t.faceRows} ${prettyNumber(summary?.vision?.face_index_rows || 0)}`, () => setActive('faces')],
    [t.taskRunning, runningJobs.length, CheckCircle2, 'blue', `${t.jobs} ${prettyNumber(jobs.length)}`, () => setActive('jobs')],
  ];
  return (
    <>
      <section className="dashboardStats">
        {stats.map(([label, value, Icon, tone, sub, onClick]) => <Stat key={label} label={label} value={prettyNumber(value)} icon={Icon} tone={tone} sub={sub} onClick={onClick} />)}
      </section>
      <section className="dashboardMain">
        <DashboardTagGraph graph={tagGraph} keywords={keywords} loadMedia={loadMedia} setActive={setActive} t={t} />
        <RecentMediaPanel items={items} total={mediaResults.total || items.length} onDeleted={onDeleted} onPatched={onPatched} setActive={setActive} t={t} />
      </section>
      <section className="dashboardBottom">
        <DashboardJobs jobs={jobs} openJob={openJob} setActive={setActive} t={t} />
        <StoragePanel summary={summary} mediaTotal={mediaTotal} t={t} />
      </section>
    </>
  );
}

export function DashboardTagGraph({ graph, keywords, loadMedia, setActive, t }) {
  const sourceNodes = (graph.nodes || []).length ? graph.nodes : keywords.map(item => ({ tag: item.name, media_count: item.files, category: t.keywords }));
  const topNodes = sourceNodes.slice(0, 8);
  const center = topNodes[0] || { tag: t.tagGraph, media_count: 0 };
  const satellites = topNodes.slice(1, 8);
  const colors = ['violet', 'blue', 'green', 'orange', 'pink', 'cyan', 'amber'];
  function open(tag) {
    if (!tag) return;
    loadMedia({ tag, limit: 100 });
    setActive('library');
  }
  return (
    <section className="panel dashboardGraphPanel">
      <div className="panelHead"><h2>{t.tagGraph}</h2><button className="softLink" onClick={() => setActive('tagGraph')}>{t.viewAll}</button></div>
      <div className="orbitGraph">
        <button className="orbitNode orbitCenter" onClick={() => open(center.tag)}>
          <strong>{center.tag}</strong>
          <span>{prettyNumber(center.media_count)}</span>
        </button>
        {satellites.map((node, index) => {
          const angle = (index / Math.max(1, satellites.length)) * Math.PI * 2 - Math.PI / 2;
          const x = 50 + Math.cos(angle) * 34;
          const y = 50 + Math.sin(angle) * 31;
          return (
            <button
              className={`orbitNode ${colors[index % colors.length]}`}
              key={node.tag}
              style={{ left: `${x}%`, top: `${y}%` }}
              onClick={() => open(node.tag)}
            >
              <strong>{node.tag}</strong>
              <span>{prettyNumber(node.media_count)}</span>
            </button>
          );
        })}
      </div>
      <div className="graphLegend">
        {satellites.slice(0, 5).map((node, index) => <span key={node.tag}><i className={colors[index % colors.length]} />{node.tag}</span>)}
      </div>
    </section>
  );
}

export function RecentMediaPanel({ items, total, onDeleted, onPatched, setActive, t }) {
  const {
    selected, detail, detailLoading, detailError, selectionKey, open, reloadSelected, close,
  } = useMediaSelection(onPatched);
  const prevItem = selected ? stepMediaIndex(items, selected.id, -1) : null;
  const nextItem = selected ? stepMediaIndex(items, selected.id, 1) : null;
  return (
    <section className="panel recentPanel">
      <div className="panelHead"><h2>{t.recentAdded}</h2><button className="softLink" onClick={() => setActive('library')}>{t.viewAll}</button></div>
      {!items.length ? <Empty label={t.recentEmpty} /> : <div className="recentGrid">{items.map(item => <RecentMediaCard item={item} key={item.id} open={open} />)}</div>}
      <div className="panelFoot">{prettyNumber(total)} {t.media}</div>
      {selected && (
        <MediaViewer
          key={selectionKey}
          item={selected}
          detail={detail}
          loading={detailLoading}
          error={detailError}
          reload={reloadSelected}
          onDeleted={onDeleted}
          onPatched={onPatched}
          hasPrevious={Boolean(prevItem)}
          hasNext={Boolean(nextItem)}
          onPrevious={prevItem ? () => open(prevItem) : undefined}
          onNext={nextItem ? () => open(nextItem) : undefined}
          close={close}
          t={t}
        />
      )}
    </section>
  );
}

export function RecentMediaCard({ item, open }) {
  return (
    <button className="recentCard" onClick={() => open(item)}>
      <MediaThumbImage item={item} className="recentThumb" />
      <div className="recentMeta">
        <span>{item.media_type === 'video' ? <Film size={14} /> : <ImageIcon size={14} />}{item.media_type}</span>
        <strong>{item.author || item.scene || item.filename}</strong>
        <small>{item.duration ? formatSeconds(item.duration) : item.quality || ''}</small>
      </div>
    </button>
  );
}

export function DashboardJobs({ jobs, openJob, setActive, t }) {
  const rows = jobs.slice(0, 4);
  return (
    <section className="panel taskPanel">
      <div className="panelHead"><h2>{t.taskList}</h2><button className="softLink" onClick={() => setActive('jobs')}>{t.viewAllTasks}</button></div>
      {!rows.length ? <Empty label={t.noRows} /> : <div className="taskRows">{rows.map(job => {
        const progress = jobPercent(job);
        return (
          <button className="taskRow" key={job.id} onClick={() => { openJob(job.id); setActive('jobs'); }}>
            <span>{job.command}</span>
            <strong>{progress}%</strong>
            <i><b style={{ width: `${progress}%` }} /></i>
            <em>{job.status}</em>
          </button>
        );
      })}</div>}
    </section>
  );
}

export function StoragePanel({ summary, mediaTotal, t }) {
  const storage = summary?.media_storage || {};
  const videos = {
    count: Number(storage.video?.count ?? summary?.media_types?.video ?? 0),
    bytes: Number(storage.video?.bytes || 0),
  };
  const photos = {
    count: Number(storage.photo?.count ?? summary?.media_types?.photo ?? 0),
    bytes: Number(storage.photo?.bytes || 0),
  };
  const fallbackOtherCount = Math.max(0, Number(mediaTotal || 0) - videos.count - photos.count);
  const other = {
    count: Number(storage.other?.count ?? fallbackOtherCount),
    bytes: Number(storage.other?.bytes || 0),
  };
  const totalBytes = videos.bytes + photos.bytes + other.bytes;
  const totalCount = videos.count + photos.count + other.count;
  const ringTotal = totalBytes > 0 ? totalBytes : Math.max(1, totalCount || mediaTotal || 1);
  const videoValue = totalBytes > 0 ? videos.bytes : videos.count;
  const photoValue = totalBytes > 0 ? photos.bytes : photos.count;
  const otherValue = totalBytes > 0 ? other.bytes : other.count;
  const videoPct = Math.max(0, Math.round((videoValue / ringTotal) * 100));
  const photoPct = Math.max(0, Math.round((photoValue / ringTotal) * 100));
  const otherPct = Math.max(0, Math.round((otherValue / ringTotal) * 100));
  const formatStorage = (item, unit) => {
    const countText = `${prettyNumber(item.count)} ${unit}`;
    if (totalBytes <= 0) return countText;
    return t.locale === 'zh-CN'
      ? `${prettyBytes(item.bytes)}（${countText}）`
      : `${prettyBytes(item.bytes)} (${countText})`;
  };
  return (
    <section className="panel storagePanel">
      <div className="panelHead"><h2>{t.storageSpace}</h2><span>{t.localOnly}</span></div>
      <div className="storageBody">
        <div className="storageRing" style={{ '--video': `${videoPct}%`, '--photo': `${photoPct}%`, '--other': `${otherPct}%` }}><HardDrive size={24} /><strong>{totalBytes > 0 ? prettyBytes(totalBytes) : prettyNumber(mediaTotal)}</strong><span>{totalBytes > 0 ? t.totalCapacity : t.usedSpace}</span></div>
        <div className="storageList">
          <div><i className="violet" /><span>{t.videoFiles}</span><strong>{formatStorage(videos, t.videoUnit)}</strong></div>
          <div><i className="pink" /><span>{t.imageFiles}</span><strong>{formatStorage(photos, t.photoUnit)}</strong></div>
          <div><i className="blue" /><span>{t.otherFiles}</span><strong>{formatStorage(other, t.itemUnit)}</strong></div>
        </div>
      </div>
    </section>
  );
}

export function WorkbenchPanel({ summary, leftovers, vision, start, setActive, busy, t }) {
  const leftoverTotal = Object.values(leftovers || {}).reduce((a, b) => a + b, 0);
  const reviewTotal = Number(summary?.top?.unknown || 0) + Number(summary?.top?.duplicates || 0);
  const faceSuggestions = Number(vision?.face_merge_suggestion_rows || 0);
  const duplicateRows = Number(vision?.organized_duplicate_rows || 0);
  const cards = [
    [t.newDownloadsWorkflow, leftoverTotal, t.sourceLeftovers, t.newFilesAction, () => start('workflow-new-downloads'), Search],
    [t.reviewCleanupWorkflow, reviewTotal, t.reviewQueue, t.reviewAction, () => start('workflow-review-cleanup'), Archive],
    [t.faceMergeSuggestions, faceSuggestions, t.faces, t.faceAction, () => setActive('faces'), Users],
    [t.exactDuplicates, duplicateRows, t.duplicates, t.duplicateAction, () => start('dedupe-organized-dry-run'), Archive],
  ];
  return (
    <section className="panel">
      <div className="panelHead"><h2>{t.workbench}</h2><span>{t.ready}</span></div>
      <div className="hintBox"><span>{t.workbenchHint}</span></div>
      <div className="workbenchGrid">
        {cards.map(([title, value, label, action, onClick, Icon]) => (
          <button className="workbenchCard" disabled={busy && action !== t.faceAction} key={title} onClick={onClick}>
            <Icon size={18} />
            <span>{label}</span>
            <strong>{value}</strong>
            <b>{action}</b>
          </button>
        ))}
      </div>
    </section>
  );
}

export function WorkflowPanel({ t, start, busy }) {
  const workflows = [
    ['workflow-full-library', t.commandNames?.['workflow-full-library'] || 'Full Library', t.commandHelp?.['workflow-full-library'] || '', Play],
    ['workflow-ingest-ai', t.commandNames?.['workflow-ingest-ai'] || 'Auto AI Ingest', t.commandHelp?.['workflow-ingest-ai'] || '', Sparkles],
    ['retag-vision-multilabel', t.commandNames?.['retag-vision-multilabel'] || 'Multi-label Retag', t.commandHelp?.['retag-vision-multilabel'] || '', Tags],
    ['workflow-new-downloads', t.newDownloadsWorkflow, t.newDownloadsHint, Search],
    ['workflow-review-cleanup', t.reviewCleanupWorkflow, t.reviewCleanupHint, Archive],
    ['workflow-face-balanced', t.faceWorkflow, t.faceWorkflowHint, Users],
    ['workflow-vision-plan', t.visionWorkflow, t.visionWorkflowHint, Camera],
    ['workflow-transcribe-sample', t.transcribeWorkflow, t.transcribeWorkflowHint, Mic],
  ];
  return (
    <section className="panel">
      <div className="panelHead"><h2>{t.recommendedWorkflows}</h2><span>{busy ? t.running : t.ready}</span></div>
      <div className="workflowGrid">
        {workflows.map(([command, title, hint, Icon]) => (
          <button className="workflowCard" disabled={busy} key={command} onClick={() => start(command)}>
            <Icon size={18} />
            <strong>{title}</strong>
            <span>{hint}</span>
          </button>
        ))}
      </div>
    </section>
  );
}

export function CommandGuide({ t }) {
  const groups = [
    [t.commonCommands, ['workflow-full-library', 'workflow-ingest-ai', 'workflow-new-downloads', 'workflow-review-cleanup', 'scan', 'apply']],
    [t.faceCommands, ['workflow-face-balanced', 'match-face-authors', 'extract-frames-retry-failed', 'face-scan-sample', 'face-cluster-balanced', 'face-cluster-report', 'apply-face-groups-dry-run', 'apply-face-groups']],
    [t.visionCommands, ['workflow-vision-plan', 'retag-vision-multilabel', 'vlm-tag-sample', 'vision-scan-sample', 'vision-scan-strong', 'index-vision', 'train-vision-calibrator', 'apply-vision-labels-dry-run', 'apply-vision-labels']],
    [t.transcriptCommands, ['workflow-transcribe-sample', 'transcribe-sample', 'transcribe']],
    [t.maintenanceCommands, ['refresh-state', 'dedupe-organized-dry-run', 'dedupe-organized', 'clean-empty-dirs']],
  ];
  return (
    <div className="guideSection">
      <div className="panelHead"><h2>{t.commandGuide}</h2><span>{t.runJobs}</span></div>
      <div className="guideGrid">
        {groups.map(([title, ids]) => (
          <div className="guideCard" key={title}>
            <strong>{title}</strong>
            {ids.map(id => <p key={id}><b>{t.commandNames?.[id] || id}</b>: {t.commandHelp?.[id]}</p>)}
          </div>
        ))}
      </div>
    </div>
  );
}

export function VisionPanel({ vision, t }) {
  return <div className="panel"><div className="panelHead"><h2>{t.visionPipeline}</h2><span>{t.localOnly}</span></div><div className="list">{['frame_index_rows', 'face_index_rows', 'face_group_rows', 'vision_label_rows', 'vision_embedding_rows', 'face_move_plan_rows'].map(key => <div className="row" key={key}><span>{key.replace('_rows', '.csv')}</span><strong>{vision[key] || 0}</strong></div>)}</div></div>;
}

export function SourcePanel({ leftovers, title }) {
  return <div className="panel"><div className="panelHead"><h2>{title}</h2><span>{Object.values(leftovers).reduce((a, b) => a + b, 0)}</span></div><div className="list">{Object.entries(leftovers).map(([name, files]) => <div className="row" key={name}><span>{name}</span><strong>{files}</strong></div>)}</div></div>;
}
