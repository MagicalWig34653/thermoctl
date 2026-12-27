// Minimaler Router ohne Hash: die Oberfläche liegt unter `{prefix}/app/...`, der Server
// liefert für jeden Direktlink dieselbe Hülle aus (thermoctl/web/spa_views.py). Die reine
// Pfadlogik steht in `paths.ts`, damit sie ohne Svelte testbar ist.

import { appHref, internalTarget, relativePath, splitTarget } from './paths';
import { hasUnsaved, mayLeave } from './unsaved';

export { APP_SEGMENT, relativePath } from './paths';

export function createRouter(prefix: string) {
  const current = () => `${relativePath(window.location.pathname, prefix)}`;
  let path = $state(splitTarget(current()).path);
  let search = $state(window.location.search);

  // Position in the history, so a refused "back" can be undone (B3).
  let position: number = window.history.state?.position ?? 0;
  const ask = (question: string) => window.confirm(question);
  let undoing = false;

  function sync(scroll = true) {
    path = splitTarget(current()).path;
    search = window.location.search;
    if (scroll) window.scrollTo(0, 0);
  }
  window.addEventListener('popstate', () => {
    const target: number = window.history.state?.position ?? 0;
    if (undoing) {
      undoing = false;
      return;
    }
    if (splitTarget(current()).path !== path && target !== position && !mayLeave(ask)) {
      undoing = true;
      window.history.go(position - target);
      return;
    }
    position = target;
    sync();
  });
  // Reload, closing the tab and links that leave the app: the browser asks itself.
  window.addEventListener('beforeunload', (event) => {
    if (hasUnsaved()) event.preventDefault();
  });

  /** `keepScroll`: nur die Auswahl in der Adresse ändern (z. B. Raumwahl), nicht nach oben springen. */
  function navigate(to: string, options: { replace?: boolean; keepScroll?: boolean } = {}) {
    const href = appHref(prefix, to);
    if (splitTarget(to).path !== path && !options.replace && !mayLeave(ask)) return;
    if (options.replace) window.history.replaceState({ position }, '', href);
    else window.history.pushState({ position: ++position }, '', href);
    sync(!options.keepScroll);
  }

  return {
    get path() {
      return path;
    },
    get search() {
      return search;
    },
    navigate,
    /** Klick auf einen Verweis in die Oberfläche: ohne Neuladen navigieren. Alles andere
     *  (Strg/Cmd-Klick, neues Fenster, Verweise auf alte HTML-Seiten) bleibt dem Browser. */
    handleClick(event: MouseEvent) {
      if (event.defaultPrevented || event.button !== 0) return;
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const anchor = (event.target as Element | null)?.closest?.('a');
      if (!anchor || anchor.target || anchor.hasAttribute('download')) return;
      const to = internalTarget(anchor.href, prefix, window.location.origin);
      if (to === null) return;
      event.preventDefault();
      navigate(to);
    },
  };
}

export type Router = ReturnType<typeof createRouter>;
