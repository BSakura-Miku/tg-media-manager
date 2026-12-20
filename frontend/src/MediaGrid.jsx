import React, { useRef, useState, useLayoutEffect, useMemo } from 'react';
import { masonryColumnCount, distributeMasonryItems } from './appLogic.js';
import { api } from './api.js';
import { Empty, MediaThumbImage } from './shared.jsx';
import { MediaViewer } from './MediaViewer.jsx';

export function VirtualColumn({ items, children }) {
  const blocks = [];
  for (let offset = 0; offset < items.length; offset += 12) {
    blocks.push(<CardBlock key={items[offset].id} items={items.slice(offset, offset + 12)} initial={offset === 0}>
      {children}
    </CardBlock>);
  }
  return <div className="mediaMasonryColumn">{blocks}</div>;
}

export function CardBlock({ items, initial, children }) {
  const ref = useRef(null);
  const [visible, setVisible] = useState(initial || typeof IntersectionObserver === 'undefined');
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    if (typeof IntersectionObserver === 'undefined') return;
    const node = ref.current;
    const observer = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting && node.contains(document.activeElement)) return;
      if (!entry.isIntersecting && node.childElementCount) setHeight(node.getBoundingClientRect().height);
      setVisible(entry.isIntersecting);
    }, { rootMargin: '1400px 0px' });
    observer.observe(node);
    return () => observer.disconnect();
  }, [items.length]);
  return <div ref={ref} className="mediaMasonryColumn" style={visible ? undefined : { height: height || items.length * 280 }}>
    {visible && items.map(children)}
  </div>;
}

export function MediaGrid({ items, mediaZoom, onDeleted, onPatched, t }) {
  const [selected, setSelected] = useState(null);
  const [detail, setDetail] = useState(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');
  const [columnCount, setColumnCount] = useState(1);
  const gridRef = useRef(null);
  const requestRef = useRef(0);
  const hasItems = Boolean(items?.length);
  useLayoutEffect(() => {
    const grid = gridRef.current;
    if (!grid) return undefined;
    const update = width => {
      const gap = width <= 760 ? 8 : 18;
      setColumnCount(current => {
        const next = masonryColumnCount(width, mediaZoom, gap);
        return current === next ? current : next;
      });
    };
    update(grid.getBoundingClientRect().width);
    if (typeof ResizeObserver === 'undefined') {
      const onResize = () => update(grid.getBoundingClientRect().width);
      window.addEventListener('resize', onResize);
      return () => window.removeEventListener('resize', onResize);
    }
    const observer = new ResizeObserver(entries => {
      const width = entries[0]?.contentRect?.width;
      if (width) update(width);
    });
    observer.observe(grid);
    return () => observer.disconnect();
  }, [mediaZoom, hasItems]);
  const columns = useMemo(
    () => distributeMasonryItems(items, columnCount),
    [items, columnCount],
  );
  const priorityIds = useMemo(
    () => new Set((items || []).slice(0, 8).map(item => item.id)),
    [items],
  );
  async function open(item) {
    const requestId = requestRef.current + 1;
    requestRef.current = requestId;
    setSelected(item);
    setDetail(null);
    setDetailError('');
    setDetailLoading(true);
    try {
      const data = await api(`/api/media/${item.id}`);
      if (requestRef.current !== requestId) return;
      setDetail(data);
      onPatched?.(data);
    } catch (exc) {
      if (requestRef.current === requestId) setDetailError(exc.message);
    } finally {
      if (requestRef.current === requestId) setDetailLoading(false);
    }
  }
  async function reloadSelected(mediaId) {
    const data = await api(`/api/media/${mediaId}`);
    setDetail(data);
    setSelected(data);
    onPatched?.(data);
    return data;
  }
  if (!hasItems) return <Empty label={t.noRows} />;
  return (
    <>
      <div ref={gridRef} className="mediaGrid" style={{ '--media-card-width': `${Number(mediaZoom || 280)}px`, '--media-columns': columnCount }}>
        {columns.map((column, columnIndex) => (
          <VirtualColumn items={column} key={columnIndex}>
            {item => (
              <button className="mediaCard" key={item.id} data-media-id={item.id} aria-label={`${item.media_type || 'media'} ${item.filename || item.id}`} onClick={() => open(item)}>
                <MediaThumbImage item={item} priority={priorityIds.has(item.id)} />
                <div className="mediaMeta">
                  <strong>{item.author || item.person || item.filename}</strong>
                  <p>{item.filename}</p>
                  {(item.semantic_score || item.match_reasons?.length) && (
                    <div className="matchReasons">
                      {item.semantic_score && <span>{t.semanticScore || 'Semantic'} {Number(item.semantic_score).toFixed(2)}</span>}
                      {(item.match_reasons || []).slice(0, 3).map(reason => <span key={reason}>{reason}</span>)}
                    </div>
                  )}
                  <div className="faceStats">
                    <span>{item.media_type}</span>
                    {item.quality && <span>{item.quality}</span>}
                    {item.scene && <span>{item.scene}</span>}
                  </div>
                </div>
              </button>
            )}
          </VirtualColumn>
        ))}
      </div>
      {selected && <MediaViewer item={selected} detail={detail} loading={detailLoading} error={detailError} reload={reloadSelected} onDeleted={onDeleted} onPatched={onPatched} close={() => { requestRef.current += 1; setSelected(null); setDetail(null); setDetailError(''); }} t={t} />}
    </>
  );
}
