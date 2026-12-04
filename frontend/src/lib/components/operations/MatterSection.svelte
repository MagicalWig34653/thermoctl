<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { Badge } from '$lib/components/ui/badge';
  import { Button } from '$lib/components/ui/button';
  import ConfirmDialog from '$lib/components/access/ConfirmDialog.svelte';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import MatterFunctionsList from './MatterFunctionsList.svelte';
  import { browserClipboardEnv, copyText } from '$lib/operations/clipboard';
  import type { OperationsClient } from '$lib/operations/client';
  import { opsFailure } from '$lib/operations/logic';
  import {
    canOpenAnotherWindow, countdownText, createResponseOrder, enableInstructions, expiryReloadDue, fabricLabel,
    fabricTitle, formatPairingCode, matterActionError, matterEntityGroups, matterStateLabel, qrModules,
    windowView, type WindowView,
  } from '$lib/operations/matter';
  import type { MatterFabric, MatterStatus } from '$lib/operations/types';

  // Matter (Apple Home) auf „Verbindungen“. Ein/Aus ist eine Startoption und wird hier nur erklärt;
  // die Seite koppelt, entkoppelt und zeigt den Code. Schreibende Aufrufe laufen genau einmal.
  let { client }: { client: OperationsClient } = $props();

  let status = $state<MatterStatus | null>(null);
  let loadError = $state<string | null>(null);
  let pendingReads = $state(0);
  const loading = $derived(pendingReads > 0);
  let busy = $state(false);
  let actionError = $state<string | null>(null);
  let restartHint = $state(false);

  // Nur die jüngste Antwort gilt: eine verspätete Abfrage darf ein gerade geschlossenes Fenster
  // nicht wieder anzeigen, und eine Aktionsantwort ersetzt alle älteren.
  const order = createResponseOrder();

  async function load() {
    const ticket = order.startRead();
    pendingReads += 1;
    try {
      const next = await client.matter();
      if (order.acceptRead(ticket)) {
        status = next;
        loadError = null;
      }
    } catch (error) {
      if (order.acceptRead(ticket)) loadError = opsFailure(error).message;
    } finally {
      pendingReads -= 1;
    }
  }
  onMount(() => void load());

  async function act(run: () => Promise<MatterStatus>): Promise<boolean> {
    busy = true;
    actionError = null;
    try {
      const next = await run();
      order.acceptAction();
      status = next;
      loadError = null;
      restartHint = next.restart_required === true;
      return true;
    } catch (error) {
      const failure = opsFailure(error);
      actionError = matterActionError(failure);
      if (failure.code === 'unknown_fabric' || failure.code === 'bridge_unreachable') await load();
      return false;
    } finally {
      busy = false;
    }
  }

  // Uhr für Countdown und Ablauf. Ist das Fenster laut Ablaufzeit vorbei, verschwindet der Code
  // sofort (windowView); dann wird neu gelesen und bei Fehlschlag im Abstand erneut versucht.
  let now = $state(Date.now());
  const expiresAt = $derived(status?.window?.open ? status.window.expires_at : null);
  const view = $derived<WindowView>(status ? windowView(status, now) : { kind: 'none' });
  $effect(() => {
    if (expiresAt === null) return;
    now = Date.now();
    let lastAttempt: number | null = null;
    const timer = setInterval(() => {
      now = Date.now();
      if (pendingReads === 0 && expiryReloadDue(view, lastAttempt, now)) {
        lastAttempt = now;
        void load();
      }
    }, 1000);
    return () => clearInterval(timer);
  });

  const answering = $derived(status !== null && (status.state === 'running' || status.state === 'starting'));
  const fabrics = $derived(status?.fabrics ?? []);
  const groups = $derived(status && answering ? matterEntityGroups(status) : []);
  const qr = $derived(view.kind === 'pairing' ? qrModules(view.qrPayload) : null);
  const code = $derived(view.kind === 'pairing' ? formatPairingCode(view.manualCode) : '');
  const additional = $derived(view.kind === 'pairing' && view.additional);
  const canOpen = $derived(status !== null && canOpenAnotherWindow(status, view));

  // Nach „Weiteres System koppeln“ springt der Fokus in den Fensterbereich.
  let windowTitle = $state<HTMLElement | null>(null);
  async function openWindow() {
    if (await act(() => client.matterWindow(true))) {
      await tick();
      windowTitle?.focus();
    }
  }
  const stateLabel = $derived(status ? matterStateLabel(status.state) : null);
  const badgeClass = {
    ok: 'bg-emerald-600/15 text-emerald-800 dark:text-emerald-300',
    neutral: '',
    warn: 'bg-amber-500/15 text-amber-900 dark:text-amber-200',
    error: 'bg-destructive/15 text-destructive-ink',
  };

  let copied = $state<{ ok: boolean; text: string } | null>(null);
  let copyTimer: ReturnType<typeof setTimeout> | undefined;
  async function copyCode() {
    copied = await copyText(code.replace(/-/g, ''), browserClipboardEnv());
    clearTimeout(copyTimer);
    copyTimer = setTimeout(() => (copied = null), 5000);
  }
  onMount(() => () => clearTimeout(copyTimer));

  // Die Bridge kann die Freigabe verzögert übernehmen. Bis zu 21 Sekunden nachlesen.
  let reloadTimer: ReturnType<typeof setInterval> | undefined;
  let destroyed = false;
  function reloadSoon() {
    if (destroyed) return;
    clearInterval(reloadTimer);
    const deadline = performance.now() + 21_000;
    reloadTimer = setInterval(() => {
      if (!loading && !busy) void load();
      if (performance.now() >= deadline) clearInterval(reloadTimer);
    }, 3000);
  }
  onMount(() => () => {
    destroyed = true;
    clearInterval(reloadTimer);
  });

  let removeOpen = $state(false);
  let removeTarget = $state<MatterFabric | null>(null);
  function askRemove(fabric: MatterFabric) {
    removeTarget = fabric;
    removeOpen = true;
  }
  let resetOpen = $state(false);
</script>

<section class="max-w-[820px] rounded-xl border bg-card p-5" aria-labelledby="matter-title" data-testid="matter">
  <div class="mb-1 flex flex-wrap items-center justify-between gap-2">
    <h2 id="matter-title" class="mb-0">Matter (Apple Home)</h2>
    {#if stateLabel}
      <Badge variant="secondary" class={badgeClass[stateLabel.tone]} data-testid="matter-state">{stateLabel.text}</Badge>
    {/if}
  </div>
  <p class="mb-3 text-sm text-muted-foreground">
    Zeigt die Räume als Thermostate und die unten gewählten Funktionen in Apple Home und anderen Matter-Systemen (Google Home, Home Assistant). Die Bridge spricht
    nur über MQTT mit thermoctl; geregelt wird weiterhin hier.
  </p>

  {#if status === null}
    {#if loading}
      <p class="text-sm text-muted-foreground" role="status">Lade …</p>
    {:else}
      <div class="space-y-3">
        <Notice tone="error">{loadError ?? 'Der Matter-Status konnte nicht geladen werden.'}</Notice>
        <Button variant="outline" class="min-h-10" onclick={load}>Erneut laden</Button>
      </div>
    {/if}
  {:else}
    <div class="flex flex-col gap-4">
      {#if loadError}<Notice tone="warn">{loadError}</Notice>{/if}

      {#if status.state === 'off'}
        <div data-testid="matter-enable">
          <Notice tone="info">
            <strong>Die Matter-Bridge ist ausgeschaltet.</strong>
            {enableInstructions(status.addon)}
          </Notice>
        </div>
      {:else if status.state === 'error'}
        <Notice tone="error">
          Die Bridge ist eingeschaltet, aber beim Start gescheitert{status.error ? `: ${status.error}` : '.'} Nach dem Beheben
          {status.addon ? 'das Add-on' : 'den Container'} neu starten.
        </Notice>
      {:else if status.state === 'stopped'}
        <Notice tone="warn">
          Die Bridge ist eingeschaltet, antwortet aber nicht. Sie startet eventuell gerade; sonst steht der Grund im Log von
          {status.addon ? 'Add-on' : 'Container'}.
        </Notice>
      {/if}

      <dl class="m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm" data-testid="matter-facts">
        <dt class="text-muted-foreground">Eingeschaltet</dt>
        <dd class="m-0 min-w-0 break-words">
          {status.enabled ? 'Ja' : 'Nein'}
          <span class="block text-xs text-muted-foreground">{status.addon ? 'Add-on-Option matter_bridge' : 'THERMOCTL_MATTER_BRIDGE'}</span>
        </dd>
        <dt class="text-muted-foreground">Port</dt>
        <dd class="m-0">{status.port ?? '—'}{status.port ? ' (UDP und TCP)' : ''}</dd>
        {#if answering}
          <dt class="text-muted-foreground">MQTT</dt>
          <dd class="m-0">{status.mqtt_connected === null ? '—' : status.mqtt_connected ? 'Verbunden' : 'Nicht verbunden'}</dd>
          <dt class="text-muted-foreground">Gekoppelt</dt>
          <dd class="m-0" data-testid="matter-commissioned">
            {fabrics.length === 0 ? 'Nein' : fabrics.length === 1 ? 'Mit einem System' : `Mit ${fabrics.length} Systemen`}
          </dd>
        {/if}
      </dl>

      {#if status.zones_outdated}
        <Notice tone="warn">
          Die Räume in thermoctl haben sich geändert, die Bridge kennt noch den alten Stand. {status.addon ? 'Das Add-on' : 'Den Container'} neu
          starten, damit Apple Home die aktuellen Räume bekommt.
        </Notice>
      {/if}

      {#if groups.length || (answering && status.entities)}
        <div data-testid="matter-entities">
          <h3 class="mb-1 text-base">In Apple Home verfügbar</h3>
          {#if !groups.length}
            <p class="mb-0 text-sm text-muted-foreground">Zurzeit nichts: unten ist keine verfügbare Funktion eingeschaltet.</p>
          {/if}
          <div class="grid gap-2 sm:grid-cols-2">
            {#each groups as group (group.key)}
              <div class="min-w-0 rounded-lg border px-3 py-2" data-testid={`matter-entity-group-${group.key}`}>
                <h4 class="mb-1 text-sm font-semibold break-words">{group.title}</h4>
                <ul class="m-0 list-none space-y-1 p-0 text-sm">
                  {#each group.items as item (item.key)}
                    <li class="break-words">
                      {item.label}
                      {#if item.name}<span class="block text-xs text-muted-foreground">{item.name}</span>{/if}
                    </li>
                  {/each}
                </ul>
              </div>
            {/each}
          </div>
        </div>
      {/if}

      {#if fabrics.length}
        <div>
          <h3 class="mb-1 text-base">Gekoppelte Systeme</h3>
          <ul class="m-0 list-none space-y-2 p-0">
            {#each fabrics as fabric (fabric.index)}
              <li class="flex flex-wrap items-center justify-between gap-2 rounded-lg border px-3 py-2" data-testid={`matter-fabric-${fabric.index}`}>
                <div class="min-w-0">
                  <span class="font-medium">{fabricTitle(fabric)}</span>
                  {#if fabricLabel(fabric)}<span class="block text-xs break-words text-muted-foreground">{fabricLabel(fabric)}</span>{/if}
                </div>
                <Button variant="outline" size="sm" class="min-h-10" disabled={busy} onclick={() => askRemove(fabric)}>Entfernen</Button>
              </li>
            {/each}
          </ul>
        </div>
      {/if}

      {#if view.kind === 'pairing' && qr}
        <div class="rounded-lg border p-4" data-testid="matter-pairing">
          <h3 class="mb-1 text-base outline-none" tabindex="-1" bind:this={windowTitle} data-testid="matter-window-title">
            {additional ? 'Weiteres System koppeln' : 'Koppeln'}
          </h3>
          <p class="mb-3 text-sm text-muted-foreground">
            {additional
              ? 'Das Kopplungsfenster ist offen. Im anderen System diesen QR-Code scannen oder den Code eingeben; danach schließt sich das Fenster von selbst.'
              : 'Noch mit keinem System gekoppelt. In der Home-App den QR-Code scannen oder den Code eingeben.'}
          </p>
          <div class="flex flex-wrap items-start gap-4">
            <!-- Fest schwarz auf weiß, auch im Dunkelmodus: sonst erkennt die Kamera den Code nicht sicher.
                 Die Ruhezone ist Teil des Bildes. -->
            <svg
              data-testid="matter-qr"
              viewBox={`0 0 ${qr.size} ${qr.size}`}
              class="block size-[220px] max-w-full shrink-0 rounded-md"
              role="img"
              aria-label="QR-Code zum Koppeln mit Matter"
              shape-rendering="crispEdges"
            >
              <rect width={qr.size} height={qr.size} fill="#ffffff" />
              <path d={qr.path} fill="#000000" />
            </svg>
            <div class="flex min-w-0 flex-col items-start gap-2">
              <p class="mb-0 text-sm text-muted-foreground">Code zum Eingeben</p>
              <code class="block font-mono text-2xl font-semibold tracking-wider whitespace-nowrap" data-testid="matter-code">{code}</code>
              <div class="flex flex-wrap items-center gap-2">
                <Button variant="outline" size="sm" class="min-h-10" onclick={copyCode}>Code kopieren</Button>
                {#if copied}<span class="text-sm {copied.ok ? 'text-emerald-700 dark:text-emerald-400' : 'text-destructive'}" role="status">{copied.text}</span>{/if}
              </div>
              {#if additional}
                <p class="mb-0 text-sm font-medium" data-testid="matter-countdown" aria-live="off">
                  Fenster offen, {countdownText(view.expiresAt, now) ?? 'ohne Ablauf'}
                </p>
                <Button variant="outline" class="min-h-10" disabled={busy} data-testid="matter-close-window" onclick={() => act(() => client.matterWindow(false))}>
                  Fenster schließen
                </Button>
              {/if}
            </div>
          </div>
        </div>
      {:else if view.kind === 'foreign'}
        <div class="rounded-lg border p-4" data-testid="matter-foreign-window">
          <h3 class="mb-1 text-base outline-none" tabindex="-1" bind:this={windowTitle} data-testid="matter-window-title">Kopplungsfenster offen</h3>
          <p class="mb-2 text-sm">
            Ein Kopplungsfenster ist offen (von einem anderen System geöffnet, Code dort) – etwa über „Kopplungsmodus aktivieren“ in
            Apple Home. Den Code zeigt das System, das das Fenster geöffnet hat.
          </p>
          {#if view.expiresAt}
            <p class="mb-2 text-sm font-medium" data-testid="matter-countdown" aria-live="off">Fenster offen, {countdownText(view.expiresAt, now)}</p>
          {/if}
          <Button variant="outline" class="min-h-10" disabled={busy} data-testid="matter-close-window" onclick={() => act(() => client.matterWindow(false))}>
            Fenster schließen
          </Button>
        </div>
      {:else if view.kind === 'expired'}
        <div data-testid="matter-expired">
          <Notice tone="info">Das Kopplungsfenster ist abgelaufen, der Code gilt nicht mehr. {loading ? 'Der Status wird neu geladen …' : 'Der Status wird gleich erneut abgefragt.'}</Notice>
        </div>
      {:else if canOpen}
        <div>
          <Button class="min-h-10" disabled={busy} data-testid="matter-open-window" onclick={openWindow}>
            Weiteres System koppeln
          </Button>
          <p class="mt-1 mb-0 text-sm text-muted-foreground">Öffnet für 15 Minuten ein Kopplungsfenster mit eigenem Code, etwa für Google Home oder Home Assistant.</p>
        </div>
      {/if}

      {#if restartHint}
        <Notice tone="warn">Die Kopplungen sind entfernt. {status.addon ? 'Das Add-on' : 'Den Container'} neu starten, damit die Bridge wieder koppelbar ist.</Notice>
      {/if}
      {#if actionError}<Notice tone="error">{actionError}</Notice>{/if}

      <div class="flex flex-wrap gap-2">
        <Button variant="outline" class="min-h-10" disabled={loading} onclick={load}>Status neu laden</Button>
        {#if answering && fabrics.length}
          <Button variant="outline" class="min-h-10 text-destructive" disabled={busy} data-testid="matter-reset" onclick={() => (resetOpen = true)}>
            Kopplung zurücksetzen
          </Button>
        {/if}
      </div>

      <details class="rounded-lg border px-3 py-2" data-testid="matter-guide" open={!status.commissioned}>
        <summary class="flex min-h-10 cursor-pointer items-center font-medium">Anleitung</summary>
        <div class="space-y-3 pb-1 text-sm">
          <div>
            <h4 class="mb-1 text-sm font-semibold">Mit Apple Home koppeln</h4>
            <ol class="m-0 list-decimal space-y-1 pl-5">
              <li>Das iPhone muss im selben WLAN bzw. VLAN sein wie der Server, auf dem thermoctl läuft.</li>
              <li>Home-App öffnen → <strong>+</strong> → <strong>Gerät hinzufügen</strong>.</li>
              <li>Den QR-Code oben scannen oder den Code eingeben.</li>
              <li>Der Hinweis „nicht zertifiziertes Gerät“ ist erwartet: <strong>Trotzdem hinzufügen</strong>.</li>
              <li>
                Ist die Bridge schon mit einer anderen App gekoppelt (etwa Google Home), in der Home-App bei <strong>Gerät hinzufügen</strong>
                <strong>Weitere Optionen</strong> wählen und den Code eines hier geöffneten Kopplungsfensters eingeben.
              </li>
              <li>Jeder Raum erscheint als eigenes Thermostat und lässt sich einem Raum in Apple Home zuordnen.</li>
            </ol>
          </div>
          <div>
            <h4 class="mb-1 text-sm font-semibold">Mit weiteren Systemen koppeln</h4>
            <p class="mb-0">
              Matter erlaubt mehrere Systeme gleichzeitig (etwa Apple Home und Google Home). Entweder hier <strong>Weiteres System koppeln</strong>
              wählen und den neuen Code im anderen System eingeben, oder in Apple Home das Gerät öffnen → Einstellungen →
              <strong>Kopplungsmodus aktivieren</strong>; dann gilt der Code, den Apple Home anzeigt.
            </p>
            <p class="mt-2 mb-0">
              Google Home nimmt die Bridge nur mit einem eigenen Entwicklerprojekt in der Google Home Developer Console an, weil sie
              eine Test-Hersteller-ID trägt.
            </p>
          </div>
          <div>
            <h4 class="mb-1 text-sm font-semibold">Gut zu wissen</h4>
            <ul class="m-0 list-disc space-y-1 pl-5">
              <li>Nach dem Anlegen, Umbenennen oder Löschen von Räumen {status.addon ? 'das Add-on' : 'den Container'} neu starten, damit die Bridge die Räume übernimmt.</li>
              <li>Der Container braucht das Host-Netz (mDNS und IPv6 für die Erkennung im Heimnetz).</li>
              <li>Ports: 8000 (TCP, Weboberfläche), {status.port ?? 5540} (UDP und TCP, Matter) und 5353 (UDP, mDNS) in der Firewall freigeben.</li>
              <li>„Kopplung zurücksetzen“ entfernt alle Systeme; danach gilt wieder der Code der Erstkopplung.</li>
            </ul>
          </div>
        </div>
      </details>
    </div>
  {/if}

  <!-- Eigenständig: auch bei ausgeschalteter Bridge oder gescheitertem Status les- und änderbar. -->
  <div class="mt-4">
    <MatterFunctionsList {client} onchanged={reloadSoon} />
  </div>
</section>

<ConfirmDialog
  bind:open={removeOpen}
  title={`Kopplung mit „${removeTarget ? fabricTitle(removeTarget) : ''}“ entfernen?`}
  description="Dieses System verliert sofort alle Thermostate von thermoctl. Andere gekoppelte Systeme bleiben. Um es wieder zu verbinden, muss es neu gekoppelt werden."
  confirmLabel="Entfernen"
  {busy}
  onconfirm={async () => {
    const target = removeTarget;
    if (target) await act(() => client.removeMatterFabric(target.index));
  }}
/>

<ConfirmDialog
  bind:open={resetOpen}
  title="Alle Matter-Kopplungen zurücksetzen?"
  description="Alle Systeme (Apple Home, Google Home, Home Assistant …) verlieren sofort die Thermostate von thermoctl, samt Raumzuordnung und Automationen dort. Danach ist die Bridge ungekoppelt und muss mit dem angezeigten Code neu gekoppelt werden."
  confirmLabel="Alle Kopplungen entfernen"
  {busy}
  onconfirm={async () => {
    await act(() => client.resetMatterPairing());
  }}
/>
