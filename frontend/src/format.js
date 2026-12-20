
export function formatSeconds(value) {
  const seconds = Math.max(0, Math.floor(Number(value || 0)));
  const minutes = Math.floor(seconds / 60);
  const remain = seconds % 60;
  return `${minutes}:${String(remain).padStart(2, '0')}`;
}

export function mediaResolutionLabel(item) {
  const raw = String(item?.resolution || item?.quality || '').trim();
  if (!raw || raw.toLowerCase() === 'na' || raw.toLowerCase() === 'resna') return '';
  const normalized = raw.replace(/[×X]/g, 'x');
  const match = normalized.match(/(\d{3,5})x(\d{3,5})/);
  if (match) {
    const width = Number(match[1]);
    const height = Number(match[2]);
    if (width >= 3800 || height >= 2100) return '4K';
    if (height >= 1400) return `${Math.round(height / 10) * 10}p`;
    return `${height}p`;
  }
  if (/4k/i.test(raw)) return '4K';
  const pMatch = raw.match(/\b(2160|1440|1080|720|480)p\b/i);
  if (pMatch) return `${pMatch[1]}p`;
  return raw.length > 12 ? `${raw.slice(0, 11)}…` : raw;
}
