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
