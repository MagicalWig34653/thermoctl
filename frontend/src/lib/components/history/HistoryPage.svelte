<script lang="ts">
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { Button } from '$lib/components/ui/button';
  import { PERIODS, type PeriodId } from '$lib/history/format';
  import { ALL_ZONES, periodFromSearch, resolveHistoryZone, withZoneChoice } from '$lib/preselect';
  import { historyWording } from '$lib/history/wording';
  import { isPhone, watchPhone } from '$lib/phone';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import NoRooms from '$lib/components/states/NoRooms.svelte';
  import HeatingTime from './HeatingTime.svelte';
  import HistoryChart from './HistoryChart.svelte';

  const { router, session } = useApp();
  const zones = $derived(session.bootstrap?.zones ?? []);
  const tenant = $derived(session.bootstrap?.ui_profile === 'tenant');
  const w = $derived(historyWording(tenant));
  // Ob die Anlage scharf ist, steht schon beim ersten Bild fest (Bootstrap), damit das Band nichts
  // nachträglich verschiebt. Jeder geladene Verlauf meldet den frischen Wert und hat Vorrang.
  let loaded = $state<boolean | null>(null);
  const armed = $derived(loaded ?? session.bootstrap?.control_armed);
  onMount(() => void session.refreshArmed());

  // Am Handy ist die Erklärung eingeklappt, sonst stünde vor Raumwahl und Diagramm nur Text.
  let phone = $state(isPhone());
  onMount(() => watchPhone((now) => (phone = now)));

  // Vorwahl aus der Adresse (`?zone=`, `?period=`): nur sichtbare Räume und bekannte Zeiträume.
  // Standard ist EIN Raum (der erste sichtbare), damit die Seite am Handy nicht aus einem Stapel
  // von Diagrammen besteht; „Alle Räume“ steht in der Adresse (`?zone=alle`) und überlebt so
  // Neuladen und Verlinken.
  let period = $state<PeriodId>(periodFromSearch(router.search) ?? '7d');
  const urlPeriod = $derived(periodFromSearch(router.search));
  $effect(() => {
    if (urlPeriod !== null) period = urlPeriod;
  });
  const zoneId = $derived(resolveHistoryZone(router.search, zones));
  function chooseZone(value: string) {
    const next = value === ALL_ZONES ? null : Number(value);
    router.navigate(`${router.path}${withZoneChoice(router.search, next)}`, { replace: true, keepScroll: true });
  }
  const shown = $derived(zoneId === null ? zones : zones.filter((z) => z.id === zoneId));
  // Erster geladener Verlauf: für die Messung der Startzeit der Seite.
  let firstLoadMs = $state<number | null>(null);
</script>

<header class="mb-6">
  <h1>Temperatur &amp; Heizzeit</h1>
  <p class="text-muted-foreground">Verlauf der Raumtemperaturen mit Sollwerten und Heizanforderung, dazu die Heizzeit je Raum.</p>
</header>

{#if armed === false && zones.length > 0}
  <div class="mb-4 max-w-3xl" data-testid="history-dry-run">
    <Notice tone="warn"><strong>{w.dryRun.title}</strong> {w.dryRun.text}</Notice>
  </div>
{/if}

{#if w.help}
  <section class="mb-4 max-w-3xl text-sm text-muted-foreground" aria-label="So liest du den Verlauf" data-testid="history-help">
    <details open={!phone}>
      <summary class="cursor-pointer py-2 font-medium text-foreground sm:hidden">So liest du den Verlauf</summary>
      <p class="mt-0">{w.help.intro}</p>
      <ul class="m-0 grid list-disc gap-1 pl-5">
        {#each w.help.bullets as line (line)}<li>{line}</li>{/each}
      </ul>
    </details>
  </section>
{/if}

{#if zones.length === 0}
  <NoRooms where="verlauf" />
{:else}
  <div class="mb-4 flex flex-wrap items-center gap-3">
    {#if zones.length > 1}
      <label class="flex min-w-0 max-w-full flex-wrap items-center gap-2 text-sm">
        <span class="text-muted-foreground">Raum</span>
        <select
          class="h-9 min-w-0 max-w-[14rem] rounded-lg border bg-background px-2 text-sm"
          data-testid="history-room"
          value={zoneId ?? ALL_ZONES}
          onchange={(e) => chooseZone((e.currentTarget as HTMLSelectElement).value)}
        >
          <option value={ALL_ZONES}>Alle Räume</option>
          {#each zones as z (z.id)}<option value={z.id}>{z.name}</option>{/each}
        </select>
      </label>
    {/if}
    <div class="flex flex-wrap gap-1" role="group" aria-label="Zeitraum">
      {#each PERIODS as p (p.id)}
        <Button variant={period === p.id ? 'secondary' : 'outline'} size="sm" class="min-h-9" aria-pressed={period === p.id} onclick={() => (period = p.id)}>{p.label}</Button>
      {/each}
    </div>
  </div>

  <div class="space-y-6" data-first-load-ms={firstLoadMs ?? ''}>
    <ul class="m-0 grid list-none gap-4 p-0">
      {#each shown as z, i (z.id)}
        <li class="min-w-0">
          <HistoryChart
            {zones}
            zoneId={z.id}
            {period}
            filters={false}
            lazy={i > 1}
            heading="h2"
            onLoaded={(ms, controlArmed) => {
              if (firstLoadMs === null) firstLoadMs = ms;
              loaded = controlArmed;
            }}
          />
        </li>
      {/each}
    </ul>
    <HeatingTime zoneId={zoneId} />
  </div>
{/if}
