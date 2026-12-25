// Unsaved input (B3): a form with changes holds the page; leaving it asks first.
// Pure module (no Svelte), so the node tests can load it.

const holders = new Set<symbol>();

export const LEAVE_QUESTION = 'Deine Änderungen sind noch nicht gespeichert. Seite trotzdem verlassen?';

/** Marks unsaved input; call the returned function once it is saved, discarded or gone. */
export function hold(): () => void {
  const token = Symbol();
  holders.add(token);
  return () => void holders.delete(token);
}

export function mayLeave(ask: (question: string) => boolean): boolean {
  return holders.size === 0 || ask(LEAVE_QUESTION);
}

export function hasUnsaved(): boolean {
  return holders.size > 0;
}
