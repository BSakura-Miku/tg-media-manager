
export const THUMBNAIL_REVISION = 'v8';

export const MEDIA_PAGE_SIZE = 48;

export const AUTHOR_PAGE_SIZE = 36;

export function compactSearchParams(values) {
  const search = new URLSearchParams();
  Object.entries(values).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    search.set(key, String(value));
  });
  return search;
}
