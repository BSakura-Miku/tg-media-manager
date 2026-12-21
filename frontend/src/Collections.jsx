import React, { useState, useMemo, useEffect, useRef } from 'react';
import { api } from './api.js';
import { pageWindow, formatFaceDistance } from './appLogic.js';
import { AUTHOR_PAGE_SIZE } from './config.js';
import { RefreshCw, RotateCcw, Save, Archive, ImageIcon, Users, XCircle } from 'lucide-react';
import { Empty } from './shared.jsx';
import { PaginationControls } from './GridControls.jsx';
import { ModalPortal } from './MediaViewer.jsx';
import { MediaGrid } from './MediaGrid.jsx';

export function AuthorsPanel({ authors, renameAuthor, excludeAuthor, syncAuthors, onDeleted, onPatched, mediaZoom, t }) {
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState('files');
  const [scope, setScope] = useState('all');
  const [view, setView] = useState('cards');
  const [pageOffset, setPageOffset] = useState(0);
  const [selected, setSelected] = useState(null);
  const [media, setMedia] = useState({ items: [], total: 0 });
  const [collectionLoading, setCollectionLoading] = useState(false);
  const [collectionError, setCollectionError] = useState('');
  async function openAuthor(author) {
    setSelected(author);
    setMedia({ items: [], total: 0 });
    setCollectionError('');
    setCollectionLoading(true);
    try {
      const data = await api(`/api/authors/${encodeURIComponent(author.name)}/media?limit=120`);
      setMedia(data);
    } catch (exc) {
      setCollectionError(exc.message);
    } finally {
      setCollectionLoading(false);
    }
  }
  const filtered = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return [...authors]
      .filter(author => {
        if (needle && !author.name.toLowerCase().includes(needle)) return false;
        if (scope === 'with-thumb') return !!author.has_thumbnail;
        if (scope === 'without-thumb') return !author.has_thumbnail;
        if (scope === 'with-face') return Number(author.face_groups || 0) > 0;
        if (scope === 'without-face') return Number(author.face_groups || 0) === 0;
        return true;
      })
      .sort((a, b) => {
        if (sort === 'name') return a.name.localeCompare(b.name, 'zh-Hans-CN');
        const key = sort === 'photos' ? 'photos' : sort === 'videos' ? 'videos' : sort === 'faces' ? 'face_groups' : 'files';
        return Number(b[key] || 0) - Number(a[key] || 0) || a.name.localeCompare(b.name, 'zh-Hans-CN');
      });
  }, [authors, filter, sort, scope]);
  const authorPage = pageWindow(pageOffset, filtered.length, AUTHOR_PAGE_SIZE);
  const visibleAuthors = filtered.slice(authorPage.offset, authorPage.offset + AUTHOR_PAGE_SIZE);
  return (
    <>
      <section className="panel">
        <div className="panelHead"><h2>{t.authors}</h2><button className="panelButton" onClick={syncAuthors}><RefreshCw size={16} />{t.syncAuthors}</button><span>{filtered.length}/{authors.length}</span></div>
        <div className="hintBox"><span>{t.authorHint}</span></div>
        <div className="authorToolbar">
          <input value={filter} onChange={event => { setFilter(event.target.value); setPageOffset(0); }} placeholder={t.authorSearch} />
          <select value={sort} onChange={event => { setSort(event.target.value); setPageOffset(0); }} title={t.sortAuthors}>
            <option value="files">{t.byFiles}</option>
            <option value="photos">{t.byPhotos}</option>
            <option value="videos">{t.byVideos}</option>
            <option value="faces">{t.byFaceGroups}</option>
            <option value="name">{t.byName}</option>
          </select>
          <select value={scope} onChange={event => { setScope(event.target.value); setPageOffset(0); }} title={t.filterAuthors}>
            <option value="all">{t.allAuthors}</option>
            <option value="with-thumb">{t.withThumb}</option>
            <option value="without-thumb">{t.withoutThumb}</option>
            <option value="with-face">{t.withFaceGroup}</option>
            <option value="without-face">{t.withoutFaceGroup}</option>
          </select>
          <div className="segmented" aria-label={t.authorView}>
            <button className={view === 'cards' ? 'active' : ''} onClick={() => setView('cards')}>{t.cardView}</button>
            <button className={view === 'table' ? 'active' : ''} onClick={() => setView('table')}>{t.tableView}</button>
          </div>
          <button onClick={() => { setFilter(''); setScope('all'); setSort('files'); setPageOffset(0); }}><RotateCcw size={16} /></button>
        </div>
      </section>
      {view === 'cards' ? (
        <section className="authorGrid">
          {!visibleAuthors.length ? <Empty label={t.noRows} /> : visibleAuthors.map(author => <AuthorCard author={author} key={author.name} openAuthor={openAuthor} renameAuthor={renameAuthor} excludeAuthor={excludeAuthor} t={t} />)}
        </section>
      ) : (
        <AuthorTable authors={visibleAuthors} openAuthor={openAuthor} renameAuthor={renameAuthor} excludeAuthor={excludeAuthor} t={t} />
      )}
      <PaginationControls offset={authorPage.offset} total={filtered.length} pageSize={AUTHOR_PAGE_SIZE} onPage={setPageOffset} t={t} />
      {selected && <CollectionViewer title={selected.name} subtitle={`${selected.files} ${t.media}`} loading={collectionLoading} error={collectionError} items={media.items || []} onDeleted={onDeleted} onPatched={onPatched} mediaZoom={mediaZoom} close={() => setSelected(null)} t={t} />}
    </>
  );
}

export function AuthorCard({ author, openAuthor, renameAuthor, excludeAuthor, t }) {
  const [target, setTarget] = useState(author.name);
  useEffect(() => setTarget(author.name), [author.name]);
  return (
    <article className="authorCard">
      <button type="button" className="authorThumb cardOpenButton" aria-label={`${t.showMedia}: ${author.name}`} onClick={() => openAuthor(author)}>
        <span>{author.name.slice(0, 2)}</span>
        <img src={`${author.thumbnail_url}?v=${encodeURIComponent(author.files)}`} alt={author.name} loading="lazy" onError={event => { event.currentTarget.style.display = 'none'; }} />
      </button>
      <div className="authorMeta">
        <strong>{author.name}</strong>
        <div className="faceStats"><span>{author.files} {t.media}</span><span>{author.photos} {t.photos}</span><span>{author.videos} {t.videos}</span><span>{author.face_groups || 0} FaceGroups</span></div>
        <form onClick={event => event.stopPropagation()} onSubmit={event => { event.preventDefault(); renameAuthor(author.name, target); }}>
          <input value={target} onChange={event => setTarget(event.target.value)} placeholder={t.renameTo} />
          <button type="submit" title={t.renameTo}><Save size={15} /></button>
        </form>
        <button className="dangerButton" onClick={event => { event.stopPropagation(); excludeAuthor(author.name); }}><Archive size={15} />{t.excludeAuthor}</button>
      </div>
    </article>
  );
}

export function AuthorTable({ authors, openAuthor, renameAuthor, excludeAuthor, t }) {
  if (!authors.length) return <section className="panel"><Empty label={t.noRows} /></section>;
  return (
    <section className="panel">
      <div className="tableWrap authorTable">
        <table>
          <thead><tr><th>{t.thumbnail}</th><th>{t.authorName}</th><th>{t.files}</th><th>{t.photos}</th><th>{t.videos}</th><th>FaceGroups</th><th>{t.showMedia}</th><th>{t.renameTo}</th><th>{t.excludeAuthor}</th></tr></thead>
          <tbody>{authors.map(author => <AuthorTableRow author={author} key={author.name} openAuthor={openAuthor} renameAuthor={renameAuthor} excludeAuthor={excludeAuthor} t={t} />)}</tbody>
        </table>
      </div>
    </section>
  );
}

export function AuthorTableRow({ author, openAuthor, renameAuthor, excludeAuthor, t }) {
  const [target, setTarget] = useState(author.name);
  useEffect(() => setTarget(author.name), [author.name]);
  return (
    <tr>
      <td><div className="authorMiniThumb"><span>{author.name.slice(0, 1)}</span><img src={`${author.thumbnail_url}?v=${encodeURIComponent(author.files)}`} alt={author.name} loading="lazy" onError={event => { event.currentTarget.style.display = 'none'; }} /></div></td>
      <td title={author.name}>{author.name}</td>
      <td>{author.files}</td>
      <td>{author.photos}</td>
      <td>{author.videos}</td>
      <td>{author.face_groups || 0}</td>
      <td><button className="panelButton miniButton" onClick={() => openAuthor(author)}><ImageIcon size={14} />{t.showMedia}</button></td>
      <td><form className="inlineForm" onSubmit={event => { event.preventDefault(); renameAuthor(author.name, target); }}><input value={target} onChange={event => setTarget(event.target.value)} /><button type="submit" title={t.renameTo}><Save size={14} /></button></form></td>
      <td><button className="dangerButton" onClick={() => excludeAuthor(author.name)}><Archive size={14} />{t.excludeAuthor}</button></td>
    </tr>
  );
}

export function FaceGroupsPanel({ faces, suggestions, authorSuggestions = [], start, busy, nameFace, mergeFace, mergeNamedFaces, onDeleted, onPatched, mediaZoom, t }) {
  const [selected, setSelected] = useState(null);
  const [media, setMedia] = useState({ items: [], total: 0 });
  const [collectionLoading, setCollectionLoading] = useState(false);
  const [collectionError, setCollectionError] = useState('');
  const [suggestionLimit, setSuggestionLimit] = useState(12);
  const [authorSuggestionLimit, setAuthorSuggestionLimit] = useState(12);
  const [faceLimit, setFaceLimit] = useState(60);
  const visibleSuggestions = suggestions.slice(0, suggestionLimit);
  const visibleAuthorSuggestions = authorSuggestions.slice(0, authorSuggestionLimit);
  const visibleFaces = faces.slice(0, faceLimit);
  async function openFace(face) {
    setSelected(face);
    setMedia({ items: [], total: 0 });
    setCollectionError('');
    setCollectionLoading(true);
    try {
      const data = await api(`/api/face-groups/${encodeURIComponent(face.face_group)}/media?limit=160`);
      setMedia(data);
    } catch (exc) {
      setCollectionError(exc.message);
    } finally {
      setCollectionLoading(false);
    }
  }
  return (
    <>
      <section className="panel">
        <div className="panelHead">
          <h2>{t.faceAuthorSuggestions || 'Author Face Suggestions'}</h2>
          <div className="panelActions">
            {start && <button className="panelButton" disabled={busy} onClick={() => start('match-face-authors')}><RefreshCw size={15} />{t.matchFaceAuthorsNow || 'Match Authors'}</button>}
            <span>{t.shown} {visibleAuthorSuggestions.length} / {authorSuggestions.length}</span>
          </div>
        </div>
        <div className="hintBox"><span>{t.faceAuthorSuggestionsHelp || 'Matches unnamed face groups against existing author prototypes in the same embedding space.'}</span></div>
        {!authorSuggestions.length ? <Empty label={t.noRows} /> : (
          <>
            <div className="mergeGrid">
              {visibleAuthorSuggestions.map((item, idx) => (
                <article className="mergeCard" key={`${item.face_group || idx}-${item.suggested_author || ''}`}>
                  <div className="mergeThumbs">
                    <div>
                      <img src={`/api/face-groups/${encodeURIComponent(item.face_group || '')}/thumbnail`} alt={item.face_group || ''} loading="lazy" onError={event => { event.currentTarget.style.display = 'none'; }} />
                      <span>{item.face_group}</span>
                    </div>
                  </div>
                  <div className="mergeMeta">
                    <div className="mergeScore">
                      <strong>{item.suggested_author}</strong>
                      <span>{t.authorMatchScore || 'Similarity'}: {item.score !== undefined ? Number(item.score).toFixed(3) : '-'}</span>
                    </div>
                    <button type="button" onClick={() => nameFace(item.face_group, item.suggested_author)}>
                      <strong>{t.confirmAuthorMatch || 'Confirm'}</strong>
                      <small>{item.face_group} → {item.suggested_author}</small>
                    </button>
                  </div>
                </article>
              ))}
            </div>
            {visibleAuthorSuggestions.length < authorSuggestions.length && <button type="button" className="reviewLoadMore" onClick={() => setAuthorSuggestionLimit(current => current + 12)}>{t.showMoreSuggestions}<span>{authorSuggestions.length - visibleAuthorSuggestions.length}</span></button>}
          </>
        )}
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.faceMergeSuggestions}</h2><span>{t.shown} {visibleSuggestions.length} / {suggestions.length}</span></div>
        <div className="hintBox"><span>{t.faceMergeHelp}</span></div>
        {!suggestions.length ? <Empty label={t.noRows} /> : (
          <>
            <div className="mergeGrid">{visibleSuggestions.map(item => <MergeCard item={item} key={`${item.left_group}-${item.right_group}`} mergeFace={mergeFace} t={t} />)}</div>
            {visibleSuggestions.length < suggestions.length && <button type="button" className="reviewLoadMore" onClick={() => setSuggestionLimit(current => current + 12)}>{t.showMoreSuggestions}<span>{suggestions.length - visibleSuggestions.length}</span></button>}
          </>
        )}
      </section>
      <section className="panel">
        <div className="panelHead"><h2>{t.faces}</h2><button className="panelButton" onClick={() => mergeNamedFaces('')}><Users size={16} />{t.mergeSameName}</button><span>{t.shown} {visibleFaces.length} / {faces.length}</span></div>
        {!faces.length ? <Empty label={t.noRows} /> : (
          <>
            <div className="faceGrid">{visibleFaces.map(face => <FaceCard face={face} key={face.face_group} openFace={openFace} nameFace={nameFace} t={t} />)}</div>
            {visibleFaces.length < faces.length && <button type="button" className="reviewLoadMore" onClick={() => setFaceLimit(current => current + 60)}>{t.showMoreFaces}<span>{faces.length - visibleFaces.length}</span></button>}
          </>
        )}
      </section>
      {selected && <CollectionViewer title={selected.actor_name || selected.face_group} subtitle={selected.face_group} loading={collectionLoading} error={collectionError} items={media.items || []} onDeleted={onDeleted} onPatched={onPatched} mediaZoom={mediaZoom} close={() => setSelected(null)} t={t} />}
    </>
  );
}

export function MergeCard({ item, mergeFace, t }) {
  const left = item.left_group;
  const right = item.right_group;
  const distance = formatFaceDistance(item.distance);
  return (
    <article className="mergeCard">
      <div className="mergeThumbs">
        <div><img src={`/api/face-groups/${left}/thumbnail`} alt={left} loading="lazy" /><span>{left}</span></div>
        <div><img src={`/api/face-groups/${right}/thumbnail`} alt={right} loading="lazy" /><span>{right}</span></div>
      </div>
      <div className="mergeMeta">
        <div className="mergeScore" title={t.faceDistanceHelp}>
          <strong>{t.faceDistance} {distance}</strong>
          <span>{t.faceDistanceHelp}</span>
        </div>
        <button title={`${right} → ${left}`} onClick={() => mergeFace(right, left)}><strong>{t.keepLeftGroup}</strong><small>{right} → {left}</small></button>
        <button title={`${left} → ${right}`} onClick={() => mergeFace(left, right)}><strong>{t.keepRightGroup}</strong><small>{left} → {right}</small></button>
      </div>
    </article>
  );
}

export function FaceCard({ face, openFace, nameFace, t }) {
  const [actor, setActor] = useState(face.actor_name || '');
  useEffect(() => setActor(face.actor_name || ''), [face.actor_name]);
  return (
    <article className="faceCard">
      <button type="button" className="thumb cardOpenButton" aria-label={`${t.showMedia}: ${face.actor_name || face.face_group}`} onClick={() => openFace(face)}>
        <img src={`${face.thumbnail_url}?v=${encodeURIComponent(face.representative_frame || '')}`} alt={face.face_group} loading="lazy" onError={event => { event.currentTarget.style.display = 'none'; }} />
      </button>
      <div className="faceMeta">
        <strong>{face.face_group}</strong>
        <span>{face.actor_name ? `${t.namedAs}: ${face.actor_name}` : t.unnamed}</span>
        <div className="faceStats"><span>{face.media || face.group_media_count || 0} {t.media}</span><span>{face.faces || face.group_face_count || 0} {t.facesCount}</span></div>
        <form onClick={event => event.stopPropagation()} onSubmit={event => { event.preventDefault(); nameFace(face.face_group, actor); }}>
          <input value={actor} onChange={event => setActor(event.target.value)} placeholder={t.nameActor} />
          <button type="submit" title={t.saveName}><Save size={15} /></button>
        </form>
      </div>
    </article>
  );
}

export function CollectionViewer({ title, subtitle, items, loading, error, onDeleted, onPatched, mediaZoom, close, t }) {
  const panelRef = useRef(null);
  const closeButtonRef = useRef(null);
  useEffect(() => {
    const previousFocus = document.activeElement;
    closeButtonRef.current?.focus();
    const onKeyDown = event => {
      if (event.key === 'Escape') {
        event.preventDefault();
        close();
        return;
      }
      if (event.key !== 'Tab') return;
      const focusable = [...(panelRef.current?.querySelectorAll('button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])') || [])];
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('keydown', onKeyDown);
      previousFocus?.focus?.();
    };
  }, []);
  return (
    <ModalPortal>
    <div className="viewerBackdrop" role="dialog" aria-modal="true" aria-label={title} onMouseDown={event => { if (event.target === event.currentTarget) close(); }}>
      <div className="viewerPanel collectionPanel" ref={panelRef}>
        <div className="viewerHead"><div><h2>{title}</h2><p>{subtitle}</p></div><button className="iconButton" ref={closeButtonRef} aria-label={t.close || 'Close'} title={t.close || 'Close'} onClick={close}><XCircle size={18} /></button></div>
        <div className="collectionBody">
          {loading && <div className="hintBox compact"><span>{t.loadingMore}</span></div>}
          {error && <div className="alert compact" role="alert">{t.loadFailed}: {error}</div>}
          {!loading && <MediaGrid items={items} onDeleted={onDeleted} onPatched={onPatched} mediaZoom={mediaZoom} t={t} />}
        </div>
      </div>
    </div>
    </ModalPortal>
  );
}
