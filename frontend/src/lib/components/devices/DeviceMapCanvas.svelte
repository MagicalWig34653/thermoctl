<script lang="ts">
  import { onDestroy, onMount, untrack } from 'svelte';
  import { ChevronDown, ChevronRight, Maximize, Minus, Plus, RotateCcw, X } from '@lucide/svelte';
  import { Button } from '$lib/components/ui/button';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import type { MapActions } from '$lib/devices/map-actions.svelte';
  import {
    HEAD_H, MAX_ZOOM, MIN_ZOOM, NODE_W, ROW_H, TAP_ZOOM, anchors, autoLayout, bounds, clampZoom, columnHeightFor, curvePath, fitView,
    chromeHitSize, foldAll, MIN_READABLE_ZOOM, matchesSearch, nodeHeight, nodeRects, portHitSize, readableView, resolvePlacement, toWorld, visiblePorts, zoomAround,
    type Placement, type Point, type View,
  } from '$lib/devices/geometry';
  import { drawnLines, nodeDeviceId, portIndex, portLabel, rejectionReason, valvesOfDevice, zoneName } from '$lib/devices/map-logic';
  import type { DevicesClient } from '$lib/devices/client';
  import { LayoutSync, type SyncState } from '$lib/devices/layout';
  import { loadPrefs, savePrefs, type MapPrefs } from '$lib/devices/storage';
  import type { DeviceMap, MapPort } from '$lib/devices/types';

  let { map, actions, client }: { map: DeviceMap; actions: MapActions; client: DevicesClient } = $props();

  // -- Darstellung (pro Browser) -----------------------------------------------------------
  let pos = $state<Placement>({});
  let collapsedIds = $state<string[]>([]);
  let technical = $state(false);
  let query = $state('');
  let view = $state<View>({ x: 0, y: 0, k: 1 });
  let userView = $state(false); // nur dann wird die Ansicht gemerkt; sonst passt „Einpassen“ sich an
  let size = $state({ w: 0, h: 0 });
  let ready = $state(false);
  let surface: HTMLDivElement | undefined = $state();
  let root: HTMLDivElement | undefined = $state();
  let panel: HTMLDivElement | undefined = $state();
  let prefsLoaded = false;
  let touched = false; // vor der Antwort des Servers schon etwas geändert: dann gilt die eigene Änderung
  let unsent = false; // lokale Änderungen, die der Server noch nicht bestätigt hat
  let syncState = $state<SyncState>({ status: 'idle', source: null, hasDefault: false, mayDefault: false, message: null });
  let confirm = $state<'default' | 'remove' | null>(null);
  let more = $state(false); // Handy: selten gebrauchte Werkzeuge aufgeklappt
  const sync = new LayoutSync({
    get client() {
      return client;
    },
    ids: () => map.nodes.map((n) => n.id),
    onState: (s) => (syncState = s),
    onClean: () => {
      unsent = false;
      savePrefs(snapshot());
    },
  });
  onDestroy(() => sync.dispose());

  const collapsed = $derived(new Set(collapsedIds));
  const ports = $derived(portIndex(map));
  const shown = $derived(map.nodes.filter((n) => matchesSearch(n, query)));
  let dragging = $state<string | null>(null); // gezogener Knoten: verdrängt erst beim Loslassen
  const heights = $derived(new Map(map.nodes.map((n) => [n.id, nodeHeight(visiblePorts(n, technical).length, collapsed.has(n.id))])));
  const placement = $derived(resolvePlacement(
    autoLayout(map.nodes, collapsed, technical, columnHeightFor(size.w)), pos, (id) => heights.get(id) ?? 0, dragging,
  ));
  const anchorOf = $derived(anchors(shown, placement, collapsed, technical));
  const lines = $derived(drawnLines(map, new Set(Object.keys(anchorOf)), ports));
  const box = $derived(bounds(nodeRects(shown, placement, collapsed, technical)));
  const editable = $derived(map.may_edit);

  function snapshot(): MapPrefs {
    return { pos, view: userView ? view : null, collapsed: collapsedIds, technical, dirty: unsent };
  }

  /** Lokal sofort, zum Server entprellt. */
  function persist() {
    if (!prefsLoaded) return;
    touched = true;
    unsent = true;
    const prefs = snapshot();
    savePrefs(prefs);
    sync.changed(prefs);
  }

  /** Vom Server (oder aus dem Zurücksetzen) übernommener Stand ersetzt die Anzeige. */
  function apply(prefs: MapPrefs) {
    pos = prefs.pos;
    collapsedIds = prefs.collapsed;
    fitAll = false;
    if (prefs.view) {
      view = prefs.view;
      userView = true;
    } else {
      userView = false;
      if (ready) refit();
    }
  }

  async function resetLayout() {
    confirm = null;
    const next = await sync.reset(technical);
    if (next) {
      apply(next);
      savePrefs(snapshot());
    }
  }
  async function adoptServer() {
    const next = await sync.adoptServer(technical);
    if (next) {
      apply(next);
      savePrefs(snapshot());
    }
  }
  async function saveAsDefault() {
    confirm = null;
    await sync.flush();
    await sync.saveDefault(snapshot());
  }
  async function removeDefault() {
    confirm = null;
    await sync.removeDefault();
  }

  let fitAll = false; // „Einpassen“ zeigt alles, auch wenn es klein wird; die Startansicht bleibt lesbar
  function refit() {
    const next = fitAll ? fitView(box, size) : readableView(box, size);
    if (next) view = next;
  }

  onMount(() => {
    const saved = loadPrefs();
    pos = saved.pos;
    collapsedIds = saved.collapsed;
    technical = saved.technical;
    unsent = saved.dirty;
    if (saved.view) {
      view = saved.view;
      userView = true;
    }
    prefsLoaded = true;
    // Der Server hat das letzte Wort, sobald er antwortet; ohne Netz bleibt der lokale Stand.
    void sync.load(saved).then((next) => {
      if (!next) return;
      if (touched) return; // die eigene, jüngere Änderung ist schon unterwegs
      apply(next);
      savePrefs(snapshot());
    });
    const el = surface!;
    const measure = () => {
      size = { w: el.clientWidth, h: el.clientHeight };
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    // Am Handy reicht die Karte bis zum unteren Rand des ersten Bildschirms (`devices.css`).
    // Beobachtet wird die ganze Ansicht: Auch eine Zeile über der Karte verschiebt sie.
    // Aufgeklappt („Mehr“) bleibt die Höhe stehen, sonst schrumpfte die Karte.
    const fill = new ResizeObserver(() => {
      if (!more) el.style.setProperty('--dm-top', `${el.getBoundingClientRect().top + window.scrollY}px`);
    });
    fill.observe(root!);
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const factor = Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018));
      userView = true;
      view = zoomAround(view, { x: e.clientX - r.left, y: e.clientY - r.top }, factor);
      persist();
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => {
      observer.disconnect();
      fill.disconnect();
      el.removeEventListener('wheel', wheel);
    };
  });

  // Erst mit echten Containermaßen wird eine Ansicht gesetzt (nichts winzig oben links): bis
  // dahin bleibt die Welt unsichtbar. Ohne eigene Ansicht passt sich „Einpassen“ an Größe und
  // Inhalt an.
  $effect(() => {
    const w = size.w;
    const h = size.h;
    void box;
    untrack(() => {
      if (w < 40 || h < 40) return;
      if (!userView) refit();
      ready = true;
    });
  });

  // -- Zeigerbedienung ---------------------------------------------------------------------
  type Mode =
    | { kind: 'pan'; id: number; sx: number; sy: number; start: View; tap?: () => void } // tap: nicht gewischt
    | { kind: 'pinch'; start: View; d0: number; c0: Point }
    | { kind: 'node'; id: number; node: string; sx: number; sy: number; origin: Point; moved: boolean }
    | { kind: 'wire'; id: number; from: string; sx: number; sy: number; moved: boolean };
  let mode: Mode | null = null;
  const touches = new Map<number, Point>();
  let panning = $state(false);
  let cursor = $state<Point | null>(null); // Weltkoordinaten, für die Vorschaulinie
  let picked = $state<string | null>(null); // gewählter erster Anschluss (Klick- und Tastaturweg)
  let dragFrom = $state<string | null>(null); // Anschluss, von dem gerade gezogen wird
  let hover = $state<string | null>(null);
  let selectedLine = $state<string | null>(null);
  let confirmDisconnect = $state(false);

  const origin = $derived(picked ?? dragFrom);
  const originPort = $derived(origin ? (ports.get(origin) ?? null) : null);

  function local(e: PointerEvent): Point {
    const r = surface!.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  function select(id: string) {
    selectedLine = id;
    confirmDisconnect = false;
  }
  // Die Karte füllt am Handy den Bildschirm, die Auswahl darunter wäre sonst unsichtbar.
  $effect(() => {
    panel?.scrollIntoView({ block: 'nearest' });
  });

  function onSurfaceDown(e: PointerEvent) {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    const target = e.target as Element;
    const grip = target.closest<HTMLElement>('[data-grip]');
    const port = target.closest<HTMLElement>('[data-port]');
    const wire = target.closest<SVGElement>('.dm-wire-hit');
    const interactive = target.closest('.dm-collapse, .dm-hud-notice') ?? (e.pointerType === 'mouse' ? wire : null);
    const p = local(e);
    // Zwei Finger bedeuten immer Zoomen, auch wenn einer auf einer Schaltfläche oder Linie liegt.
    if (e.pointerType === 'touch') {
      if (e.isPrimary) touches.clear(); // der erste Finger beginnt eine neue Geste; Altes verwerfen
      touches.set(e.pointerId, p);
      if (touches.size === 2) {
        const [a, b] = [...touches.values()];
        mode = { kind: 'pinch', start: view, d0: Math.hypot(a.x - b.x, a.y - b.y) || 1, c0: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } };
        picked = null;
        dragFrom = null;
        surface!.setPointerCapture(e.pointerId);
        return;
      }
    }
    if (interactive) return;
    if (wire) {
      // Am Touch sind die Linien breit: Antippen wählt, Wischen verschiebt trotzdem die Karte.
      const id = wire.dataset.line!;
      mode = { kind: 'pan', id: e.pointerId, sx: p.x, sy: p.y, start: view, tap: () => select(id) };
      surface!.setPointerCapture(e.pointerId);
      return;
    }
    // Verkleinert überdecken die Griffe am Touch fast die ganze Karte: Wischen verschiebt dann die Karte.
    if (grip && !port && (e.pointerType === 'mouse' || view.k >= MIN_READABLE_ZOOM)) {
      const id = grip.dataset.grip!;
      mode = { kind: 'node', id: e.pointerId, node: id, sx: p.x, sy: p.y, origin: placement[id], moved: false };
      surface!.setPointerCapture(e.pointerId);
      return;
    }
    if (port) {
      const el = port as HTMLButtonElement;
      if (el.disabled) return;
      // Übersicht am Touch: Zeilen liegen enger als eine Fingerkuppe. Antippen vergrößert erst,
      // Wischen verschiebt wie auf dem Hintergrund -- verbunden wird nur vergrößert.
      if (e.pointerType !== 'mouse' && view.k < TAP_ZOOM) {
        const to = port.dataset.port!;
        mode = { kind: 'pan', id: e.pointerId, sx: p.x, sy: p.y, start: view, tap: () => zoomToPort(to) };
        surface!.setPointerCapture(e.pointerId);
        return;
      }
      mode = { kind: 'wire', id: e.pointerId, from: port.dataset.port!, sx: p.x, sy: p.y, moved: false };
      surface!.setPointerCapture(e.pointerId);
      return;
    }
    selectedLine = null;
    mode = { kind: 'pan', id: e.pointerId, sx: p.x, sy: p.y, start: view };
    panning = true;
    surface!.setPointerCapture(e.pointerId);
  }

  function onSurfaceMove(e: PointerEvent) {
    const p = local(e);
    cursor = toWorld(view, p);
    if (e.pointerType === 'touch' && touches.has(e.pointerId)) touches.set(e.pointerId, p);
    if (!mode) return;
    if (mode.kind === 'pinch') {
      if (touches.size < 2) return;
      const [a, b] = [...touches.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      const c = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const zoomed = zoomAround(mode.start, mode.c0, d / mode.d0);
      userView = true;
      view = { k: zoomed.k, x: zoomed.x + (c.x - mode.c0.x), y: zoomed.y + (c.y - mode.c0.y) };
      return;
    }
    if (e.pointerId !== mode.id) return;
    const dx = p.x - mode.sx;
    const dy = p.y - mode.sy;
    if (mode.kind === 'pan') {
      if (mode.tap) {
        if (Math.hypot(dx, dy) < 6) return;
        mode.tap = undefined;
      }
      userView = true;
      view = { ...mode.start, x: mode.start.x + dx, y: mode.start.y + dy };
    } else if (mode.kind === 'node') {
      if (!mode.moved && Math.hypot(dx, dy) < 4) return;
      mode.moved = true;
      dragging = mode.node;
      userView = true;
      pos = { ...pos, [mode.node]: { x: mode.origin.x + dx / view.k, y: mode.origin.y + dy / view.k } };
    } else if (mode.kind === 'wire') {
      if (!mode.moved && Math.hypot(dx, dy) < 6) return;
      if (!mode.moved) {
        mode.moved = true;
        picked = null;
        dragFrom = mode.from;
        actions.notice = null;
      }
      const under = document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>('[data-port]');
      hover = under?.dataset.port ?? null;
    }
  }

  async function onSurfaceUp(e: PointerEvent) {
    touches.delete(e.pointerId);
    const current = mode;
    if (!current) return;
    if (current.kind === 'pinch') {
      if (touches.size < 2) {
        mode = null;
        persist();
      }
      return;
    }
    if (e.pointerId !== current.id) return;
    mode = null;
    panning = false;
    dragging = null;
    if (current.kind === 'pan' && current.tap) {
      current.tap(); // nur ein Blick oder eine Auswahl, keine gespeicherte Anordnung
      return;
    }
    if (current.kind === 'pan' || current.kind === 'node') {
      persist();
      return;
    }
    // Anschluss: gezogen oder angetippt.
    const from = current.from;
    dragFrom = null;
    hover = null;
    if (current.moved) {
      const target = (document.elementFromPoint(e.clientX, e.clientY)?.closest<HTMLElement>('[data-port]'))?.dataset.port;
      if (target && target !== from) await attempt(from, target);
      return;
    }
    activate(from);
  }

  function onCancel(e: PointerEvent) {
    touches.delete(e.pointerId);
    if (mode?.kind === 'pinch' && touches.size < 2) mode = null;
    mode = null;
    panning = false;
    dragging = null;
    dragFrom = null;
    hover = null;
  }

  /** Anschluss angetippt oder mit der Tastatur bestätigt: ersten wählen, zweiten verbinden. */
  function activate(id: string) {
    if (!editable) return;
    actions.notice = null;
    if (picked === null) {
      picked = id;
      return;
    }
    if (picked === id) {
      picked = null;
      return;
    }
    const first = picked;
    void attempt(first, id);
  }

  async function attempt(a: string, b: string) {
    picked = null;
    await actions.connect(a, b);
  }

  function onPortKey(e: KeyboardEvent, id: string) {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      activate(id);
    }
  }

  function cancelAll() {
    picked = null;
    dragFrom = null;
    mode = null;
    panning = false;
    dragging = null;
    selectedLine = null;
    confirmDisconnect = false;
    hover = null;
  }

  function onWindowKey(e: KeyboardEvent) {
    if (e.key === 'Escape') cancelAll();
  }

  // -- Knoten ------------------------------------------------------------------------------
  function toggle(id: string) {
    collapsedIds = collapsed.has(id) ? collapsedIds.filter((c) => c !== id) : [...collapsedIds, id];
    persist();
  }

  function foldEverything(collapse: boolean) {
    collapsedIds = foldAll(map.nodes, collapse);
    persist();
  }

  function nudge(e: KeyboardEvent, id: string) {
    const step = e.shiftKey ? 64 : 16;
    const d: Record<string, Point> = {
      ArrowLeft: { x: -step, y: 0 }, ArrowRight: { x: step, y: 0 }, ArrowUp: { x: 0, y: -step }, ArrowDown: { x: 0, y: step },
    };
    const move = d[e.key];
    if (!move) return;
    e.preventDefault();
    const at = placement[id];
    userView = true;
    pos = { ...pos, [id]: { x: at.x + move.x, y: at.y + move.y } };
    persist();
  }

  // -- Ansicht -----------------------------------------------------------------------------
  function zoomBy(factor: number) {
    userView = true;
    view = zoomAround(view, { x: size.w / 2, y: size.h / 2 }, factor);
    persist();
  }
  /** Vergrößert auf `TAP_ZOOM` und rückt den Anschluss in die Mitte der Karte. */
  function zoomToPort(id: string) {
    const at = anchorOf[id];
    if (!at) return;
    userView = true;
    view = { k: TAP_ZOOM, x: size.w / 2 - at.x * TAP_ZOOM, y: size.h / 2 - at.y * TAP_ZOOM };
  }
  function fitNow() {
    userView = false;
    fitAll = true;
    refit();
    persist();
  }
  /** Nur Darstellung: gemerkte Positionen verwerfen, Anordnung neu, einpassen. Kein Serveraufruf. */
  function arrange() {
    pos = {};
    userView = false;
    fitAll = false;
    refit();
    persist();
  }
  function setTechnical(v: boolean) {
    technical = v; // bleibt in diesem Browser, geht nie zum Server
    savePrefs(snapshot());
  }

  // -- Anzeige -----------------------------------------------------------------------------
  const KIND_CLASSES = new Set(['temperature', 'humidity', 'contact', 'presence', 'command']);
  const kindClass = (kind: string | null) => `dm-kind-${kind && KIND_CLASSES.has(kind) ? kind : 'unknown'}`;
  const kindOf = (id: string) => ports.get(id)?.kind ?? null;

  function portState(port: MapPort): 'active' | 'fit' | 'unfit' | 'idle' {
    if (!originPort) return 'idle';
    if (port.id === originPort.id) return 'active';
    return rejectionReason(map, originPort, port) ? 'unfit' : 'fit';
  }
  function portTitle(port: MapPort): string {
    if (originPort && port.id !== originPort.id) {
      const reason = rejectionReason(map, originPort, port);
      if (reason) return `Passt nicht: ${reason}`;
    }
    return port.blocked_reason ? `${port.tooltip} ${port.blocked_reason}`.trim() : port.tooltip;
  }
  const hoverReason = $derived.by(() => {
    if (!originPort || !hover || hover === originPort.id) return null;
    const target = ports.get(hover);
    return target ? rejectionReason(map, originPort, target) : null;
  });

  const draftPath = $derived.by(() => {
    if (!originPort || !cursor) return null;
    const a = anchorOf[originPort.id];
    if (!a) return null;
    const hit = hover ? anchorOf[hover] : undefined;
    const end = hit ?? cursor;
    return originPort.direction === 'out' ? curvePath(a, end) : curvePath(end, a);
  });

  const selected = $derived(map.connections.find((c) => c.id === selectedLine) ?? null);
  const kindLegend = $derived(Object.entries(map.kind_labels));
  const valveList = $derived(
    map.valve_assignments.map((v) => ({
      ...v,
      device: map.nodes.find((n) => nodeDeviceId(n) === v.device_id)?.name ?? `Gerät ${v.device_id}`,
      zone: zoneName(map, v.zone_id),
      description: map.valve_modes.find((m) => m.code === v.mode)?.description ?? '',
    })),
  );

  async function removeSelected() {
    if (!selected) return;
    if (!confirmDisconnect) {
      confirmDisconnect = true;
      return;
    }
    const id = selected.id;
    confirmDisconnect = false;
    selectedLine = null;
    await actions.disconnect(id);
  }
</script>

<svelte:window onkeydown={onWindowKey} />

<div class="grid grid-cols-[minmax(0,1fr)] gap-3" data-testid="device-map" bind:this={root}>
  <div class="dm-toolbar">
    <label class="sr-only" for="dm-search">Gerätekarte durchsuchen</label>
    <input
      id="dm-search"
      type="search"
      class={['h-10 min-w-48 flex-1 rounded-lg border bg-background px-3 sm:max-w-xs', !more && !query && 'max-sm:hidden']}
      placeholder="Gerät oder Raum suchen …"
      bind:value={query}
    />
    <div class="flex flex-wrap items-center gap-1" role="group" aria-label="Ansicht">
      <Button variant="outline" size="icon" aria-label="Karte verkleinern" disabled={view.k <= MIN_ZOOM} onclick={() => zoomBy(1 / 1.25)}><Minus size={16} aria-hidden="true" /></Button>
      <span class="w-12 text-center text-sm tabular-nums" aria-live="polite" data-testid="zoom-label">{Math.round(view.k * 100)} %</span>
      <Button variant="outline" size="icon" aria-label="Karte vergrößern" disabled={view.k >= MAX_ZOOM} onclick={() => zoomBy(1.25)}><Plus size={16} aria-hidden="true" /></Button>
      <Button variant="outline" class="max-sm:size-10 max-sm:px-0" aria-label="Einpassen" title="Alles einpassen" onclick={fitNow}><Maximize size={16} aria-hidden="true" /><span class="max-sm:sr-only">Einpassen</span></Button>
      <Button variant="outline" class="max-sm:size-10 max-sm:px-0" aria-label="Automatisch anordnen" title="Ordnet die Karten neu an und merkt sich das als Ihre Anordnung." onclick={arrange}><RotateCcw size={16} aria-hidden="true" /><span class="max-sm:sr-only">Automatisch anordnen</span></Button>
      <Button variant="outline" class="min-h-10 sm:hidden" data-testid="map-more" aria-expanded={more} aria-controls="dm-more" onclick={() => (more = !more)}>
        {more ? 'Weniger' : 'Mehr'}
      </Button>
    </div>
    <div id="dm-more" class={more ? 'contents' : 'contents max-sm:hidden'}>
    <div class="flex flex-wrap items-center gap-1" role="group" aria-label="Karten ein- und ausklappen">
      <Button variant="outline" class="min-h-10" data-testid="fold-collapse" onclick={() => foldEverything(true)}>Alle einklappen</Button>
      <Button variant="outline" class="min-h-10" data-testid="fold-expand" onclick={() => foldEverything(false)}>Alle ausklappen</Button>
    </div>
    <div class="flex flex-wrap items-center gap-1" role="group" aria-label="Gespeicherte Anordnung">
      <Button variant="outline" class="min-h-10" data-testid="layout-reset" title="Löscht Ihre gespeicherte Anordnung. Es gilt wieder die Vorgabe oder die automatische Anordnung." onclick={resetLayout}>Anordnung zurücksetzen</Button>
      {#if syncState.mayDefault}
        {#if confirm === 'default'}
          <Button class="min-h-10" data-testid="layout-default-confirm" onclick={saveAsDefault}>Wirklich für alle speichern</Button>
          <Button variant="ghost" class="min-h-10" onclick={() => (confirm = null)}>Abbrechen</Button>
        {:else if confirm === 'remove'}
          <Button variant="destructive" class="min-h-10" data-testid="layout-remove-confirm" onclick={removeDefault}>Vorgabe wirklich entfernen</Button>
          <Button variant="ghost" class="min-h-10" onclick={() => (confirm = null)}>Abbrechen</Button>
        {:else}
          <Button variant="outline" class="min-h-10" data-testid="layout-default" title="Ihre jetzige Anordnung wird zur Vorgabe für alle, die keine eigene gespeichert haben." onclick={() => (confirm = 'default')}>Als Vorgabe für alle speichern</Button>
          {#if syncState.hasDefault}
            <Button variant="outline" class="min-h-10" data-testid="layout-remove" onclick={() => (confirm = 'remove')}>Vorgabe entfernen</Button>
          {/if}
        {/if}
      {/if}
    </div>
    <label class="flex min-h-10 items-center gap-2 text-sm">
      <input type="checkbox" class="size-4" checked={technical} onchange={(e) => setTechnical(e.currentTarget.checked)} />
      technische Werte zeigen
    </label>
    </div>
  </div>

  <p class="m-0 text-sm text-muted-foreground" role="status" data-testid="layout-status" data-state={syncState.status} data-source={syncState.source ?? ''}>
    {#if syncState.status === 'saving' || syncState.status === 'pending'}Anordnung wird gespeichert …
    {:else if syncState.status === 'saved'}Anordnung gespeichert.
    {:else if syncState.status === 'offline' || syncState.status === 'error'}{syncState.message}
    {:else if syncState.source === 'default'}Es gilt die Vorgabe für alle. Wenn Sie etwas verschieben, wird daraus Ihre eigene Anordnung.
    {/if}
  </p>
  {#if syncState.status === 'conflict'}
    <Notice tone="warn">
      <span>{syncState.message}</span>
      <span class="ml-2 inline-flex flex-wrap gap-1">
        <Button variant="outline" data-testid="layout-adopt" onclick={adoptServer}>Neu laden</Button>
        <Button variant="outline" data-testid="layout-keep" onclick={() => sync.keepMine()}>Meine Anordnung behalten</Button>
      </span>
    </Notice>
  {/if}

  <div class={['dm-legend max-sm:text-xs', !more && 'max-sm:hidden!']} aria-label="Legende">
    {#each kindLegend as [code, label] (code)}
      <span class={kindClass(code)}><i></i>{label}</span>
    {/each}
    <span>Ausgang rechts (voller Punkt) → Eingang links (hohler Punkt)</span>
  </div>

  <div class="dm-frame">
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div
      bind:this={surface}
      class="dm-surface"
      role="group"
      aria-label="Gerätekarte"
      data-testid="map-surface"
      data-panning={panning}
      data-ready={ready}
      onpointerdown={onSurfaceDown}
      onpointermove={onSurfaceMove}
      onpointerup={onSurfaceUp}
      onpointercancel={onCancel}
    >
      <div class="dm-world" data-ready={ready} data-testid="map-world" style:transform={`translate(${view.x}px, ${view.y}px) scale(${view.k})`} style:--dm-port-hit={`${portHitSize(view.k)}px`} style:--dm-chrome-hit={`${chromeHitSize(view.k)}px`}>
        <svg class="dm-wires" aria-hidden="false" role="group" aria-label="Verbindungen">
          {#each lines as line (line.id)}
            {@const a = anchorOf[line.out]}
            {@const b = anchorOf[line.in]}
            {#if a && b}
              <g class={kindClass(line.kind)}>
                <path class="dm-wire" data-testid="wire" data-line={line.id} data-out={line.out} data-in={line.in} data-selected={selectedLine === line.id} d={curvePath(a, b)} />
                <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                <path
                  class="dm-wire-hit"
                  role="button"
                  tabindex="0"
                  aria-label={`Verbindung ${line.title}`}
                  aria-pressed={selectedLine === line.id}
                  data-line={line.id}
                  d={curvePath(a, b)}
                  onclick={() => select(line.id)}
                  onkeydown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(line.id); } }}
                ><title>{line.title}</title></path>
              </g>
            {/if}
          {/each}
          {#if draftPath && originPort}
            <g class={kindClass(originPort.kind)}><path class="dm-wire" data-draft="true" data-testid="draft-wire" d={draftPath} /></g>
          {/if}
        </svg>

        {#each shown as node (node.id)}
          {@const at = placement[node.id]}
          {@const list = visiblePorts(node, technical)}
          {@const shut = collapsed.has(node.id)}
          {@const valves = node.kind === 'device' ? valvesOfDevice(map, nodeDeviceId(node)) : []}
          {#if at}
            <section
              class="dm-node"
              data-testid="map-node"
              data-node={node.id}
              data-kind={node.kind}
              style:left={`${at.x}px`}
              style:top={`${at.y}px`}
              style:height={`${nodeHeight(list.length, shut)}px`}
              aria-label={node.name}
            >
              <div class="dm-node-body"></div>
              <div class="dm-head">
                <button type="button" class="dm-grip" data-grip={node.id} aria-label={`${node.name} verschieben (Pfeiltasten)`} onkeydown={(e) => nudge(e, node.id)}>
                  <span class="dm-title" title={node.name}>{node.name}</span>
                  <span class="dm-sub">
                    {node.kind === 'zone' ? 'Raum' : 'Gerät'}{#each valves as v (v.assignment_id)}{' '}· {v.mode_label}{/each}
                  </span>
                </button>
                <button type="button" class="dm-collapse" aria-expanded={!shut} aria-label={`${node.name} ${shut ? 'ausklappen' : 'einklappen'}`} onclick={() => toggle(node.id)}>
                  {#if shut}<ChevronRight size={16} aria-hidden="true" />{:else}<ChevronDown size={16} aria-hidden="true" />{/if}
                </button>
              </div>
              {#if !shut}
                {#each list as port, i (port.id)}
                  {@const state = portState(port)}
                  <div class="dm-row" data-dir={port.direction} data-technical={port.technical} style:top={`${HEAD_H + i * ROW_H}px`}>
                    <span class="dm-label" title={port.tooltip || port.label}>{portLabel(port, technical)}</span>
                    <button
                      type="button"
                      class="dm-port {kindClass(port.kind)}"
                      data-port={port.id}
                      data-testid="port"
                      data-dir={port.direction}
                      data-technical={port.technical}
                      data-state={state}
                      disabled={!editable || port.technical}
                      aria-label={`${port.direction === 'out' ? 'Ausgang' : 'Eingang'} ${port.label} von ${node.name}${port.technical ? ' (technisch)' : ''}${state === 'unfit' ? ' – passt nicht' : ''}`}
                      aria-pressed={picked === port.id}
                      title={portTitle(port)}
                      onkeydown={(e) => onPortKey(e, port.id)}
                      onpointerenter={() => (hover = port.id)}
                      onpointerleave={() => (hover = null)}
                      onfocus={() => (hover = port.id)}
                      onblur={() => (hover = null)}
                    ><span class="dm-dot"></span></button>
                  </div>
                {/each}
              {/if}
            </section>
          {/if}
        {/each}
        <!-- Eine Linie zwischen zwei Kacheln derselben Spalte (etwa Fühler → Anzeige) läuft hinter
             den Kacheln und wäre unsichtbar: dieselben Kurven noch einmal gestrichelt darüber,
             ohne Zeiger und ohne Vorlesetext (die Linie selbst trägt beides). -->
        <svg class="dm-wires dm-wires-over" aria-hidden="true">
          {#each lines as line (line.id)}
            {@const a = anchorOf[line.out]}
            {@const b = anchorOf[line.in]}
            {#if a && b}
              <g class={kindClass(line.kind)}><path class="dm-wire-ghost" data-line={line.id} d={curvePath(a, b)} /></g>
            {/if}
          {/each}
        </svg>
      </div>
      {#if !ready}
        <div class="dm-empty" role="status">Karte wird vorbereitet …</div>
      {:else if !shown.length}
        <div class="dm-empty">{map.nodes.length ? 'Keine Geräte oder Räume zur Suche gefunden.' : 'Es gibt noch keine Geräte oder Räume.'}</div>
      {/if}
    </div>
    <div class="dm-hud">
      {#if actions.notice}
        <div class="dm-hud-notice" data-testid="map-notice">
          <div class="min-w-0 flex-1"><Notice tone={actions.notice.tone}>{actions.notice.text}</Notice></div>
          <button type="button" class="dm-hud-close" aria-label="Meldung schließen" onclick={() => (actions.notice = null)}><X size={16} aria-hidden="true" /></button>
        </div>
      {/if}
      <div class="dm-hud-status" role="status" aria-live="polite" data-testid="map-status">
        {#if originPort}
          <strong>{originPort.label}</strong> gewählt.
          {#if hoverReason}<span class="text-destructive">Passt nicht: {hoverReason}</span>{:else}<span class="pointer-coarse:hidden">Zweiten Anschluss wählen oder ziehen. Esc bricht ab.</span><span class="hidden pointer-coarse:inline">Zweiten Punkt antippen; erneut antippen bricht ab.</span>{/if}
        {:else if !editable}
          Nur Ansicht: Für das Verbinden fehlt die Berechtigung.
        {:else}
          <span class="pointer-coarse:hidden">Zum Verbinden einen Anschluss ziehen oder nacheinander zwei Anschlüsse wählen.</span>
          <span class="hidden pointer-coarse:inline">{view.k < TAP_ZOOM ? 'Punkt antippen: erst vergrößern, dann verbinden.' : 'Zum Verbinden nacheinander zwei Punkte antippen.'}</span>
        {/if}
      </div>
    </div>
  </div>

  {#if selected}
    <div class="grid gap-2 rounded-xl border bg-card p-3 sm:flex sm:items-center sm:justify-between" data-testid="line-panel" bind:this={panel}>
      <div class="min-w-0">
        <p class="m-0 font-medium">{selected.title}</p>
        {#if selected.display_status}
          <p class="m-0 text-sm" data-testid="line-display-status" data-state={selected.display_status.state}>{selected.display_status.text}</p>
        {/if}
        <p class="m-0 text-sm text-muted-foreground">
          {selected.editable ? 'Beim Lösen kann sich die Betriebsart eines Ventils ändern; der Server meldet das Ergebnis.' : 'Diese Verbindung kannst du nicht ändern.'}
        </p>
      </div>
      <div class="flex gap-2">
        {#if selected.editable}
          <Button variant="destructive" disabled={actions.busy} onclick={removeSelected}>{confirmDisconnect ? 'Wirklich trennen' : 'Trennen'}</Button>
        {/if}
        <Button variant="ghost" onclick={cancelAll}>Schließen</Button>
      </div>
    </div>
  {/if}

  {#if valveList.length}
    <section aria-labelledby="valves-title" class="rounded-xl border bg-card p-3">
      <h3 id="valves-title" class="m-0 text-base">Thermostatventile und ihre Betriebsart</h3>
      <p class="mb-2 text-sm text-muted-foreground">Die Betriebsart folgt aus den Linien zwischen Raum und Ventil; der Server bestimmt sie.</p>
      <ul class="m-0 grid list-none gap-1 p-0 text-sm">
        {#each valveList as v (v.assignment_id)}
          <li data-testid="valve-mode"><strong>{v.device}</strong> in {v.zone}: <span class="font-medium">{v.mode_label}</span>{#if v.description}{' – ' + v.description}{/if}</li>
        {/each}
      </ul>
    </section>
  {/if}
</div>
