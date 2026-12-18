<script lang="ts">
  import { LOADING_TEXT } from '../states';
  import { onMount, tick } from 'svelte';
  import SlidersHorizontalIcon from '@lucide/svelte/icons/sliders-horizontal';
  import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
  import LockIcon from '@lucide/svelte/icons/lock';
  import { runtimePrefix } from '$lib/api';
  import { createAppearance, type Theme } from '$lib/appearance.svelte';
  import { formatTemperature, hasTemperature } from '$lib/rooms/decimal';
  import { formatInstant } from '$lib/rooms/logic';
  import SourceLink from '$lib/components/shell/SourceLink.svelte';
  import { OFFLINE_HINT, bannerTextSince } from '$lib/connection';
  import { createKioskClient } from './client';
  import { createKiosk } from './controller.svelte';
  import { ageText, clockText, INVALID_TEXT, kioskActualTemperature, NO_VALUE_TEXT, kioskStatus, tileDot, frostLine, tileLabel, overrideText, lockView } from './logic';
  import { windowWord } from '../status-words';
  import type { KioskRoom, KioskState } from './types';
  import {
    initialView,
    KIOSK_VIEWS,
    normalizeView,
    PANEL_MAX_WIDTH,
    resolveView,
    RETURN_MS,
    VIEW_STORAGE_KEY,
    type KioskView,
  } from './view';

  // Eigenständig: keine App-Hülle, kein Bootstrap der Hauptanwendung, keine Anmeldung.
  const prefix = runtimePrefix();
  const appearance = createAppearance();
  const kiosk = createKiosk({
    client: createKioskClient({ fetch: window.fetch.bind(window), prefix, cookies: () => document.cookie }),
    isHidden: () => document.hidden,
  });

  // Geräteuhr für „seit wann“: ein stehender Streifen muss nach Mitternacht den Tag nennen.
  let nowMs = $state(Date.now());
  onMount(() => {
    document.title = 'Kiosk – thermoctl';
    kiosk.start();
    const tickTimer = setInterval(() => (nowMs = Date.now()), 30_000);
    return () => {
      clearInterval(tickTimer);
      kiosk.stop();
    };
  });

  const THEMES: { id: Theme; label: string }[] = [
    { id: 'system', label: 'System' },
    { id: 'light', label: 'Hell' },
    { id: 'dark', label: 'Dunkel' },
  ];
  const nextTheme = () => {
    const i = THEMES.findIndex((t) => t.id === appearance.theme);
    appearance.setTheme(THEMES[(i + 1) % THEMES.length].id);
  };
  const themeLabel = $derived(THEMES.find((t) => t.id === appearance.theme)?.label ?? 'System');

  const data = $derived(kiosk.data);

  // -- Ansicht: auto / panel / tafel (wie am Alt-Kiosk) ----------------------------------------
  function readStored(): string | null {
    try {
      return window.localStorage.getItem(VIEW_STORAGE_KEY);
    } catch {
      return null;
    }
  }
  function remember(value: KioskView) {
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, value);
    } catch {
      // Ohne Speicher gilt die Wahl nur bis zum Neuladen.
    }
  }
  const start = initialView(window.location.search, readStored());
  let view = $state<KioskView>(start.view);
  if (start.remember) remember(start.view);
  let width = $state(window.innerWidth);
  const resolved = $derived(resolveView(view, width));
  // Am Panel und auf schmalen Geräten sind Ansicht und Darstellung eingeklappt: ausgeklappt
  // belegten Titel und vier Umschalter rund 160 von 480 px (Karte A9957BC1).
  const compact = $derived(resolved === 'panel' || width <= PANEL_MAX_WIDTH);
  let optionsOpen = $state(false);
  let optionsButton = $state<HTMLButtonElement | null>(null);
  // Beim Einklappen verschwindet der fokussierte Umschalter; der Fokus geht zurück auf „Anzeige“.
  function closeOptions() {
    if (!optionsOpen) return;
    optionsOpen = false;
    void tick().then(() => optionsButton?.focus());
  }
  function chooseView(next: KioskView) {
    view = normalizeView(next);
    remember(view);
    closeOptions();
    closeRoom();
  }

  // Panel: ein Raum ist flächendeckend offen; ohne Bedienung springt die Ansicht zurück.
  let openId = $state<number | null>(null);
  let backButton = $state<HTMLButtonElement | null>(null);
  let opener: HTMLElement | null = null;
  let idleTimer: ReturnType<typeof setTimeout> | null = null;
  const openRoomData = $derived(openId === null ? null : (data?.rooms.find((r) => r.id === openId) ?? null));

  function clearIdle() {
    if (idleTimer !== null) clearTimeout(idleTimer);
    idleTimer = null;
  }
  function touchIdle() {
    clearIdle();
    idleTimer = setTimeout(closeRoom, RETURN_MS);
  }
  function openRoom(id: number, from: HTMLElement) {
    opener = from;
    openId = id;
    touchIdle();
    void tick().then(() => backButton?.focus());
  }
  function closeRoom() {
    clearIdle();
    const wasOpen = openId !== null;
    openId = null;
    if (wasOpen) void tick().then(() => opener?.focus());
  }
  function onDetailKey(event: KeyboardEvent) {
    touchIdle();
    if (event.key === 'Escape') closeRoom();
  }
  // Wird der geöffnete Raum nicht mehr geliefert (Zugang geändert), wird zur Übersicht zurückgekehrt.
  $effect(() => {
    if (openId !== null && data && !openRoomData) closeRoom();
  });
  // Wechsel in die Tafel schließt das Detail.
  $effect(() => {
    if (resolved === 'tafel' && openId !== null) closeRoom();
  });
  onMount(() => () => clearIdle());
</script>

<svelte:document onvisibilitychange={() => kiosk.visibilityChanged()} />
<svelte:window
  bind:innerWidth={width}
  onkeydown={(e) => {
    if (e.key === 'Escape' && compact) closeOptions();
  }}
/>

{#snippet lockText(lock: NonNullable<ReturnType<typeof lockView>>)}
  <p>
    <span class="font-semibold">{lock.title}</span> {lock.text}
    {#if lock.override}{lock.override}{/if}
    {lock.where}
  </p>
{/snippet}

{#snippet offlineStrip(spacing: string)}
  <!-- Seit wann: heute nur die Uhrzeit, sonst mit Tag; Vergleich in der Zeitzone der Anlage. -->
  <p class="kiosk-offline max-w-[110rem] rounded-xl px-5 py-4 text-xl font-semibold {spacing}" data-testid="kiosk-offline">
    {bannerTextSince(formatInstant(kiosk.lastOk ?? data?.now ?? null, data?.timezone ?? '', new Date(nowMs)))}.
    <span class="block text-base font-normal">{OFFLINE_HINT}: Bedienen ist gesperrt, bis die Verbindung wieder steht.</span>
  </p>
{/snippet}

{#snippet roomCard(room: KioskRoom, snapshot: KioskState)}
  {@const busy = kiosk.pendingFor(room.id) !== undefined}
  {@const error = kiosk.errorFor(room.id)}
  {@const ov = overrideText(room.override, snapshot.timezone, kiosk.offline ? null : snapshot.now)}
  {@const status = kioskStatus(room)}
  {@const lock = lockView(room)}
  <!-- Betriebsart Aus: die Regelung nimmt immer den Frostschutz; Sollwert, Vorziehen und
       Übersteuerung wirken dann nicht (`domain/schedule.py`). -->
  {@const off = room.mode_code === 'off'}
  {@const actual = kioskActualTemperature(room)}
  {@const sensorChip = room.sensor !== null && status.kind !== 'sensor'}
  {@const windowChip = (room.window_open || room.window_open_by_temperature || room.window_alarm) && status.kind !== 'window'}
    <section
      class="kiosk-card flex h-full flex-col gap-4 rounded-2xl border border-border bg-card p-5"
      aria-labelledby={`kiosk-room-${room.id}`}
      aria-busy={busy}
    >
      <div class="flex flex-col items-start gap-2">
        <h2 id={`kiosk-room-${room.id}`} class="text-xl font-semibold leading-tight">{room.name}</h2>
        <span
          class="kiosk-chip"
          data-testid="kiosk-status"
          data-heat={status.attention ? 'warn' : status.kind === 'heating' ? 'on' : 'off'}
        >
          {#if status.attention}<TriangleAlertIcon class="size-3.5 shrink-0" aria-hidden="true" />{/if}
          {status.label}
        </span>
      </div>

      <div>
        <p class="kiosk-temp tabular-nums" aria-label={hasTemperature(actual) ? `Ist-Temperatur ${formatTemperature(actual)} Grad` : 'Ist-Temperatur: kein aktueller Wert'}>
          {formatTemperature(actual)}{#if hasTemperature(actual)}<span class="kiosk-unit"> °C</span>{/if}
        </p>
        <!-- Without a value, its age does not belong here either. -->
        <p class="text-sm text-muted-foreground">{actual === null ? NO_VALUE_TEXT : ageText(room.measured_at, snapshot.now)}</p>
      </div>

      {#if sensorChip || windowChip || room.sensor_stuck || room.emergency}
        <div class="flex flex-col gap-2">
          {#if sensorChip}<span class="kiosk-chip" data-heat="warn">Fühler: {room.sensor?.label}</span>{/if}
          {#if windowChip}<span class="kiosk-chip" data-heat="warn">{windowWord({ windowOpen: room.window_open, windowByTemperature: room.window_open_by_temperature, windowAlarm: room.window_alarm })}</span>{/if}
          {#if room.sensor_stuck}
            <span class="kiosk-chip" data-heat="unknown">Messwert unverändert</span>
          {/if}
          {#if room.emergency}
            <div class="rounded-xl border border-border bg-muted p-3 text-sm">
              <p class="font-semibold">{room.emergency.headline}</p>
              <p class="text-muted-foreground">{room.emergency.detail}</p>
              {#if lock?.merged}
                <div class="mt-2 flex items-start gap-2 border-t border-border pt-2" data-testid="kiosk-lock" data-lock={room.lock?.code}>
                  <LockIcon class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
                  {@render lockText(lock)}
                </div>
              {/if}
            </div>
          {/if}
        </div>
      {/if}

      <div class="flex items-center justify-between gap-3">
        {#if room.actions.setpoint && !off}
          <button
            type="button"
            class="kiosk-step kiosk-btn"
            disabled={busy || kiosk.offline}
            onclick={() => kiosk.step(room, 'down')}
            aria-label={`Sollwert ${room.name} um 0,5 Grad senken`}>−</button
          >
        {/if}
        <div class="min-w-0 flex-1 text-center">
          <p class="text-xs uppercase tracking-wide text-muted-foreground">{off ? 'Frostschutz' : 'Soll'}</p>
          <p class="kiosk-setpoint tabular-nums">{formatTemperature(room.setpoint.temperature)} °C</p>
        </div>
        {#if room.actions.setpoint && !off}
          <button
            type="button"
            class="kiosk-step kiosk-btn"
            disabled={busy || kiosk.offline}
            onclick={() => kiosk.step(room, 'up')}
            aria-label={`Sollwert ${room.name} um 0,5 Grad anheben`}>+</button
          >
        {/if}
      </div>
      <!-- „Betriebsart Aus“ nur einmal (Kennzeichen); hier steht, was stattdessen gilt. -->
      <p class="-mt-2 text-center text-sm text-muted-foreground">
        {#if off}
          {frostLine(room)}
        {:else}
          {room.setpoint.reason} · {room.mode_label}
        {/if}
      </p>

      {#if lock && !lock.merged}
        <div
          class="flex items-start gap-2 rounded-xl border border-border bg-muted px-3 py-2 text-sm"
          data-testid="kiosk-lock"
          data-lock={room.lock?.code}
        >
          <LockIcon class="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          {@render lockText(lock)}
        </div>
      {/if}

      {#if ov && !off}<p class="rounded-xl bg-muted px-3 py-2 text-center text-sm font-medium">{ov}</p>{/if}

      {#if !off && (room.actions.boost || room.actions.cancel_override)}
        <div class="mt-auto flex flex-col gap-2">
          {#if room.actions.boost}
            <button type="button" class="kiosk-touch kiosk-btn px-4" disabled={busy || kiosk.offline} onclick={() => kiosk.boost(room)}>
              Nächste Schaltung vorziehen
            </button>
          {/if}
          {#if room.actions.cancel_override}
            <button
              type="button"
              class="kiosk-touch kiosk-btn px-4"
              disabled={busy || kiosk.offline}
              onclick={() => kiosk.cancelOverride(room)}
            >
              Übersteuerung aufheben
            </button>
          {/if}
        </div>
      {/if}

      {#if error}
        <p class="kiosk-error flex items-start justify-between gap-3 rounded-xl p-3 text-sm" role="alert">
          <span>{error}</span>
          <button
            type="button"
            class="kiosk-touch shrink-0 rounded-lg px-3 font-medium underline"
            onclick={() => kiosk.dismissError(room.id)}>Schließen</button
          >
        </p>
      {/if}
    </section>
{/snippet}

<main class="kiosk min-h-dvh bg-background text-foreground">
  <header
    class="mx-auto flex max-w-[110rem] flex-wrap items-center justify-between gap-x-3 gap-y-2 px-4 sm:px-6 {compact
      ? 'py-2'
      : 'py-4'}"
  >
    <div class="min-w-0">
      <h1 class="font-semibold tracking-tight {compact ? 'text-xl' : 'text-2xl sm:text-3xl'}">Zuhause</h1>
      {#if data}
        <p class="text-sm text-muted-foreground">
          {clockText(data.now, data.timezone)} Uhr
          {#if kiosk.offline}· Stand der letzten Verbindung{/if}
          <!-- AGPL §13: erreichbar, aber klein und ohne Tippfläche des Bedienbereichs. -->
          · <SourceLink class="kiosk-source text-xs" />
        </p>
      {/if}
    </div>
    {#if compact}
      <button
        type="button"
        class="kiosk-touch inline-flex items-center gap-2 rounded-xl border border-border bg-background px-3 text-sm font-medium"
        aria-expanded={optionsOpen}
        aria-controls="kiosk-options"
        bind:this={optionsButton}
        onclick={() => (optionsOpen = !optionsOpen)}
      >
        <SlidersHorizontalIcon class="size-4" aria-hidden="true" />
        Anzeige
      </button>
    {/if}
    <div
      id="kiosk-options"
      class="flex flex-wrap items-center gap-2"
      class:w-full={compact}
      hidden={compact && !optionsOpen}
    >
    <div class="flex gap-1" role="group" aria-label="Ansicht">
      {#each KIOSK_VIEWS as v (v.id)}
        <button
          type="button"
          class="kiosk-touch rounded-xl border border-border px-3 text-sm font-medium {view === v.id ? 'bg-secondary text-secondary-foreground' : 'bg-background'}"
          aria-pressed={view === v.id}
          title={v.hint}
          onclick={() => chooseView(v.id)}>{v.label}</button
        >
      {/each}
    </div>
    <button
      type="button"
      class="kiosk-touch rounded-xl border border-border bg-background px-4 text-sm font-medium"
      onclick={nextTheme}
      aria-label={`Darstellung: ${themeLabel}. Zum Wechseln tippen.`}
    >
      {themeLabel}
    </button>
    </div>
  </header>

  <div class="sr-only" role="status" aria-live="polite">{kiosk.announcement}</div>
  <div class="sr-only" role="status" aria-live="polite">{kiosk.offline ? OFFLINE_HINT : ''}</div>

  {#if kiosk.status === 'loading'}
    <p class="mx-auto max-w-[110rem] px-4 py-10 text-lg text-muted-foreground sm:px-6" role="status">{LOADING_TEXT}</p>
  {:else if kiosk.status === 'invalid'}
    <section class="mx-auto max-w-xl px-4 py-10 sm:px-6" aria-labelledby="kiosk-invalid">
      <h2 id="kiosk-invalid" class="mb-3 text-2xl font-semibold">Kiosk-Zugang nicht verfügbar</h2>
      <p class="text-lg" role="alert">{kiosk.notice ?? INVALID_TEXT}</p>
      <p class="mt-4 text-muted-foreground">
        Die Steuerung ist gesperrt. Anmelden kann man hier nicht; ein neuer Zugang kommt aus der Verwaltung.
      </p>
      <button type="button" class="kiosk-touch kiosk-btn mt-6 px-6" onclick={() => kiosk.reload()}>
        Erneut prüfen
      </button>
    </section>
  {:else if kiosk.status === 'unavailable'}
    <section class="mx-auto max-w-xl px-4 py-10 sm:px-6">
      <h2 class="mb-3 text-2xl font-semibold">Keine Daten</h2>
      <p class="text-lg" role="alert">{kiosk.notice}</p>
      <button type="button" class="kiosk-touch kiosk-btn mt-6 px-6" onclick={() => kiosk.reload()}>
        Erneut versuchen
      </button>
    </section>
  {:else if data}
    <!-- Der Raumdialog deckt den Streifen zu und zeigt ihn selbst: immer nur einer im Dokument. -->
    {#if kiosk.offline && !openRoomData}
      {@render offlineStrip('mx-4 mb-4 sm:mx-6')}
    {/if}
    {#if data.rooms.length === 0}
      <p class="mx-auto max-w-[110rem] px-4 py-6 text-lg text-muted-foreground sm:px-6">
        Diesem Zugang ist kein Raum zugewiesen.
      </p>
    {:else}
      {#if resolved === 'tafel'}
        <ul class="kiosk-grid mx-auto grid max-w-[110rem] gap-4 px-4 pb-10 sm:px-6">
          {#each data.rooms as room (room.id)}
            <li>{@render roomCard(room, data)}</li>
          {/each}
        </ul>
      {:else}
        <!-- Legende: Punkt und Warnsymbol sind sonst nirgends erklärt (Karte A9957BC1). Sie benutzt
             dieselben Wörter wie der Status der Kachel (ein Ding, ein Wort). -->
        <p
          class="mx-auto mb-2 flex max-w-[110rem] flex-wrap gap-x-4 gap-y-1 px-4 text-xs text-muted-foreground sm:px-6"
          data-testid="kiosk-legend"
        >
          <span class="inline-flex items-center gap-1.5"><span class="kiosk-dot" data-heat="on" aria-hidden="true"></span>Heizanforderung</span>
          <span class="inline-flex items-center gap-1.5"><span class="kiosk-dot" data-heat="off" aria-hidden="true"></span>Im Ziel / Keine Heizanforderung</span>
          <span class="inline-flex items-center gap-1.5"><span class="kiosk-dot" data-heat="unknown" aria-hidden="true"></span>Noch nicht entschieden</span>
          <span class="inline-flex items-center gap-1.5"
            ><TriangleAlertIcon class="kiosk-warn size-3.5" aria-hidden="true" />Hinweis: Raum antippen</span
          >
        </p>
        <ul class="kiosk-grid kiosk-tiles mx-auto grid max-w-[110rem] gap-3 px-4 pb-10 sm:px-6" aria-label="Räume" data-testid="kiosk-tiles">
          {#each data.rooms as room (room.id)}
            {@const status = kioskStatus(room)}
            {@const heat = tileDot(room)}
            {@const actual = kioskActualTemperature(room)}
            <li>
              <button
                type="button"
                class="kiosk-tile kiosk-btn flex h-full w-full flex-col items-stretch gap-1.5 p-4 text-left"
                data-heat={heat ?? 'off'}
                data-attention={status.attention}
                aria-label={tileLabel(room)}
                onclick={(e) => openRoom(room.id, e.currentTarget)}
              >
                <span class="flex items-start justify-between gap-2">
                  <span class="min-w-0 text-lg leading-tight font-semibold break-words">{room.name}</span>
                  {#if heat}<span class="kiosk-dot" data-heat={heat} aria-hidden="true"></span>{/if}
                </span>
                <span class="kiosk-tile-temp tabular-nums">{formatTemperature(actual)}{#if hasTemperature(actual)}<span class="kiosk-unit"> °C</span>{/if}</span>
                {#if actual === null}<span class="text-sm font-medium">{NO_VALUE_TEXT}</span>{/if}
                <!-- Auf der Kachelfläche (--secondary) erreicht muted-foreground hell nur 4,39:1; 70 % Vordergrund 7,4:1. -->
                <span class="text-sm text-foreground/70">{room.mode_code === 'off' ? 'Frostschutz' : 'Soll'} {formatTemperature(room.setpoint.temperature)} °C</span>
                <span class="kiosk-tile-status inline-flex items-start gap-1.5 text-sm font-medium" data-attention={status.attention}>
                  {#if status.attention}<TriangleAlertIcon class="mt-0.5 size-4 shrink-0" aria-hidden="true" />{/if}
                  {status.label}
                </span>
              </button>
            </li>
          {/each}
        </ul>
        {#if openRoomData}
          <div
            class="kiosk-detail fixed inset-0 z-50 overflow-y-auto bg-background"
            role="dialog"
            aria-modal="true"
            aria-labelledby={`kiosk-room-${openRoomData.id}`}
            tabindex="-1"
            onpointerdown={touchIdle}
            onkeydown={onDetailKey}
          >
            <div class="mx-auto flex max-w-xl flex-col gap-4 px-4 py-4">
              <div class="flex items-center justify-between gap-3">
                <button type="button" class="kiosk-touch kiosk-btn px-5" bind:this={backButton} onclick={closeRoom}>
                  Zurück zur Übersicht
                </button>
                <SourceLink class="text-xs text-muted-foreground" />
              </div>
              {#if kiosk.offline}{@render offlineStrip('')}{/if}
              {@render roomCard(openRoomData, data)}
            </div>
          </div>
        {/if}
      {/if}
    {/if}
  {/if}
</main>

<style>
  .kiosk-offline {
    background: var(--destructive);
    color: var(--background);
    border: 2px solid var(--foreground);
  }
  .kiosk-grid {
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 21rem), 1fr));
    list-style: none;
  }
  .kiosk-touch {
    min-height: 3.5rem;
  }
  .kiosk-tile {
    min-height: 8.5rem;
    border-radius: 1rem;
    background: var(--card);
  }
  .kiosk-tile[data-heat='on'] {
    border-color: var(--ui-accent, var(--primary));
  }
  .kiosk-tile[data-attention='true'] {
    border-color: var(--destructive);
  }
  /* Zwei Kacheln nebeneinander ab 2 × 13rem (480-px-Panel), eine auf dem Handy. */
  .kiosk-tiles {
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 13rem), 1fr));
  }
  .kiosk-tile-status[data-attention='true'],
  :global(.kiosk-warn) {
    color: var(--destructive-ink, var(--destructive));
  }
  .kiosk-tile-temp {
    font-size: 2.5rem;
    font-weight: 600;
    line-height: 1;
  }
  .kiosk-dot {
    flex: none;
    width: 0.9rem;
    height: 0.9rem;
    margin-top: 0.3rem;
    border-radius: 999px;
    border: 2px solid var(--muted-foreground);
  }
  .kiosk-dot[data-heat='unknown'] {
    border-style: dashed;
  }
  [data-testid='kiosk-legend'] .kiosk-dot {
    margin-top: 0;
    width: 0.75rem;
    height: 0.75rem;
  }
  .kiosk-dot[data-heat='on'] {
    background: var(--ui-accent, var(--primary));
    border-color: var(--ui-accent, var(--primary));
  }
  .kiosk-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border: 1px solid var(--border);
    border-radius: 0.9rem;
    background: var(--secondary);
    color: var(--secondary-foreground);
    font-weight: 600;
    touch-action: manipulation;
    -webkit-tap-highlight-color: transparent;
  }
  .kiosk-btn:disabled {
    opacity: 0.5;
  }
  .kiosk-btn:focus-visible,
  button:focus-visible {
    outline: 3px solid var(--ring);
    outline-offset: 2px;
  }
  .kiosk-step {
    width: 4.5rem;
    height: 4.5rem;
    flex: none;
    font-size: 2.25rem;
    line-height: 1;
  }
  .kiosk-temp {
    font-size: clamp(2.75rem, 9vw, 4.25rem);
    font-weight: 600;
    line-height: 1;
  }
  .kiosk-unit {
    font-size: 0.45em;
    font-weight: 500;
    color: var(--muted-foreground);
  }
  .kiosk-setpoint {
    font-size: 1.75rem;
    font-weight: 600;
  }
  .kiosk-chip {
    display: inline-flex;
    align-items: center;
    gap: 0.3rem;
    align-self: flex-start;
    border: 1px solid var(--border);
    border-radius: 999px;
    padding: 0.2rem 0.7rem;
    font-size: 0.8rem;
    font-weight: 600;
    white-space: nowrap;
    color: var(--muted-foreground);
  }
  .kiosk-chip[data-heat='on'] {
    background: color-mix(in oklch, var(--ui-accent, var(--primary)) 16%, transparent);
    border-color: var(--ui-accent, var(--primary));
    color: var(--foreground);
  }
  .kiosk-chip[data-heat='warn'] {
    border-color: var(--destructive);
    color: var(--destructive-ink, var(--destructive));
  }
  .kiosk-error {
    border: 1px solid var(--destructive);
    color: var(--destructive);
  }
  @media (prefers-reduced-motion: no-preference) {
    .kiosk-btn {
      transition: background-color 120ms ease-out;
    }
  }
</style>
