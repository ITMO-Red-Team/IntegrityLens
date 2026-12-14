export const MAX_SOURCES = 3;

export function toggleSourceId(ids: string[], id: string): string[] {
  if (ids.includes(id)) return ids.filter(item => item !== id);
  return ids.length < MAX_SOURCES ? [...ids, id] : ids;
}
