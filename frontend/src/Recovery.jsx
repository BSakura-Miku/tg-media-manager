import React, { useEffect, useState } from 'react';
import { Archive, CheckCircle2, AlertTriangle, RotateCcw } from 'lucide-react';
import { api, isAbortError } from './api.js';
import './recovery.css';

export function Recovery({ revision, reload, t }) {
  const [state, setState] = useState(null);
  const [pending, setPending] = useState(null);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const tr = (zh, en) => t.locale === 'zh-CN' ? zh : en;
  useEffect(() => {
    const controller = new AbortController();
    setError('');
    Promise.all(['/api/library/status', '/api/recycle-bin'].map(url => api(url, { signal: controller.signal })))
      .then(([status, bin]) => setState({ ...status, bin }))
      .catch(exc => { if (!isAbortError(exc)) setError(exc.message); });
    return () => controller.abort();
  }, [revision]);
  async function restore(item) {
    if (!window.confirm(tr('将文件恢复到原位置？', 'Restore to its original location?') + '\n' + item.filename)) return;
    setPending(item.id);
    setMessage('');
    setError('');
    try {
      await api('/api/media/' + item.id + '/restore', { method: 'POST' });
      setMessage(tr('已恢复 ', 'Restored ') + item.filename);
      reload();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setPending(null);
    }
  }
  async function forceRebuild() {
    const first = window.confirm(
      tr(
        '确认要强制重建元数据索引吗？如果磁盘文件数量相比上次大幅减少，此操作将绕过缩减保护。',
        'Force rebuild metadata index? This bypasses the shrink protection guard if file count dropped sharply.'
      )
    );
    if (!first) return;
    const second = window.confirm(
      tr('请再次确认：你已检查挂载目录无误并确定要执行强制重建？', 'Confirm again: the mount is verified and you want to force rebuild?')
    );
    if (!second) return;
    setPending('force-rebuild');
    setMessage('');
    setError('');
    try {
      const res = await api('/api/library/force-rebuild', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ confirm: true }),
      });
      setMessage(tr(`已加入强制重建任务 #${res.id}`, `Queued force rebuild job #${res.id}`));
      reload();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setPending(null);
    }
  }
  if (!state) return <section className="panel" role="status">{error || t.loading}</section>;
  const Icon = state.verified ? CheckCircle2 : AlertTriangle;
  const fields = [
    [tr('索引记录', 'Indexed'), state.total],
    [tr('暂时缺失', 'Missing'), state.missing],
    [tr('待审核', 'Review'), state.review],
    [tr('回收站', 'Deleted'), state.deleted],
    [tr('排队任务', 'Queued'), state.queued],
  ];
  const statuses = {
    done: tr('完成', 'Done'), reversed: tr('已撤销', 'Reversed'), pending: tr('待核对', 'Pending'),
    cancelled: tr('取消', 'Cancelled'),
  };
  const kinds = { move: tr('移动', 'Move'), restore: tr('恢复', 'Restore'), delete: tr('移至回收站', 'Recycle'), apply: tr('整理', 'Apply') };
  return <div className="recovery">
    {error && <div className="alert" role="alert">{error}</div>}
    {message && <div className="notice" role="status">{message}</div>}
    <section className="panel">
      <h2><Icon size={20}/>{state.verified ? tr('媒体库已验证', 'Library verified') :
        state.mounted ? tr('目录可用，尚未验证', 'Directory available, not verified') : tr('请检查挂载和媒体库标记', 'Check mount and library marker')}</h2>
      <dl>{fields.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value.toLocaleString()}</dd></div>)}</dl>
      <small>{tr('最近自动备份', 'Last automatic backup')} · {state.backup || '—'}　{tr('全文搜索', 'Full-text search')} · {state.fulltext ? 'FTS5' : 'LIKE'}</small>
      <div className="recoveryActions">
        <button type="button" className="panelButton dangerButton" disabled={!state.mounted || pending !== null} onClick={forceRebuild}>
          <AlertTriangle size={15} />
          {tr('强制重建索引', 'Force Rebuild Index')}
        </button>
      </div>
    </section>
    <section className="panel">
      <h2><Archive size={19}/>{tr('回收站', 'Recycle bin')}</h2>
      {!state.bin.length && <p>{tr('没有已删除的文件', 'No deleted files')}</p>}
      {state.bin.map(item => <div className="recoveryRow" key={item.id}>
        <span>{item.filename}<small>{item.updated_at} UTC</small></span>
        {!item.restorable ? <small>{tr('旧记录缺少原路径', 'Original path unavailable')}</small> :
        <button disabled={!state.mounted || pending !== null} onClick={() => restore(item)}>
          <RotateCcw size={15}/>{tr('恢复', 'Restore')}
        </button>}
      </div>)}
    </section>
    <section className="panel">
      <h2>{tr('最近的文件操作', 'Recent file operations')}</h2>
      {!state.history.length && <p>{tr('暂无记录', 'No operations yet')}</p>}
      {state.history.map(row => <div key={[row.batch,row.kind,row.state].join('/')} className="recoveryRow">
        <span>{kinds[row.kind] || row.kind} · {row.count}<small>{row.stamp} UTC · {row.batch}</small></span>
        <strong>{statuses[row.state] || row.state}</strong>
      </div>)}
    </section>
  </div>;
}
