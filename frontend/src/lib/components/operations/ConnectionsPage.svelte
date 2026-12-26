<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { useApp } from '$lib/context';
  import { formatInstant } from '$lib/rooms/logic';
  import { appHref } from '$lib/paths';
  import { Button } from '$lib/components/ui/button';
  import { browserClipboardEnv, copyText } from '$lib/operations/clipboard';
  import { Badge } from '$lib/components/ui/badge';
  import { placeholderHeights, rememberHeights } from '$lib/operations/card-heights';
  import { createOperationsClient } from '$lib/operations/client';
  import { displayDetailValue, opsFailure, type OpsFailure } from '$lib/operations/logic';
  import type { Interfaces } from '$lib/operations/types';
  import { CONNECTION_BADGE_CLASS, connectionState } from '$lib/status-words';
  import LoadGate from './LoadGate.svelte';
  import MerossAccountCard from './MerossAccountCard.svelte';
  import MatterSection from './MatterSection.svelte';
  import OpsPage from './OpsPage.svelte';

  // Schnittstellen und ihr Zustand. Passwörter und Token erscheinen nie im Klartext, nur als
  // „hinterlegt“; änderbar ist hier allein das Meross-Konto.
  const { api, prefix } = useApp();
  const client = createOperationsClient(api);
  let data = $state<Interfaces | null>(null);
  let failure = $state<OpsFailure | null>(null);
  let loading = $state(true);
  const placeholders = placeholderHeights(window.innerWidth, () => localStorage);
  let list = $state<HTMLUListElement>();
  let accountSection = $state<HTMLDivElement>();
  function showAccount() {
    accountSection?.focus({ preventScroll: true });
    accountSection?.scrollIntoView({ block: 'start' });
  }

  // A save starts a detached check. Refresh the finding without remounting the
  // form or letting a late response overwrite a newer save or deletion.
  let generation = 0;
  let timer: ReturnType<typeof setTimeout>;
  const meross = $derived(data?.interfaces.find((item) => item.key === 'meross'));
  async function load(attempt = 0) {
    clearTimeout(timer);
    const current = ++generation;
    if (!attempt) loading = true;
    try {
      const result = await client.interfaces();
      if (current !== generation) return;
      data = result;
      failure = null;
      if ((meross?.state === 'starting' || meross?.state === 'configured') && attempt < 30) {
        timer = setTimeout(() => void load(attempt + 1), attempt < 5 ? 1000 : 5000);
      }
      await tick();
      if (list) rememberHeights(window.innerWidth, [...list.children].map((c) => (c as HTMLElement).offsetHeight), () => localStorage);
    } catch (error) {
      if (current === generation) failure = opsFailure(error, 'read');
    } finally {
      if (current === generation) loading = false;
    }
  }
  onMount(() => {
    void load();
    return () => {
      generation++;
      clearTimeout(timer);
    };
  });

  // Rückmeldung je Raum nach „Konfiguration kopieren“; verschwindet nach fünf Sekunden.
  let copyState = $state<Record<number, { ok: boolean; text: string }>>({});
  const timers = new Map<number, ReturnType<typeof setTimeout>>();
  async function copyConfig(zoneId: number, json: string) {
    const result = await copyText(json, browserClipboardEnv());
    copyState[zoneId] = result;
    clearTimeout(timers.get(zoneId));
    timers.set(zoneId, setTimeout(() => delete copyState[zoneId], 5000));
  }
  onMount(() => () => timers.forEach((t) => clearTimeout(t)));
</script>

<OpsPage title="Verbindungen" description="Hier siehst du, welche Verbindungen funktionieren und woher die Einstellungen kommen.">
  <Button class="self-start" size="lg" variant="outline" disabled={!data} onclick={showAccount}>Zum Meross-Konto</Button>
  <LoadGate loaded={data !== null} {loading} {failure} onretry={() => load()} cards={placeholders}>
    {#if data}
      <ul class="m-0 grid list-none gap-4 p-0 lg:grid-cols-2" data-testid="interfaces" bind:this={list}>
        {#each data.interfaces as item (item.key)}
          {@const stale = item.key === 'meross' && (loading || failure)}
          {@const state = connectionState(stale ? (loading ? 'starting' : 'error') : item.state)}
          <li class="rounded-xl border bg-card p-5" data-testid={`interface-${item.key}`}>
            <div class="mb-1 flex flex-wrap items-center justify-between gap-2">
              <h2 class="mb-0">{item.name}</h2>
              <Badge variant="secondary" class={CONNECTION_BADGE_CLASS[state.tone]} data-testid="interface-state">{state.text}</Badge>
            </div>
            <p class="mb-2 text-sm text-muted-foreground">{item.purpose}</p>
            <p class="mb-3 text-sm font-medium">
              {#if stale}
                {loading ? 'Der Stand wird geladen …' : 'Der Stand konnte nicht geladen werden.'}
              {:else}
                {item.finding}
                {#if item.key === 'meross' && item.state === 'error'}
                  <span class="mt-1 block">Die Kontoangaben änderst du im Abschnitt „Meross-Konto“ unter den Verbindungen.</span>
                {/if}
                {#if item.last_attempt_at}
                  <span class="mt-1 block font-normal text-muted-foreground">Letzter Versuch: {formatInstant(item.last_attempt_at, data.timezone)}</span>
                {/if}
              {/if}
            </p>
            {#snippet technicalDetails()}
              {#if item.details.length}
                <dl class="m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
                  {#each item.details as detail (detail.name + (detail.variable ?? ''))}
                    <dt class="text-muted-foreground">{detail.name}</dt>
                    <dd class="m-0 min-w-0 break-words">
                      {displayDetailValue(detail)}
                      <span class="block text-xs text-muted-foreground">{detail.source}</span>
                    </dd>
                  {/each}
                </dl>
              {/if}
              {#if item.hint}<p class="mt-3 mb-0 text-sm text-muted-foreground">{item.hint}</p>{/if}
            {/snippet}
            {#if item.key === 'meross'}
              <details class="text-sm">
                <summary class="cursor-pointer py-2 font-medium">Technische Details</summary>
                {@render technicalDetails()}
              </details>
            {:else}
              {@render technicalDetails()}
            {/if}
            {#if item.more}<p class="mt-3 mb-0 text-sm"><a class="underline" href={appHref(prefix, item.more.path)}>{item.more.label}</a></p>{/if}
          </li>
        {/each}
      </ul>

      <div bind:this={accountSection} tabindex="-1" class="scroll-mt-20 rounded-xl">
        <MerossAccountCard {client} connection={loading ? undefined : meross} timezone={data.timezone}
          unavailable={failure !== null && !loading} onchanged={() => load()} />
      </div>

      {#if data.homebridge_zones.length}
        <section class="max-w-[820px] rounded-xl border bg-card p-5" aria-labelledby="hb-title" data-testid="homebridge">
          <details>
            <summary class="flex min-h-10 cursor-pointer items-center font-medium"><h2 id="hb-title" class="m-0 text-base">Für Homebridge (Fachleute)</h2></summary>
            <p class="mb-3 text-sm text-muted-foreground">
              Fertige Konfiguration je Raum für das Homebridge-Plugin
              <a class="underline" href="https://github.com/arachnetech/homebridge-mqttthing">mqtt-thing</a>, mit den echten Topics dieser Anlage.
            </p>
            <p class="mb-3 text-sm" data-testid="homebridge-warning">
              <Badge variant="secondary">Achtung</Badge>
              <code>username</code> und <code>password</code> in jeder Konfiguration sind Platzhalter. Homebridge braucht einen <strong>eigenen</strong> Broker-Zugang mit möglichst engen Rechten, niemals den von thermoctl.
              {#if !data.homebridge_broker_configured}
                Ohne eingetragene Broker-Adresse (<code>THERMOCTL_MQTT_HOST</code>) steht auch <code>url</code> als Platzhalter; vor dem Einsatz durch die echte Adresse ersetzen.
              {/if}
            </p>
            <div class="space-y-2">
              {#each data.homebridge_zones as zone (zone.zone_id)}
                <details class="rounded-lg border px-3 py-2">
                  <summary class="flex min-h-10 cursor-pointer items-center font-medium">{zone.zone_name}</summary>
                  <pre class="mt-2 mb-0 text-xs whitespace-pre-wrap break-all" id={`hb-config-${zone.zone_id}`}>{zone.config_json}</pre>
                  <div class="mt-2 flex flex-wrap items-center gap-2">
                    <Button variant="outline" size="sm" class="min-h-10" data-testid={`hb-copy-${zone.zone_id}`} onclick={() => copyConfig(zone.zone_id, zone.config_json)}>Konfiguration kopieren</Button>
                    {#if copyState[zone.zone_id]}
                      <span class="text-sm {copyState[zone.zone_id].ok ? 'text-emerald-700 dark:text-emerald-400' : 'text-destructive'}" role="status">{copyState[zone.zone_id].text}</span>
                    {/if}
                  </div>
                </details>
              {/each}
            </div>
          </details>
        </section>
      {/if}
    {/if}
  </LoadGate>
  <!-- Eigener Ladezustand: ein Fehler der Bridge-Abfrage verdeckt die übrigen Verbindungen nicht.
       Er lädt sofort, zeigt sich aber erst unter den fertigen Karten, sonst springt er nach unten. -->
  <div class={loading && !data ? 'hidden' : 'contents'}><MatterSection {client} /></div>
</OpsPage>
