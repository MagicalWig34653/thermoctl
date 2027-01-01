<script lang="ts">
  import LoadingState from '$lib/components/states/LoadingState.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import { onMount } from 'svelte';
  import ChevronRight from '@lucide/svelte/icons/chevron-right';
  import { Button } from '$lib/components/ui/button';
  import { Switch } from '$lib/components/ui/switch';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import type { OperationsClient } from '$lib/operations/client';
  import { opsFailure } from '$lib/operations/logic';
  import { functionSummary, switchedOn } from '$lib/operations/matter';
  import type { MatterFunctions } from '$lib/operations/types';

  // „Funktionen über Matter“: was die Bridge anbietet, für alle Räume und je Raum. Jeder Schalter
  // speichert sofort; angezeigt wird immer der Stand des Servers.
  let { client, onchanged }: { client: OperationsClient; onchanged: () => void } = $props();

  let data = $state<MatterFunctions | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  async function load() {
    try {
      data = await client.matterFunctions();
      error = null;
    } catch (failure) {
      error = opsFailure(failure, 'read').message;
    }
  }
  onMount(() => void load());

  async function set(code: string, zoneId: number | null, enabled: boolean | null) {
    if (busy) return;
    busy = true;
    error = null;
    try {
      data = await client.setMatterFunction(code, zoneId, enabled);
      onchanged();
    } catch (failure) {
      const message = opsFailure(failure).message;
      // Etwa „nicht verfügbar“ nach einer Änderung anderswo: neu lesen, Meldung stehen lassen.
      await load();
      error = message;
    } finally {
      busy = false;
    }
  }

  const rooms = $derived(data?.functions.filter((f) => f.level === 'room') ?? []);
  const plant = $derived(data?.functions.filter((f) => f.level === 'plant') ?? []);
</script>

{#snippet reset(testid: string, label: string, run: () => void)}
  <Button variant="ghost" size="sm" class="min-h-10 px-2 text-xs" disabled={busy} data-testid={testid} aria-label={label} onclick={run}>
    Auf Standard zurücksetzen
  </Button>
{/snippet}

<div data-testid="matter-functions">
  <h3 class="mb-1 text-base">Funktionen über Matter</h3>
  <p class="mb-2 text-sm text-muted-foreground">
    Änderungen wirken ohne neues Koppeln, sobald die Bridge die neuen Freigaben übernimmt.
    Abgeschaltete Geräte verschwinden aus Apple Home. Beim Wiedereinschalten muss die Raumzuordnung
    dort gegebenenfalls neu gesetzt werden.
  </p>
  {#if error}
    {#if !data}
      <ErrorState message={error} onretry={load} />
    {:else}
      <div class="mb-2"><Notice tone="error">{error}</Notice></div>
    {/if}
  {/if}
  {#if !data}
    {#if !error}<LoadingState />{/if}
  {:else}
    {#each [{ title: 'Je Raum', hint: 'Der Schalter gilt für alle Räume ohne eigene Einstellung.', list: rooms }, { title: 'Anlage', hint: null, list: plant }] as group (group.title)}
      <h4 class="mt-3 mb-0 text-sm font-semibold">{group.title}</h4>
      {#if group.hint}<p class="mb-1 text-xs text-muted-foreground">{group.hint}</p>{/if}
      <ul class="m-0 mt-1 list-none space-y-2 p-0">
        {#each group.list as fn (fn.code)}
          {@const summary = functionSummary(fn)}
          <li class="rounded-lg border px-3 py-2" data-testid={`matter-function-${fn.code}`}>
            <div class="flex items-center justify-between gap-3">
              <div class="min-w-0">
                <label class="text-sm font-medium break-words {fn.level === 'plant' && !fn.available ? 'text-muted-foreground' : ''}" for={`matter-switch-${fn.code}`}>{fn.label}</label>
                {#if fn.reason}<p class="mb-0 text-xs text-muted-foreground">{fn.reason}</p>{/if}
                {#if summary}<p class="mb-0 text-xs font-medium">{summary}</p>{/if}
              </div>
              <Switch
                id={`matter-switch-${fn.code}`}
                data-testid={`matter-switch-${fn.code}`}
                bind:checked={() => (fn.level === 'plant' ? switchedOn(fn) : fn.enabled), (value) => set(fn.code, null, value)}
                disabled={busy || (fn.level === 'plant' && !fn.available)}
              />
            </div>
            {#if fn.custom}
              <div class="-ml-2">
                {@render reset(`matter-default-${fn.code}`, `${fn.label}: auf Standard zurücksetzen`, () => set(fn.code, null, null))}
              </div>
            {/if}
            {#if fn.zones.length}
              <details class="group mt-1">
                <summary class="flex min-h-10 cursor-pointer items-center gap-1 text-sm text-muted-foreground">
                  <ChevronRight class="size-4 shrink-0 transition-transform group-open:rotate-90" aria-hidden="true" />
                  Je Raum anpassen
                </summary>
                <ul class="m-0 list-none divide-y p-0">
                  {#each fn.zones as zone (zone.zone_id)}
                    <li class="py-1.5">
                      <div class="flex min-h-8 items-center justify-between gap-3">
                        <div class="min-w-0">
                          <label class="text-sm break-words {zone.available ? '' : 'text-muted-foreground'}" for={`matter-switch-${fn.code}-${zone.zone_id}`}>{zone.name}</label>
                          {#if zone.reason}<p class="mb-0 text-xs text-muted-foreground">{zone.reason}</p>{/if}
                          {#if zone.override !== null}<p class="mb-0 text-xs text-muted-foreground">Eigene Einstellung</p>{/if}
                        </div>
                        <Switch
                          id={`matter-switch-${fn.code}-${zone.zone_id}`}
                          data-testid={`matter-switch-${fn.code}-${zone.zone_id}`}
                          bind:checked={() => switchedOn(zone), (value) => set(fn.code, zone.zone_id, value)}
                          disabled={busy || !zone.available}
                        />
                      </div>
                      {#if zone.override !== null}
                        <div class="-ml-2">
                          {@render reset(`matter-default-${fn.code}-${zone.zone_id}`, `${fn.label}, ${zone.name}: auf Standard zurücksetzen`, () => set(fn.code, zone.zone_id, null))}
                        </div>
                      {/if}
                    </li>
                  {/each}
                </ul>
              </details>
            {/if}
          </li>
        {/each}
      </ul>
    {/each}

    <h4 class="mt-3 mb-1 text-sm font-semibold">Nicht über Matter</h4>
    <ul class="m-0 list-none space-y-2 p-0">
      {#each data.fixed as item (item.code)}
        <li class="flex items-center justify-between gap-3 rounded-lg border bg-muted/40 px-3 py-2" data-testid={`matter-fixed-${item.code}`}>
          <div class="min-w-0 text-muted-foreground">
            <span class="text-sm font-medium break-words">{item.label}</span>
            <p class="mb-0 text-xs">{item.reason}</p>
          </div>
          <Switch checked={false} disabled aria-label={`${item.label} (nicht schaltbar)`} />
        </li>
      {/each}
    </ul>
  {/if}
</div>
