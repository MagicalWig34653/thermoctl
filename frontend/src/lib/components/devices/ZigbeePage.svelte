<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { MoveHorizontal, RefreshCw, TriangleAlert } from '@lucide/svelte';
  import { useApp } from '$lib/context';
  import { Button } from '$lib/components/ui/button';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import { toFailure } from '$lib/rooms/logic';
  import {
    DIAGRAM_MIN_SCALE, EMPTY_MAP_TEXT, KIND_LABEL, LQI_NOTE, absoluteTime, canRefresh, createZigbeeClient, formatRemaining,
    diagramLabel, initialAlignment, initialScrollLeft, userScrollDetector, linkStroke, lqiPercent, nodesWeakestFirst, pageNotice, pollIntervalMs, qualityLabel, qualityOfLqi, refreshFailure, relativeAge, roomsLabel,
    sourceText, stateBadge, throttleRemainingS, waitHintVisible,
  } from '$lib/devices/zigbee';
  import {
    LQI_LABEL, NAME_SIZE, SMALL_SIZE, canvasMeasure, labelObstacles, layoutZigbeeMap, lqiLabelAt, nodeRadius, type PlacedNode,
  } from '$lib/devices/zigbee-layout';
  import type { ZigbeeLink, ZigbeeMap, ZigbeeNode } from '$lib/devices/zigbee-types';
  import { appHref } from '$lib/paths';

  // Zigbee-Netz: Karte aus Zigbee2MQTT (`/ui-api/zigbee-map`). Empfangsstärke nur als LQI; RSSI liefert
  // Zigbee2MQTT in der Netzkarte nicht. Die Liste darunter ist die barrierefreie und mobile Darstellung.
  const { api, prefix, session } = useApp();
  const client = createZigbeeClient(api);

  let map = $state<ZigbeeMap | null>(null);
  let loadError = $state<string | null>(null);
  let busy = $state(false);
  let notice = $state<{ tone: 'error' | 'warn'; text: string } | null>(null);
  let localUntil = $state<number | null>(null);
  let now = $state(Date.now());
  let generation = 0;
  type Selection = { kind: 'node'; id: string } | { kind: 'link'; key: string } | null;
  let selected = $state<Selection>(null);
  let groupByRoom = $state(false);
  let hoverLink = $state<string | null>(null);

  async function load() {
    const mine = ++generation;
    try {
      const value = await client.map();
      if (mine !== generation) return;
      map = value;
      loadError = null;
    } catch (error) {
      if (mine !== generation) return;
      loadError = toFailure(error, 'read').message;
    }
  }

  onMount(() => {
    void load();
    const tick = setInterval(() => (now = Date.now()), 1000);
    return () => {
      generation += 1;
      clearInterval(tick);
    };
  });

  // Läuft eine Anfrage, wird alle 5 s nachgeladen; nach einem Abruf ohne Ergebnis alle 15 s, bis die
  // späte Karte kommt oder neu abgerufen wird (`pollIntervalMs`).
  const pollEvery = $derived(map ? pollIntervalMs(map.state, map.request_timed_out) : null);
  // Der Knopf dreht sich nur, solange die Anfrage wirklich läuft, nicht beim späten Nachladen.
  const running = $derived(map ? map.state === 'requested' && !map.request_timed_out : false);
  $effect(() => {
    if (pollEvery === null) return;
    const timer = setInterval(() => void load(), pollEvery);
    return () => clearInterval(timer);
  });

  async function refresh() {
    if (busy) return;
    busy = true;
    notice = null;
    try {
      generation += 1;
      map = await client.refresh();
    } catch (error) {
      const f = refreshFailure(error);
      if (f.kind === 'throttled' && f.retryAfterS !== null) localUntil = Date.now() + f.retryAfterS * 1000;
      notice = { tone: f.kind === 'throttled' ? 'warn' : 'error', text: f.message };
      if (f.kind === 'throttled' || f.kind === 'unavailable') void load();
    } finally {
      busy = false;
    }
  }

  const remaining = $derived(map ? throttleRemainingS(map, now, localUntil) : 0);
  const refreshable = $derived(map ? canRefresh(map, now, localUntil, busy) : false);
  const badge = $derived(map ? stateBadge(map.state, map.request_timed_out) : null);
  // Link auf „Verbindungen“ nur, wenn die Seite in der Navigation dieser Person steht (Darstellung;
  // der Server prüft erneut). Sonst nennt der Hinweis den Weg in Worten.
  const connections = $derived((session.bootstrap?.navigation ?? []).some((i) => i.path === '/interfaces'));
  const info = $derived(map ? pageNotice(map, now, { connections }) : null);
  const waitShown = $derived(map ? waitHintVisible(map, remaining) : false);
  const stand = $derived(map ? relativeAge(map.taken_at, now) : null);

  // -- Diagramm -------------------------------------------------------------------------------
  // Beschriftungen werden im Browser gemessen (Canvas, Schrift der Seite): Breite Zeichen wie
  // Vollbreite oder CJK bekommen ihren echten Platz, nicht eine Pauschale je Zeichen.
  const measure = canvasMeasure();
  const layout = $derived(map ? layoutZigbeeMap(map.nodes, map.links, measure) : null);
  const placed = $derived(new Map<string, PlacedNode>((layout?.nodes ?? []).map((n) => [n.id, n])));
  const byId = $derived(new Map<string, ZigbeeNode>((map?.nodes ?? []).map((n) => [n.id, n])));
  const linkKey = (l: ZigbeeLink) => `${l.source}|${l.target}`;
  const drawnLinks = $derived(
    (map?.links ?? [])
      .filter((l) => placed.has(l.source) && placed.has(l.target))
      .sort((a, b) => {
        const rank = { good: 0, fair: 1, weak: 2 } as const;
        return rank[a.quality] - rank[b.quality] || (linkKey(a) < linkKey(b) ? -1 : 1);
      }),
  );
  const rows = $derived(nodesWeakestFirst(map?.nodes ?? []));
  const roomGroups = $derived.by(() => {
    const groups = new Map<string, ZigbeeNode[]>();
    for (const n of rows) {
      for (const room of n.rooms.length ? n.rooms : ['Ohne Raum']) {
        const group = groups.get(room);
        if (group) group.push(n);
        else groups.set(room, [n]);
      }
    }
    return [...groups].sort(([a], [b]) => a.localeCompare(b, 'de'));
  });
  const groups = $derived(groupByRoom ? roomGroups : [['', rows] as const]);

  // Große Netze: Das Diagramm wird bis `DIAGRAM_MIN_SCALE` verkleinert, nie so weit, dass eine
  // Schrift unter 11 px fällt; passt es dann noch nicht, steht es in einem eigenen, seitlich
  // verschiebbaren Bereich. Der erste Ausschnitt zeigt das Koordinatorsymbol ganz und so viele
  // schwache Geräte wie möglich (`initialScrollLeft`). Gesetzt wird er, sobald der Bereich
  // verschiebbar wird, auch erst nach einer Größenänderung (`initialAlignment`); solange er
  // verschiebbar bleibt, springt er nicht mehr, auch nicht nach eigenem Verschieben oder beim
  // Nachladen. Passt das Diagramm zwischendurch ganz hinein, kommt er beim Schmalerwerden erneut.
  // Eigenes Verschieben erkennt `userScrollDetector` an echter Eingabe am Bereich (Mausrad, Zeiger,
  // Tasten), nicht am Scroll-Ereignis allein: Das Zurücksetzen durch den Browser zählt nie.
  let scroller = $state<HTMLDivElement | null>(null);
  let scrollable = $state(false);
  // Hat der Bereich den Fokus, bleibt er Tab-Halt, auch wenn er nach einer Größenänderung ganz
  // hineinpasst: Verschwindet `tabindex` am fokussierten Element, nimmt Chromium ihm den Fokus,
  // und er fiele auf `body`. Erst beim Verlassen (blur) entfallen Tab-Halt und Abschnitt.
  let scrollFocused = $state(false);
  const scrollStop = $derived(scrollable || scrollFocused);
  let alignment = $state.raw<ReturnType<typeof initialAlignment> | null>(null);
  const weakFirst = $derived(rows.filter((n) => n.weak).map((n) => n.id));
  function firstView(el: HTMLDivElement): number {
    // Lage im Inhalt (px) aus dem gezeichneten Diagramm: Symbol, Warnzeichen und Beschriftung.
    const box = el.getBoundingClientRect();
    const span = (e: Element) => {
      const r = e.getBoundingClientRect();
      return { x0: r.left - box.left + el.scrollLeft, x1: r.right - box.left + el.scrollLeft };
    };
    const groups = new Map([...el.querySelectorAll<SVGGElement>('[data-node]')].map((g) => [g.dataset.node, g]));
    const symbol = el.querySelector('[data-node][data-kind=coordinator] > rect');
    const c = symbol ? span(symbol) : { x0: el.scrollWidth / 2, x1: el.scrollWidth / 2 };
    const spans = untrack(() => weakFirst).flatMap((id) => {
      const g = groups.get(id);
      return g ? [span(g)] : [];
    });
    return initialScrollLeft(el.clientWidth, el.scrollWidth, c, spans);
  }
  $effect(() => {
    const el = scroller;
    if (!el) return;
    const a = initialAlignment(el, () => firstView(el));
    const d = userScrollDetector(() => a.userScrolled());
    const check = () => {
      // Eine Größenänderung ist nie eigenes Verschieben: Ein Zurücksetzen durch den Browser kurz
      // nach einer Taste zählt so nicht (Codex-Nachprüfung zu 69407f26).
      d.resized();
      scrollable = a.measure();
    };
    // Bereich und Diagramm beobachten: Verschiebbar wird es, wenn der Bereich schmaler oder das
    // Diagramm breiter wird.
    const observer = new ResizeObserver(check);
    observer.observe(el);
    const svg = el.querySelector('svg');
    if (svg) observer.observe(svg);
    const scrolled = () => d.scroll();
    const wheel = () => d.wheel();
    const key = (e: KeyboardEvent) => d.key(e.key);
    const down = () => d.pointer(true);
    const up = () => d.pointer(false);
    const touchStart = () => d.touch(true);
    const touchEnd = () => d.touch(false);
    el.addEventListener('scroll', scrolled, { passive: true });
    el.addEventListener('wheel', wheel, { passive: true });
    el.addEventListener('keydown', key);
    el.addEventListener('pointerdown', down);
    el.addEventListener('touchstart', touchStart, { passive: true });
    // Losgelassen wird oft außerhalb des Bereichs (Ziehen an der Leiste). Beim Wischen meldet
    // Chromium pointercancel schon zu Beginn; bis touchend gilt die Berührung als Eingabe.
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', up);
    window.addEventListener('touchend', touchEnd);
    window.addEventListener('touchcancel', touchEnd);
    alignment = a;
    return () => {
      observer.disconnect();
      el.removeEventListener('scroll', scrolled);
      el.removeEventListener('wheel', wheel);
      el.removeEventListener('keydown', key);
      el.removeEventListener('pointerdown', down);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', up);
      el.removeEventListener('touchstart', touchStart);
      window.removeEventListener('touchend', touchEnd);
      window.removeEventListener('touchcancel', touchEnd);
      alignment = null;
    };
  });
  // Neue Karte: neu messen (Hinweis „verschiebbar“), den Ausschnitt nur setzen, wenn noch nie geschehen.
  $effect(() => {
    void layout;
    const a = alignment;
    if (a) scrollable = a.measure();
  });

  const nodeR = nodeRadius;
  const obstacles = $derived(layout ? labelObstacles(layout.nodes) : []);
  const control = (l: ZigbeeLink) => {
    const a = placed.get(l.source)!;
    const b = placed.get(l.target)!;
    return layout?.routes[linkKey(l)] ?? { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
  };
  const pathOf = (l: ZigbeeLink) => {
    const a = placed.get(l.source)!;
    const b = placed.get(l.target)!;
    const c = control(l);
    return `M ${a.x} ${a.y} Q ${c.x} ${c.y} ${b.x} ${b.y}`;
  };
  const mid = (l: ZigbeeLink) => lqiLabelAt(placed.get(l.source)!, placed.get(l.target)!, obstacles, control(l));
  const touches = (l: ZigbeeLink, id: string) => l.source === id || l.target === id;
  const showLabel = (l: ZigbeeLink) =>
    hoverLink === linkKey(l) ||
    (selected?.kind === 'link' && selected.key === linkKey(l)) ||
    (selected?.kind === 'node' && touches(l, selected.id));
  const dimmed = (l: ZigbeeLink) =>
    selected?.kind === 'node' ? !touches(l, selected.id) : selected?.kind === 'link' ? selected.key !== linkKey(l) : false;
  const name = (id: string) => byId.get(id)?.name ?? id;

  const toggleNode = (id: string) => (selected = selected?.kind === 'node' && selected.id === id ? null : { kind: 'node', id });
  const toggleLink = (l: ZigbeeLink) => {
    const key = linkKey(l);
    selected = selected?.kind === 'link' && selected.key === key ? null : { kind: 'link', key };
  };

  const diagramText = $derived(map ? diagramLabel(map.summary) : '');

  const detail = $derived.by(() => {
    if (!map || !selected) return null;
    if (selected.kind === 'node') {
      const n = byId.get(selected.id);
      if (!n) return null;
      const mine = map.links.filter((l) => touches(l, n.id));
      return { title: n.name, node: n, lines: mine.map((l) => ({ other: name(l.source === n.id ? l.target : l.source), link: l })) };
    }
    const l = map.links.find((x) => linkKey(x) === (selected as { key: string }).key);
    return l ? { title: `${name(l.source)} – ${name(l.target)}`, node: null, lines: [{ other: '', link: l }] } : null;
  });

  const lqiText = (v: number | null) => (v === null ? 'nicht gemeldet' : String(v));
</script>

<header class="mb-6">
  <h1>Zigbee-Netz</h1>
  <p class="text-muted-foreground">
    Wie gut die Zigbee-Geräte miteinander verbunden sind, aus der Netzkarte von Zigbee2MQTT. Schwache Stellen sind markiert.
  </p>
</header>

{#if loadError && !map}
  <ErrorState message={loadError} onretry={() => { loadError = null; void load(); }} />
{:else if !map}
  <p class="text-muted-foreground" role="status" data-loading>Wird geladen …</p>
{:else}
  <!-- Zwei Spalten ab sm: links Zustand, Quelle und Stand (umbrechen in ihrer Spalte), rechts oben
       „Karte neu abrufen“. So steht der Knopf in jedem Zustand an derselben Stelle, auch wenn der
       Stand mit Datum lang ist (Abnahme Runde 6). -->
  <div class="mb-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-start" data-testid="zg-head">
    <div class="flex flex-wrap items-center gap-x-4 gap-y-3">
      <span
        class="inline-flex min-h-9 items-center rounded-full border px-3 text-sm font-medium {badge?.tone === 'error'
          ? 'border-destructive text-destructive'
          : ''}"
        data-testid="zg-state"
        data-state={map.state}>{badge?.text}</span>
      <p class="m-0 text-sm" data-testid="zg-source">{sourceText(map.source)}</p>
      <p class="m-0 text-sm" data-testid="zg-stand">
        {#if map.taken_at}
          Stand: {stand} <span class="text-muted-foreground">(<time datetime={map.taken_at}>{absoluteTime(map.taken_at)}</time>)</span>
        {:else}
          Stand: noch keine Karte
        {/if}
      </p>
    </div>
    <div class="flex flex-wrap items-center gap-3 sm:justify-end">
      {#if waitShown}
        <span class="text-sm text-muted-foreground" id="zg-wait" data-testid="zg-wait">Erneut abrufbar in {formatRemaining(remaining)}</span>
      {/if}
      <Button disabled={!refreshable} onclick={refresh} aria-describedby={waitShown ? 'zg-wait' : undefined} data-testid="zg-refresh">
        <RefreshCw size={16} aria-hidden="true" class={busy || running ? 'animate-spin' : ''} />
        Karte neu abrufen
      </Button>
    </div>
  </div>

  <div class="mb-4 grid gap-2" data-testid="zg-notices">
    {#if info}
      <!-- Absatz, damit der Link Fließtext bleibt (touch.css nimmt `p a` von der 44-px-Mindesthöhe aus). -->
      <Notice tone={info.tone}>
        <p class="m-0">{info.text}{#if info.link}<a class="underline" href={appHref(prefix, info.link.to)}>{info.link.label}</a>{info.link.after}{/if}</p>
        {#if info.detail}<p class="mt-1 mb-0 text-xs" data-testid="zg-notice-detail">{info.detail}</p>{/if}
      </Notice>
    {/if}
    {#if notice}<Notice tone={notice.tone}>{notice.text}</Notice>{/if}
    {#if loadError}<Notice tone="error">{loadError}</Notice>{/if}
  </div>

  {#if map.nodes.length && layout}
    <dl class="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5" data-testid="zg-summary">
      {#each [
        { label: 'Geräte', value: map.summary.nodes, warn: false },
        { label: 'Router', value: map.summary.routers, warn: false },
        { label: 'Endgeräte', value: map.summary.end_devices, warn: false },
        { label: 'Schwache Verbindungen', value: map.summary.weak_links, warn: true },
        { label: 'Schwache Geräte', value: map.summary.weak_nodes, warn: true },
      ] as s (s.label)}
        <div class="rounded-xl border bg-card p-3 {s.warn && s.value > 0 ? 'border-[var(--zg-weak)]' : ''}">
          <dt class="text-sm text-muted-foreground">{s.label}</dt>
          <dd class="m-0 flex items-center gap-2 text-2xl font-semibold">
            {#if s.warn && s.value > 0}<TriangleAlert size={20} aria-hidden="true" style="color: var(--zg-weak)" />{/if}
            {s.value}
          </dd>
        </div>
      {/each}
    </dl>

    <section class="mb-6 rounded-xl border bg-card p-3 sm:p-4" aria-labelledby="zg-diagram-title">
      <h2 id="zg-diagram-title" class="mb-2 text-lg">Netzdiagramm</h2>
      <p class="mb-3 text-sm text-muted-foreground">LQI misst die Empfangsstärke einer Verbindung auf einer Skala von 0 bis 255. Höher ist besser.</p>
      <ul class="mb-3 flex flex-wrap gap-x-5 gap-y-1 text-sm" aria-label="Legende" data-testid="zg-legend">
        {#each ['good', 'fair', 'weak'] as const as q (q)}
          {@const s = linkStroke(q)}
          <li class="flex items-center gap-2">
            <svg width="40" height="12" aria-hidden="true">
              <line x1="2" y1="6" x2="38" y2="6" stroke="var({s.cssVar})" stroke-width={s.width} stroke-dasharray={s.dash || undefined} stroke-linecap="round" />
            </svg>
            {qualityLabel(q)} ({q === 'good' ? 'ab 130' : q === 'fair' ? '60–129' : 'unter 60'})
          </li>
        {/each}
        <li class="flex items-center gap-2">
          <svg width="16" height="16" viewBox="-10 -10 20 20" aria-hidden="true"><rect x="-7" y="-7" width="14" height="14" transform="rotate(45)" class="fill-foreground" /></svg>
          Koordinator (Zentrale)
        </li>
        <li class="flex items-center gap-2">
          <svg width="16" height="16" viewBox="-10 -10 20 20" aria-hidden="true"><rect x="-8" y="-8" width="16" height="16" rx="4" class="fill-background stroke-foreground" stroke-width="2" /></svg>
          Router (leitet Funk weiter)
        </li>
        <li class="flex items-center gap-2">
          <svg width="16" height="16" viewBox="-10 -10 20 20" aria-hidden="true"><circle r="6" class="fill-background stroke-foreground" stroke-width="2" /></svg>
          Endgerät
        </li>
        <li class="flex items-center gap-2">
          <svg width="16" height="16" viewBox="-10 -10 20 20" aria-hidden="true"><polygon points="0,-9 9,7 -9,7" style="fill: var(--zg-weak)" /></svg>
          schwache Stelle (LQI unter 60; kein Pfad zählt als schwach)
        </li>
        <li class="flex items-center gap-2">
          <svg width="40" height="12" aria-hidden="true"><line x1="2" y1="6" x2="38" y2="6" stroke="currentColor" stroke-dasharray="3 7" /></svg>
          Ringe zeigen den Abstand zum Koordinator{map.nodes.some((n) => n.depth === null && n.kind !== 'coordinator') ? ' (außen: kein Pfad)' : ''}
        </li>
      </ul>
      {#if scrollable}
        <p class="mb-2 flex items-center gap-2 text-sm text-muted-foreground" data-testid="zg-scroll-hint">
          <MoveHorizontal size={16} aria-hidden="true" />Diagramm seitlich verschiebbar
        </p>
      {/if}
      <!-- Per Tastatur erreichbar (WCAG 2.1.1): Pfeiltasten verschieben den Ausschnitt (Browser-Standard
           für fokussierte Scrollbereiche). Nur wenn es etwas zu verschieben gibt (oder solange er den
           Fokus hat, siehe `scrollFocused`), ist der Bereich ein eigener Abschnitt mit eigenem Namen und
           ein Tab-Halt; sonst trüge er denselben Namen wie der
           umgebende Abschnitt „Netzdiagramm“ (axe „landmark-unique“). -->
      <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
      <div
        class="zg-scroll -mx-3 overflow-x-auto overscroll-x-contain rounded-lg sm:-mx-4"
        data-testid="zg-scroll"
        bind:this={scroller}
        tabindex={scrollStop ? 0 : undefined}
        role={scrollStop ? 'region' : undefined}
        aria-label={scrollStop ? 'Netzdiagramm, mit Pfeiltasten verschieben' : undefined}
        onfocus={() => (scrollFocused = true)}
        onblur={() => (scrollFocused = false)}
      >
      <!-- Das Diagramm ist ein Bild für Sehende; die Liste unten trägt dieselben Angaben und ist per Tastatur erreichbar. -->
      <!-- svelte-ignore a11y_no_noninteractive_element_to_interactive_role -->
      <svg
        viewBox="{layout.bounds.x} {layout.bounds.y} {layout.bounds.width} {layout.bounds.height}"
        class="mx-auto block h-auto w-full select-none"
        style="max-width: {layout.bounds.width}px; min-width: {Math.ceil(layout.bounds.width * DIAGRAM_MIN_SCALE)}px"
        role="img"
        aria-label={diagramText}
        data-testid="zg-diagram"
      >
        <g aria-hidden="true">
          {#each layout.rings as r (r)}
            <circle cx={layout.width / 2} cy={layout.height / 2} {r} fill="none" stroke="var(--border)" stroke-width="1.5" stroke-dasharray="3 7" />
          {/each}
          {#each drawnLinks as l (linkKey(l))}
            {@const s = linkStroke(l.quality)}
            <path
              d={pathOf(l)} fill="none"
              stroke="var({s.cssVar})" stroke-width={s.width} stroke-dasharray={s.dash || undefined} stroke-linecap="round"
              opacity={dimmed(l) ? 0.18 : l.quality === 'good' ? 0.8 : 1}
              data-link={linkKey(l)} data-quality={l.quality}
            />
          {/each}
          {#each drawnLinks as l (linkKey(l))}
            <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
            <path
              class="zg-link-hit" d={pathOf(l)}
              onclick={() => toggleLink(l)}
              onpointerenter={() => (hoverLink = linkKey(l))}
              onpointerleave={() => (hoverLink = null)}
            ><title>{name(l.source)} – {name(l.target)}: LQI {l.lqi} ({qualityLabel(l.quality)})</title></path>
          {/each}

          <!-- Fläche im Seitengrund unter jeder Beschriftung (Abnahme Runde 6): Linien, die durch die
               Beschriftung liefen (etwa der Fächer am „Flur Router“), verschwinden dort. Eigene Ebene vor
               allen Symbolen, damit keine Fläche ein fremdes Symbol verdeckt; nicht klickbar. Oben und unten
               2 Einheiten mehr als `label.box`: Die Box beginnt 13 Einheiten über der Grundlinie, der Halo
               der Großbuchstaben reicht etwas darüber. -->
          {#each layout.nodes as p (p.id)}
            {@const b = p.label.box}
            <rect class="zg-label-bg" x={p.x + b.x0} y={p.y + b.y0 - 2} width={b.x1 - b.x0} height={b.y1 - b.y0 + 4} rx="4" data-label-bg={p.id} />
          {/each}

          {#each layout.nodes as p (p.id)}
            {@const n = byId.get(p.id)!}
            {@const r = nodeR(n.kind)}
            {@const isSel = selected?.kind === 'node' && selected.id === n.id}
            {@const lb = p.label}
            <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
            <g class="zg-node" transform="translate({p.x} {p.y})" data-node={n.id} data-kind={n.kind} data-weak={n.weak} onclick={() => toggleNode(n.id)}>
              <title>{n.name} · {KIND_LABEL[n.kind]}{n.rooms.length ? ` · ${n.rooms.join(', ')}` : ''} · bester LQI {lqiText(n.best_lqi)}{n.hint ? ` · ${n.hint}` : ''}</title>
              {#if isSel}<circle r={r + 15} fill="none" class="stroke-foreground" stroke-width="2.5" />{/if}
              {#if n.weak}<circle r={r + 9} fill="none" stroke="var(--zg-weak)" stroke-width="3.5" stroke-dasharray="5 3" data-warn-ring />{/if}
              {#if n.kind === 'coordinator'}
                <rect x={-r * 0.72} y={-r * 0.72} width={r * 1.44} height={r * 1.44} transform="rotate(45)" class="fill-foreground" />
              {:else if n.kind === 'router'}
                <rect x={-r} y={-r} width={r * 2} height={r * 2} rx="6" class="fill-background stroke-foreground" stroke-width="3" />
              {:else}
                <circle {r} class="fill-background stroke-foreground" stroke-width="3" />
              {/if}
              {#if n.weak}
                <g transform="translate({r + 8} {-r - 8})">
                  <polygon points="0,-11 11,9 -11,9" style="fill: var(--zg-weak)" />
                  <text y="6" text-anchor="middle" font-size="13" font-weight="700" style="fill: var(--background)">!</text>
                </g>
              {/if}
              <!-- Ganzer Name, an Wortgrenzen umbrochen; auf der Seite des Symbols, die keine eigene Linie schneidet.
                   white-space: pre: Leerzeichenfolgen bleiben sichtbar („Router  Flur“ ist nicht „Router Flur“). -->
              <text text-anchor={lb.anchor} font-size={NAME_SIZE} font-weight={n.kind === 'end_device' ? 400 : 600} class="zg-halo fill-foreground" style="white-space: pre" data-label-side={lb.side}
                >{#each lb.lines as line, i (i)}<tspan x={lb.x} y={lb.baselines[i]}>{line}</tspan>{/each}</text
              >
              {#if lb.room}
                <text x={lb.x} y={lb.baselines[lb.lines.length]} text-anchor={lb.anchor} font-size={SMALL_SIZE} class="zg-halo fill-muted-foreground">{lb.room}</text>
              {/if}
              {#if lb.hint}
                <text x={lb.x} y={lb.baselines[lb.lines.length + (lb.room ? 1 : 0)]} text-anchor={lb.anchor} font-size={SMALL_SIZE} font-weight="700" class="zg-halo" style="fill: var(--zg-weak)">{lb.hint}</text>
              {/if}
            </g>
          {/each}

          {#each drawnLinks.filter(showLabel) as l (linkKey(l))}
            {@const m = mid(l)}
            <g transform="translate({m.x} {m.y})" data-lqi-label={linkKey(l)} pointer-events="none">
              <rect x={-LQI_LABEL.w / 2} y={-LQI_LABEL.h / 2} width={LQI_LABEL.w} height={LQI_LABEL.h} rx="6" class="fill-background" stroke="var({linkStroke(l.quality).cssVar})" stroke-width="2" />
              <text y="5" text-anchor="middle" font-size="13" font-weight="700" class="fill-foreground">LQI {l.lqi}</text>
            </g>
          {/each}
        </g>
      </svg>
      </div>

      <div class="mt-3 rounded-lg border bg-muted/40 p-3 text-sm" aria-live="polite" data-testid="zg-detail">
        {#if detail}
          <p class="m-0 font-medium">{detail.title}</p>
          {#if detail.node}
            <p class="m-0 text-muted-foreground">
              {KIND_LABEL[detail.node.kind]}{detail.node.rooms.length ? ` · ${detail.node.rooms.join(', ')}` : ''} · bester LQI {lqiText(detail.node.best_lqi)}{detail.node.hint ? ` · ${detail.node.hint}` : ''}
            </p>
          {/if}
          <ul class="mt-1 list-none p-0">
            {#each detail.lines as line (linkKey(line.link))}
              <li>
                {#if line.other}{line.other + ': '}{/if}LQI {line.link.lqi} ({qualityLabel(line.link.quality)}), hin {lqiText(line.link.lqi_forward)}, zurück {lqiText(line.link.lqi_reverse)}
              </li>
            {/each}
            {#if !detail.lines.length}<li>Keine Verbindung gemeldet.</li>{/if}
          </ul>
        {:else}
          <p class="m-0 text-muted-foreground">Gerät oder Verbindung antippen oder in der Liste wählen, um den LQI-Wert zu sehen.</p>
        {/if}
      </div>
    </section>

    <section aria-labelledby="zg-list-title" class="mb-6">
      <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 id="zg-list-title" class="m-0 text-lg">Alle Zigbee-Geräte</h2>
        {#if rows.some((n) => n.rooms.length)}
          <Button variant="outline" onclick={() => (groupByRoom = !groupByRoom)}>
            {groupByRoom ? 'Schwächste zuerst' : 'Nach Räumen gruppieren'}
          </Button>
        {/if}
      </div>
      <p class="mb-3 text-sm text-muted-foreground">Abstand zum Koordinator in Funkstationen. „Kein Pfad“ bedeutet, dass die Karte keinen Weg zeigt; kein Pfad zählt als schwach (Kennzahl „Schwache Geräte“). Die letzte Gerätemeldung wird unabhängig davon erfasst.</p>
      <div role="table" aria-label="Geräte des Zigbee-Netzes" class="w-full text-sm" data-testid="zg-table">
        <div role="rowgroup" class="max-lg:sr-only">
          <div role="row" class="grid grid-cols-[minmax(0,1.8fr)_5.5rem_minmax(0,1.2fr)_11rem_6rem_minmax(0,1fr)_minmax(0,1.2fr)] gap-x-3 border-b px-2 py-2 text-left font-medium text-muted-foreground">
            <span role="columnheader">Name</span><span role="columnheader">Art</span><span role="columnheader">Räume</span>
            <span role="columnheader">Bester LQI</span><span role="columnheader">Abstand</span><span role="columnheader">Zuletzt gesehen</span><span role="columnheader">Hinweis</span>
          </div>
        </div>
        {#each groups as [room, devices] (room)}
        <div role="rowgroup" data-room-group={room || undefined}>
          {#if room}
            <div role="row" class="border-b bg-muted/40 px-2 py-2 font-semibold">
              <div role="cell" aria-colspan="7">{room}</div>
            </div>
          {/if}
          {#each devices as n (n.id)}
            {@const q = qualityOfLqi(n.best_lqi)}
            <div
              role="row"
              data-row={n.id}
              data-weak={n.weak}
              class="zg-device-row grid grid-cols-[minmax(0,1.8fr)_5.5rem_minmax(0,1.2fr)_11rem_6rem_minmax(0,1fr)_minmax(0,1.2fr)] items-center gap-x-3 border-b px-2 py-1 max-lg:mb-2 max-lg:grid-cols-1 max-lg:gap-y-1 max-lg:rounded-lg max-lg:border max-lg:p-3 {n.weak ? 'border-l-4 border-l-[var(--zg-weak)] bg-[color-mix(in_srgb,var(--zg-weak)_8%,transparent)]' : ''} {selected?.kind === 'node' && selected.id === n.id ? 'outline-2 outline-offset-[-2px] outline-ring' : ''}"
            >
              <span role="cell" class="min-w-0">
                <button type="button" title={n.name} class="min-h-9 max-w-full truncate rounded px-1 text-left font-medium underline-offset-4 hover:underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none" aria-pressed={selected?.kind === 'node' && selected.id === n.id} onclick={() => toggleNode(n.id)}>{n.name}</button>
              </span>
              <span role="cell"><span class="lg:hidden text-muted-foreground">{'Art: '}</span>{KIND_LABEL[n.kind]}</span>
              <span role="cell" class="min-w-0 truncate"><span class="lg:hidden text-muted-foreground">{`${roomsLabel(n.rooms.length)} `}</span>{n.rooms.length ? n.rooms.join(', ') : '—'}</span>
              <span role="cell" class="flex flex-wrap items-center gap-x-2">
                <span class="lg:hidden text-muted-foreground">Bester LQI</span>
                {#if n.kind === 'coordinator'}
                  <span class="text-muted-foreground">—</span>
                {:else}
                  <span class="h-2 w-14 shrink-0 overflow-hidden rounded-full bg-muted" aria-hidden="true">
                    <span class="block h-full rounded-full" style="width: {lqiPercent(n.best_lqi)}%; background: var({linkStroke(q).cssVar})"></span>
                  </span>
                  <span class="tabular-nums">{n.best_lqi === null ? '—' : n.best_lqi}</span>
                  {#if n.best_lqi !== null}<span class="whitespace-nowrap text-muted-foreground">({qualityLabel(q)})</span>{/if}
                {/if}
              </span>
              <span role="cell" class="tabular-nums"><span class="lg:hidden text-muted-foreground">{'Abstand: '}</span>{n.depth ?? 'Kein Pfad'}</span>
              <span role="cell" class="min-w-0"><span class="lg:hidden text-muted-foreground">{'Zuletzt gesehen: '}</span>{relativeAge(n.last_seen, now) ?? '—'}</span>
              <span role="cell" class="min-w-0">
                {#if n.hint}
                  <span class="inline-flex items-center gap-1 font-semibold" style="color: var(--zg-weak)"><TriangleAlert size={16} aria-hidden="true" />{n.hint}</span>
                {:else}
                  <span class="text-muted-foreground">{n.depth === null ? 'Gerät und Stromversorgung prüfen' : '—'}</span>
                {/if}
              </span>
            </div>
          {/each}
        </div>
        {/each}
      </div>
    </section>
  {:else if map.taken_at}
    <p class="mb-6 text-muted-foreground" data-testid="zg-empty">{EMPTY_MAP_TEXT}</p>
  {/if}

  <p class="text-sm text-muted-foreground" data-testid="zg-note">{LQI_NOTE}</p>
{/if}
