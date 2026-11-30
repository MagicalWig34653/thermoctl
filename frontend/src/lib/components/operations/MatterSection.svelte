<script lang="ts">
  import { onMount } from 'svelte';
  import { Badge } from '$lib/components/ui/badge';
  import { Button } from '$lib/components/ui/button';
  import ConfirmDialog from '$lib/components/access/ConfirmDialog.svelte';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import { browserClipboardEnv, copyText } from '$lib/operations/clipboard';
  import type { OperationsClient } from '$lib/operations/client';
  import { opsFailure } from '$lib/operations/logic';
  import {
    countdownText, enableInstructions, fabricLabel, fabricTitle, formatPairingCode, matterActionError,
    matterEntities, matterEntityKind, matterStateLabel, qrModules, remainingSeconds,
  } from '$lib/operations/matter';
  import type { MatterFabric, MatterStatus } from '$lib/operations/types';

  // Matter (Apple Home) auf „Verbindungen“. Ein/Aus ist eine Startoption und wird hier nur erklärt;
  // die Seite koppelt, entkoppelt und zeigt den Code. Schreibende Aufrufe laufen genau einmal.
  let { client }: { client: OperationsClient } = $props();

  let status = $state<MatterStatus | null>(null);
  let loadError = $state<string | null>(null);
  let loading = $state(true);
  let busy = $state(false);
  let actionError = $state<string | null>(null);
  let restartHint = $state(false);

  async function load() {
    loading = true;
    try {
      status = await client.matter();
      loadError = null;
    } catch (error) {
      loadError = opsFailure(error).message;
    } finally {
      loading = false;
    }
  }
  onMount(() => void load());

  async function act(run: () => Promise<MatterStatus>) {
    busy = true;
    actionError = null;
    try {
      const next = await run();
      status = next;
      restartHint = next.restart_required === true;
    } catch (error) {
      const failure = opsFailure(error);
      actionError = matterActionError(failure);
      if (failure.code === 'unknown_fabric' || failure.code === 'bridge_unreachable') await load();
    } finally {
      busy = false;
    }
  }

  // Countdown des zusätzlichen Kopplungsfensters; nach dem Ablauf einmal neu lesen.
  let now = $state(Date.now());
  const expiresAt = $derived(status?.window?.open && status.window.kind === 'additional' ? status.window.expires_at : null);
  $effect(() => {
    if (expiresAt === null) return;
    now = Date.now();
    let reloaded = false;
    const timer = setInterval(() => {
      now = Date.now();
      if (!reloaded && remainingSeconds(expiresAt, now) === 0) {
        reloaded = true;
        void load();
      }
    }, 1000);
    return () => clearInterval(timer);
  });

  const answering = $derived(status !== null && (status.state === 'running' || status.state === 'starting'));
  const fabrics = $derived(status?.fabrics ?? []);
  const entities = $derived(status ? matterEntities(status) : []);
  const qr = $derived(status?.pairing ? qrModules(status.pairing.qr_payload) : null);
  const code = $derived(status?.pairing ? formatPairingCode(status.pairing.manual_code) : '');
  const additional = $derived(status?.window?.open === true && status.window.kind === 'additional');
  const stateLabel = $derived(status ? matterStateLabel(status.state) : null);
  const badgeClass = {
    ok: 'bg-emerald-600/15 text-emerald-800 dark:text-emerald-300',
    neutral: '',
    warn: 'bg-amber-500/15 text-amber-900 dark:text-amber-200',
    error: 'bg-destructive/15 text-destructive',
  };

  let copied = $state<{ ok: boolean; text: string } | null>(null);
  let copyTimer: ReturnType<typeof setTimeout> | undefined;
  async function copyCode() {
    copied = await copyText(code.replace(/-/g, ''), browserClipboardEnv());
    clearTimeout(copyTimer);
    copyTimer = setTimeout(() => (copied = null), 5000);
  }
  onMount(() => () => clearTimeout(copyTimer));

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
    Zeigt die Räume als Thermostate in Apple Home und anderen Matter-Systemen (Google Home, Home Assistant). Die Bridge spricht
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
        <dd class="m-0">{status.port ?? '—'}{status.port ? ' (UDP)' : ''}</dd>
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

      {#if entities.length}
        <div data-testid="matter-entities">
          <h3 class="mb-1 text-base">In Apple Home verfügbar</h3>
          <ul class="m-0 list-none space-y-1 p-0 text-sm">
            {#each entities as entity, i (`${entity.kind}-${entity.zone_id ?? 'x'}-${i}`)}
              <li class="flex flex-wrap justify-between gap-x-3">
                <span class="min-w-0 break-words font-medium">{entity.name}</span>
                <span class="text-muted-foreground">{matterEntityKind(entity.kind)}</span>
              </li>
            {/each}
          </ul>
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

      {#if status.pairing && qr}
        <div class="rounded-lg border p-4" data-testid="matter-pairing">
          <h3 class="mb-1 text-base">{additional ? 'Weiteres System koppeln' : 'Koppeln'}</h3>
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
                  Fenster offen, {countdownText(expiresAt, now) ?? 'ohne Ablauf'}
                </p>
                <Button variant="outline" class="min-h-10" disabled={busy} data-testid="matter-close-window" onclick={() => act(() => client.matterWindow(false))}>
                  Fenster schließen
                </Button>
              {/if}
            </div>
          </div>
        </div>
      {:else if answering && fabrics.length}
        <div>
          <Button class="min-h-10" disabled={busy} data-testid="matter-open-window" onclick={() => act(() => client.matterWindow(true))}>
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
          </div>
          <div>
            <h4 class="mb-1 text-sm font-semibold">Gut zu wissen</h4>
            <ul class="m-0 list-disc space-y-1 pl-5">
              <li>Nach dem Anlegen, Umbenennen oder Löschen von Räumen {status.addon ? 'das Add-on' : 'den Container'} neu starten, damit die Bridge die Räume übernimmt.</li>
              <li>Der Container braucht das Host-Netz (mDNS und IPv6 für die Erkennung im Heimnetz).</li>
              <li>Ports: 8000 (TCP, Weboberfläche) und {status.port ?? 5540} (UDP, Matter).</li>
              <li>„Kopplung zurücksetzen“ entfernt alle Systeme; danach gilt wieder der Code der Erstkopplung.</li>
            </ul>
          </div>
        </div>
      </details>
    </div>
  {/if}
</section>

<ConfirmDialog
  bind:open={removeOpen}
  title={`Kopplung mit „${removeTarget ? fabricTitle(removeTarget) : ''}“ entfernen?`}
  description="Dieses System verliert sofort alle Thermostate von thermoctl. Andere gekoppelte Systeme bleiben. Um es wieder zu verbinden, muss es neu gekoppelt werden."
  confirmLabel="Entfernen"
  {busy}
  onconfirm={() => {
    const target = removeTarget;
    if (target) return act(() => client.removeMatterFabric(target.index));
  }}
/>

<ConfirmDialog
  bind:open={resetOpen}
  title="Alle Matter-Kopplungen zurücksetzen?"
  description="Alle Systeme (Apple Home, Google Home, Home Assistant …) verlieren sofort die Thermostate von thermoctl, samt Raumzuordnung und Automationen dort. Danach ist die Bridge ungekoppelt und muss mit dem angezeigten Code neu gekoppelt werden."
  confirmLabel="Alle Kopplungen entfernen"
  {busy}
  onconfirm={() => act(() => client.resetMatterPairing())}
/>
