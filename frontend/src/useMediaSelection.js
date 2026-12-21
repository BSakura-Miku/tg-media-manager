import { useRef, useState } from 'react';
import { api } from './api.js';

export function useMediaSelection(onPatched) {
  const generation = useRef(0);
  const [view, setView] = useState(null);

  async function open(item) {
    const token = ++generation.current;
    setView({ token, item, loading: true });
    try {
      const data = await api(`/api/media/${item.id}`);
      if (token !== generation.current) return;
      setView({ token, item, detail: data });
      onPatched?.(data);
    } catch (error) {
      if (token === generation.current) setView({ token, item, error: error.message });
    }
  }

  // Callbacks belong to the selection that started the edit, even after A → B → A.
  async function reloadSelected(id) {
    if (id !== view?.item.id) return;
    const data = await api(`/api/media/${id}`);
    if (view.token === generation.current) {
      setView({ ...view, detail: data });
    }
    onPatched?.(data);
    return data;
  }

  function close() {
    if (view?.token !== generation.current) return;
    generation.current += 1;
    setView(null);
  }

  return {
    selected: view?.item, detail: view?.detail, detailLoading: Boolean(view?.loading),
    detailError: view?.error || '', selectionKey: view?.token, open, reloadSelected, close,
  };
}
