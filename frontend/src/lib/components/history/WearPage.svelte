<script lang="ts">
  import { formatIsoDay } from '$lib/rooms/logic';
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { Button } from '$lib/components/ui/button';
  import HelpTip from '$lib/components/rooms/HelpTip.svelte';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import LoadingState from '$lib/components/states/LoadingState.svelte';
  import { createQuery } from '$lib/history/query.svelte';
  import { buildQuery, wearLabel } from '$lib/history/reports';
  import { appHref } from '$lib/paths';
  import type { RelayWear } from '$lib/history/types';

  const { api, prefix } = useApp();
  const PERIODS = [
    { id: '7', label: '7 Tage' },
    { id: '30', label: '30 Tage' },
    { id: '90', label: '90 Tage' },
  ] as const;
  let period = $state<'7' | '30' | '90'>('30');
  const query = createQuery(() => api.get<RelayWear>(`/ui-api/relay-wear${buildQuery({ period })}`));
  $effect(() => {
    void period;
    query.load();
  });
  // Wie im Schaltprotokoll: erst ab dieser Breite passt die Tabelle, darunter steht je Gerät eine Karte.
  const wideQuery = typeof window === 'undefined' ? null : window.matchMedia('(min-width: 1024px)');
  let wide = $state(wideQuery?.matches ?? true);
  onMount(() => {
    const update = () => (wide = wideQuery?.matches ?? true);
    wideQuery?.addEventListener('change', update);
    return () => {
      wideQuery?.removeEventListener('change', update);
      query.cancel();
    };
  });
  const data = $derived(query.data);
  const nf = new Intl.NumberFormat('de-DE');
  const pf = new Intl.NumberFormat('de-DE', { maximumFractionDigits: 2 });
  const tone = { ok: 'bg-muted', warn: 'bg-amber-500/20', high: 'bg-destructive/20 text-destructive-ink' } as const;
</script>

{#snippet stage(d: RelayWear['devices'][number])}
  {@const w = wearLabel(d.wear_level)}
  <span class="rounded-md px-1.5 py-0.5 text-xs whitespace-nowrap {tone[w.tone]}">{w.label}</span>
{/snippet}

{#snippet dayValues(d: RelayWear['devices'][number])}
  <details data-testid="wear-days">
    <summary class="min-h-11 cursor-pointer py-3 text-xs text-muted-foreground lg:min-h-9 lg:py-1">Tageswerte ({d.days.length} {d.days.length === 1 ? 'Tag' : 'Tage'})</summary>
    <table class="mt-1 w-full max-w-md border-collapse text-xs">
      <thead>
        <tr class="text-left text-muted-foreground">
          <th scope="col" class="py-1 font-medium">Tag</th>
          <th scope="col" class="py-1 text-right font-medium">Wechsel</th>
          <th scope="col" class="py-1 text-right font-medium">Tageswert hochgerechnet</th>
        </tr>
      </thead>
      <tbody>
        {#each d.days as day (day.day)}
          <tr class="border-t">
            <td class="py-1">{formatIsoDay(day.day)}</td>
            <td class="py-1 text-right tabular-nums">{day.operations}</td>
            <td class="py-1 text-right tabular-nums">{nf.format(day.annual_projection)} / Jahr</td>
          </tr>
        {/each}
      </tbody>
    </table>
  </details>
{/snippet}

<header class="mb-6">
  <div class="mb-2 flex items-center gap-1"><h1 class="m-0">Relaisverschleiß</h1><HelpTip term="relay_wear" /></div>
  <p class="text-muted-foreground">Bestätigte Schaltwechsel je Gerät, hochgerechnet aufs Jahr.</p>
  <p class="max-w-3xl text-sm text-muted-foreground" data-testid="wear-definition">
    Ein Schaltspiel ist hier jeder erfolgreich befohlene Wechsel des Relais von Aus nach Ein oder von Ein nach Aus.
    Wiederholungen desselben Zustands zählen nicht. Sollwerte an Thermostatventile, im Probebetrieb unterdrückte und gescheiterte Befehle zählen ebenfalls nicht.
  </p>
</header>

<div class="mb-4 flex flex-wrap gap-1" role="group" aria-label="Zeitraum">
  {#each PERIODS as p (p.id)}
    <Button variant={period === p.id ? 'secondary' : 'outline'} size="sm" class="min-h-9" aria-pressed={period === p.id} onclick={() => (period = p.id)}>{p.label}</Button>
  {/each}
</div>

{#if query.loading && !data}
  <LoadingState table={wide ? 3 : undefined} cards={wide ? undefined : [240, 240, 240]} />
{:else if !data}
  <div class="max-w-xl space-y-3">
    <Notice tone="error">{query.failure?.message ?? 'Der Verschleiß konnte nicht geladen werden.'}</Notice>
    <Button variant="outline" onclick={() => query.load()}>Erneut versuchen</Button>
  </div>
{:else}
  {#if query.failure}<div class="mb-3"><Notice tone="warn">Aktualisieren fehlgeschlagen: {query.failure.message}</Notice></div>{/if}
  {#if data.devices.length === 0}
    <p class="text-muted-foreground" role="status">
      Keine geschalteten Geräte im Zeitraum. Die Auswertung beginnt mit dem ersten erfolgreich befohlenen Zustand als Ausgangslage.
      <a class="underline" href={appHref(prefix, '/auswertung/ereignisse')}>Schaltprotokoll unter „Ereignisse“ ansehen</a>
    </p>
  {:else}
    {#if !wide}
      <ul class="m-0 grid list-none grid-cols-1 gap-3 p-0" role="list" aria-label="Relaisverschleiß, letzte {period} Tage" data-testid="wear-list">
        {#each data.devices as d (`${d.zone_id}-${d.device_name}`)}
          <li class="rounded-xl border bg-card p-4" data-testid="wear-card">
            <h2 class="m-0 text-sm font-medium wrap-anywhere">{d.device_name}</h2>
            <p class="m-0 mb-2 text-sm wrap-anywhere text-muted-foreground">{d.zone_name}</p>
            <dl class="m-0 grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 text-sm">
              <dt class="text-muted-foreground">Schaltwechsel</dt>
              <dd class="m-0 text-right tabular-nums">{nf.format(d.operations_total)}</dd>
              <dt class="text-muted-foreground">Pro Jahr (geschätzt)</dt>
              <dd class="m-0 text-right tabular-nums">{nf.format(d.annual_projection)}</dd>
              <dt class="text-muted-foreground">% der Lebensdauer je Jahr</dt>
              <dd class="m-0 text-right tabular-nums" data-testid="wear-percent">{pf.format(d.lifetime_percent_per_year)} %</dd>
              <dt class="text-muted-foreground">Lebensdauer</dt>
              <dd class="m-0 text-right tabular-nums">{d.lifetime_years === null ? '—' : `${pf.format(d.lifetime_years)} Jahre`}</dd>
              <dt class="text-muted-foreground">Stufe</dt>
              <dd class="m-0 text-right">{@render stage(d)}</dd>
            </dl>
            {@render dayValues(d)}
          </li>
        {/each}
      </ul>
    {:else}
    <div class="overflow-x-auto rounded-xl border">
      <table class="w-full min-w-[44rem] border-collapse text-sm" data-testid="wear-table">
        <caption class="sr-only">Relaisverschleiß, letzte {period} Tage; angenommene Lebensdauer {nf.format(data.assumed_lifetime_operations)} Schaltwechsel</caption>
        <thead>
          <tr class="bg-muted/50 text-left">
            <th scope="col" class="px-3 py-2 font-medium">Gerät</th>
            <th scope="col" class="px-3 py-2 font-medium">Raum</th>
            <th scope="col" class="px-3 py-2 text-right font-medium">Schaltwechsel</th>
            <th scope="col" class="px-3 py-2 text-right font-medium">Pro Jahr (geschätzt)</th>
            <th scope="col" class="w-48 px-3 py-2 text-right font-medium">% der Lebensdauer je Jahr</th>
            <th scope="col" class="px-3 py-2 text-right font-medium">Lebensdauer</th>
            <th scope="col" class="px-3 py-2 font-medium">Stufe</th>
          </tr>
        </thead>
        <tbody>
          {#each data.devices as d (`${d.zone_id}-${d.device_name}`)}
            <tr class="border-t">
              <th scope="row" class="px-3 py-2 text-left font-medium">{d.device_name}</th>
              <td class="px-3 py-2">{d.zone_name}</td>
              <td class="px-3 py-2 text-right tabular-nums">{nf.format(d.operations_total)}</td>
              <td class="px-3 py-2 text-right tabular-nums">{nf.format(d.annual_projection)}</td>
              <td class="px-3 py-2 text-right tabular-nums" data-testid="wear-percent">{pf.format(d.lifetime_percent_per_year)} %</td>
              <td class="px-3 py-2 text-right tabular-nums">{d.lifetime_years === null ? '—' : `${pf.format(d.lifetime_years)} Jahre`}</td>
              <td class="px-3 py-2">{@render stage(d)}</td>
            </tr>
            <tr class="border-t-0">
              <td colspan="7" class="px-3 pt-0 pb-2">
                {@render dayValues(d)}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    {/if}
    <p class="mt-3 text-xs text-muted-foreground">
      Annahme: {nf.format(data.assumed_lifetime_operations)} Schaltwechsel Lebensdauer je Relais. Das ist eine Schätzung, keine Herstellerangabe.
      Die Jahreszahl ist der Tagesdurchschnitt des gewählten Zeitraums mal 365; der heutige Tag ist noch unvollständig.
      „Ausgeführt“ bestätigt nur den erfolgreich gesendeten Befehl, nicht die körperliche Bewegung des Relais.
      Der erste bekannte Zustand ist eine Ausgangslage und kein gezählter Wechsel.
      <a class="underline" href={appHref(prefix, '/auswertung/ereignisse')} data-testid="wear-log-link">Schaltprotokoll unter „Ereignisse“ ansehen</a>
    </p>
  {/if}
{/if}
