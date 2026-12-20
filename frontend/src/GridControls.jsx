import { pageWindow } from './appLogic.js';
import { prettyNumber } from './shared.jsx';
import React from 'react';

export function MediaZoomControl({ value, setValue, t }) {
  const zoom = Number(value || 280);
  return (
    <label className="mediaZoomControl" title={`${t.mediaZoom}: ${zoom}px`}>
      <span>{t.smallerCards}</span>
      <input type="range" min="180" max="420" step="10" value={zoom} onChange={event => setValue(Number(event.target.value))} aria-label={t.mediaZoom} />
      <span>{t.largerCards}</span>
    </label>
  );
}

export function PaginationControls({ offset, total, pageSize, busy = false, onPage, t }) {
  const windowState = pageWindow(offset, total, pageSize);
  if (Number(total || 0) <= pageSize && !windowState.hasPrevious) return null;
  return (
    <div className="paginationControls" role="navigation" aria-label={`${t.pageLabel} ${windowState.page}`}>
      <button
        type="button"
        disabled={busy || !windowState.hasPrevious}
        onClick={() => onPage(windowState.previousOffset)}
      >
        {t.previousPage}
      </button>
      <span aria-live="polite">
        <strong>{t.pageLabel} {windowState.page} / {windowState.pageCount}</strong>
        <small>{t.showingRange} {windowState.start}–{windowState.end} / {prettyNumber(total)}</small>
      </span>
      <button
        type="button"
        disabled={busy || !windowState.hasNext}
        onClick={() => onPage(windowState.nextOffset)}
      >
        {t.nextPage}
      </button>
    </div>
  );
}
