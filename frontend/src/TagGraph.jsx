import React, { useState, useMemo } from 'react';
import { RefreshCw } from 'lucide-react';
import { Empty, shortenTagLabel, prettyNumber } from './shared.jsx';

export function TagGraphPanel({ graph, loadTagGraph, openFilteredMedia, t }) {
  const [minEdge, setMinEdge] = useState(2);
  const [focusedTag, setFocusedTag] = useState('');
  const [draggingTag, setDraggingTag] = useState('');
  const [manualPositions, setManualPositions] = useState({});
  const [hoverPoint, setHoverPoint] = useState(null);
  const [zoom, setZoom] = useState(1);
  const nodes = graph.nodes || [];
  const edges = graph.edges || [];
  const topNodes = nodes.slice(0, 42);
  const maxCount = Math.max(...topNodes.map(node => Number(node.media_count || 0)), 1);
  const positions = useMemo(() => new Map(topNodes.map((node, index) => {
    if (manualPositions[node.tag]) return [node.tag, manualPositions[node.tag]];
    if (index === 0) return [node.tag, { x: 50, y: 50 }];
    const golden = Math.PI * (3 - Math.sqrt(5));
    const ring = Math.ceil(Math.sqrt(index));
    const angle = index * golden;
    const radius = Math.min(39, 12 + ring * 6.2 + (index % 3) * 1.9);
    return [node.tag, {
      x: Math.max(8, Math.min(92, 50 + Math.cos(angle) * radius)),
      y: Math.max(10, Math.min(90, 50 + Math.sin(angle) * radius * .78)),
    }];
  })), [topNodes, manualPositions]);
  const neighborMap = useMemo(() => {
    const map = new Map();
    edges.forEach(edge => {
      if (!map.has(edge.source)) map.set(edge.source, []);
      if (!map.has(edge.target)) map.set(edge.target, []);
      map.get(edge.source).push({ tag: edge.target, weight: edge.weight, edge });
      map.get(edge.target).push({ tag: edge.source, weight: edge.weight, edge });
    });
    for (const values of map.values()) values.sort((a, b) => Number(b.weight || 0) - Number(a.weight || 0));
    return map;
  }, [edges]);
  const focusedNeighbors = focusedTag ? (neighborMap.get(focusedTag) || []) : [];
  function openTag(tag, secondTag = '') {
    openFilteredMedia({ tag: secondTag ? `${tag},${secondTag}` : tag });
  }
  function svgPoint(event) {
    const rect = event.currentTarget.closest('svg').getBoundingClientRect();
    return {
      x: Math.max(4, Math.min(96, ((event.clientX - rect.left) / Math.max(1, rect.width)) * 100)),
      y: Math.max(6, Math.min(94, ((event.clientY - rect.top) / Math.max(1, rect.height)) * 100)),
    };
  }
  function displayPoint(point) {
    if (!hoverPoint || draggingTag) return point;
    const dx = hoverPoint.x - point.x;
    const dy = hoverPoint.y - point.y;
    const distance = Math.sqrt(dx * dx + dy * dy);
    if (distance > 18) return point;
    const pull = (1 - distance / 18) * 2.8;
    return {
      x: Math.max(4, Math.min(96, point.x + (dx / Math.max(1, distance)) * pull)),
      y: Math.max(6, Math.min(94, point.y + (dy / Math.max(1, distance)) * pull)),
    };
  }
  function displayPositions() {
    const map = new Map();
    positions.forEach((point, tag) => map.set(tag, displayPoint(point)));
    return map;
  }
  function moveNode(event) {
    const point = svgPoint(event);
    setHoverPoint(point);
    if (!draggingTag) return;
    setManualPositions({ ...manualPositions, [draggingTag]: point });
  }
  function zoomGraph(event) {
    event.preventDefault();
    setZoom(value => Math.max(0.7, Math.min(1.55, value + (event.deltaY > 0 ? -0.08 : 0.08))));
  }
  function edgeIsFocused(edge) {
    return focusedTag && (edge.source === focusedTag || edge.target === focusedTag);
  }
  function nodeIsDimmed(tag) {
    if (!focusedTag || tag === focusedTag) return false;
    return !focusedNeighbors.some(item => item.tag === tag);
  }
  const drawnPositions = displayPositions();
  const viewSize = 100 / zoom;
  const viewOffset = (100 - viewSize) / 2;
  return (
    <>
      <section className="panel">
        <div className="panelHead"><h2>{t.tagGraph}</h2><div className="panelActions"><button className="iconButton mini" onClick={() => setZoom(value => Math.max(0.7, value - 0.12))}>-</button><button className="iconButton mini" onClick={() => setZoom(1)}>{Math.round(zoom * 100)}%</button><button className="iconButton mini" onClick={() => setZoom(value => Math.min(1.55, value + 0.12))}>+</button><select value={minEdge} onChange={event => setMinEdge(Number(event.target.value))}><option value="1">1+</option><option value="2">2+</option><option value="4">4+</option><option value="8">8+</option></select><button className="panelButton" onClick={() => loadTagGraph({ min_edge: minEdge })}><RefreshCw size={16} />{t.refreshGraph}</button></div><span>{nodes.length}</span></div>
        <div className="hintBox"><span>{t.tagGraphHelp} {t.tagGraphFocusHelp}</span></div>
        {!nodes.length ? <Empty label={t.tagGraphEmpty} /> : (
          <div className="graphLayout">
            <svg className="tagGraphCanvas" viewBox={`${viewOffset} ${viewOffset} ${viewSize} ${viewSize}`} role="img" onPointerMove={moveNode} onWheel={zoomGraph} onPointerUp={() => setDraggingTag('')} onPointerLeave={() => { setDraggingTag(''); setHoverPoint(null); }}>
              {edges.filter(edge => positions.has(edge.source) && positions.has(edge.target)).slice(0, 180).map(edge => {
                const left = drawnPositions.get(edge.source);
                const right = drawnPositions.get(edge.target);
                return <line className={edgeIsFocused(edge) ? 'isFocused' : focusedTag ? 'isDimmed' : ''} key={`${edge.source}-${edge.target}`} x1={left.x} y1={left.y} x2={right.x} y2={right.y} strokeWidth={Math.min(2.2, 0.25 + Number(edge.weight || 1) / 18)} onClick={() => openTag(edge.source, edge.target)} />;
              })}
              {topNodes.map(node => {
                const point = drawnPositions.get(node.tag);
                const normalized = Math.sqrt(Number(node.media_count || 0) / maxCount);
                const size = 3.2 + normalized * 7.2;
                const fontSize = Math.max(1.25, Math.min(2.55, size * .28));
                const countSize = Math.max(1, fontSize * .72);
                const classes = [focusedTag === node.tag ? 'isFocused' : '', nodeIsDimmed(node.tag) ? 'isDimmed' : ''].filter(Boolean).join(' ');
                return (
                  <g className={classes} key={node.tag} onClick={() => setFocusedTag(node.tag)} onDoubleClick={() => openTag(node.tag)} onPointerDown={event => { event.currentTarget.setPointerCapture?.(event.pointerId); setDraggingTag(node.tag); }}>
                    <circle cx={point.x} cy={point.y} r={size} />
                    <text className="nodeLabel" x={point.x} y={point.y - (Number(node.media_count || 0) ? countSize * .28 : 0)} style={{ fontSize: `${fontSize}px` }}>
                      <title>{node.tag}</title>
                      {shortenTagLabel(node.tag, size > 8 ? 9 : 7)}
                    </text>
                    {Number(node.media_count || 0) > 0 && <text className="nodeCount" x={point.x} y={point.y + fontSize * .92} style={{ fontSize: `${countSize}px` }}>{prettyNumber(node.media_count)}</text>}
                  </g>
                );
              })}
              {hoverPoint && <circle className="graphCursor" cx={hoverPoint.x} cy={hoverPoint.y} r={2.4 / zoom} />}
            </svg>
            <div className="tagNodeList">
              {focusedTag && (
                <div className="tagFocusCard">
                  <span>{t.selectedTag}</span>
                  <strong>{focusedTag}</strong>
                  <div className="focusActions">
                    <button onClick={() => openTag(focusedTag)}>{t.showMedia}</button>
                    <button onClick={() => setFocusedTag('')}>{t.clearFocus}</button>
                  </div>
                </div>
              )}
              {(focusedTag ? focusedNeighbors.map(item => ({ tag: item.tag, media_count: item.weight, category: t.connectedTags, pair: focusedTag })) : nodes.slice(0, 60)).map(node => <button className={focusedTag && node.tag === focusedTag ? 'isActive' : ''} key={`${node.category}-${node.tag}`} onClick={() => focusedTag && node.pair ? openTag(node.pair, node.tag) : setFocusedTag(node.tag)}><span>{node.category || t.tags}</span><strong>{node.tag}</strong><em>{node.media_count}</em></button>)}
            </div>
          </div>
        )}
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.relatedTags}</h2><span>{edges.length}</span></div>
        {!edges.length ? <Empty label={t.noRows} /> : <div className="edgeList">{edges.slice(0, 80).map(edge => <button key={`${edge.source}-${edge.target}`} onClick={() => openTag(edge.source, edge.target)}><strong>{edge.source}</strong><span>{edge.target}</span><em>{edge.weight}</em></button>)}</div>}
      </section>
    </>
  );
}
