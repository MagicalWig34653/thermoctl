<script lang="ts">
  import { useApp } from '$lib/context';
  import { Button } from '$lib/components/ui/button';
  import { appHref } from '$lib/paths';
  import { DESTINATION_PATHS } from '$lib/dashboard/catalog';
  import { EMPTY_ROOMS, formatInstant } from '$lib/rooms/logic';
  import { emergencyRooms, emptyState, homeLine, notSwitchingLine, plantChips } from '$lib/rooms/plant';
  import type { Rooms } from '$lib/rooms/types';
  import Notice from './Notice.svelte';

  // Fester Statusbereich oben in der Übersicht: unabhängig vom persönlichen Layout, nicht
  // ausblendbar, nicht Teil des Anpassens. Anlagensicht: Anlagenhinweise. Wohnungssicht:
  // nur die Beruhigungs- bzw. Hinweiszeile. Alles kommt vom Server (/ui-api/rooms).
  let { data }: { data: Rooms } = $props();
  const { prefix } = useApp();

  const plant = $derived(data.plant);
  const home = $derived(data.home);
  const chipCls = {
    warn: 'border-amber-500/50 bg-amber-500/10',
    quiet: 'bg-muted',
    warm: 'border-emerald-600/40 bg-emerald-600/10',
  };
  const stopped = $derived(notSwitchingLine(data.actuation));
  const chips = $derived(plant ? plantChips(plant, (iso) => formatInstant(iso, data.timezone)) : []);
  const emergencies = $derived(emergencyRooms(data.rooms));
  const empty = $derived(plant ? emptyState(data.rooms, plant) : null);
  const line = $derived(home ? homeLine(home) : null);
</script>

<section aria-label="Anlagenhinweise" class="flex flex-col gap-3" data-testid="plant-status">
  {#if plant}
    {#if stopped}
      <div data-testid="not-switching" data-reason={stopped.reason}><Notice tone="warn">{stopped.text}</Notice></div>
    {/if}
    {#if chips.length > 0}
        <ul class="m-0 flex list-none flex-wrap gap-2 p-0" aria-label="Hinweise zur Anlage">
          {#each chips as chip (chip.id)}
            <li class="rounded-full border px-3 py-1 text-xs {chipCls[chip.tone]}" title={chip.title} data-testid={`chip-${chip.id}`}>
              {#if chip.id === 'vacation'}
                <!-- Trefferfläche (44 px am Touch) ragt über die Form hinaus, statt sie aufzublasen. -->
                <a class="underline-offset-2 hover:underline pointer-coarse:-mx-3 pointer-coarse:-my-3.5 pointer-coarse:px-3" href={appHref(prefix, DESTINATION_PATHS.absence)}>{chip.text}</a>
              {:else}{chip.text}{/if}
            </li>
          {/each}
        </ul>
    {/if}

    {#each emergencies as e (e.room.id)}
      <div data-testid="emergency-banner"><Notice tone="warn"><strong>{e.room.name}:</strong> {e.headline}<span class="block text-xs text-muted-foreground">{e.detail}</span></Notice></div>
    {/each}

    {#if empty?.show}
      <div class="rounded-xl border bg-card p-6 text-center" data-testid="empty-zones">
        <p class="mb-1 text-base font-medium">{EMPTY_ROOMS.title}</p>
        <p class="mb-3 text-sm text-muted-foreground">{EMPTY_ROOMS.text}</p>
        {#if empty.canCreate}<Button href={appHref(prefix, EMPTY_ROOMS.path)} data-testid="create-first-zone">{EMPTY_ROOMS.action}</Button>{/if}
      </div>
    {/if}
  {:else if line}
    <div data-testid="home-line" data-calm={line.calm}>
      <Notice tone={line.calm ? 'success' : 'warn'}><strong>{line.title}</strong>{#if line.text}<span class="block text-xs text-muted-foreground">{line.text}</span>{/if}</Notice>
    </div>
  {/if}
</section>
