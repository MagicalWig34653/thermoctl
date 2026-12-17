// Handybreite: unterhalb von Tailwinds `sm`.
const query = () => (typeof window === 'undefined' ? null : window.matchMedia('(max-width: 639px)'));

export const isPhone = (): boolean => query()?.matches ?? false;

export function watchPhone(change: (phone: boolean) => void): () => void {
  const media = query();
  const listener = () => change(media?.matches ?? false);
  media?.addEventListener('change', listener);
  return () => media?.removeEventListener('change', listener);
}
