<script lang="ts">
  import { untrack } from 'svelte';
  import { Input } from '$lib/components/ui/input';
  import { DURATION_UNITS, bestUnit, formatDuration, outOfRange, toSeconds, toUnit, type DurationUnit } from '$lib/operations/duration';
  import OpsHelp from './OpsHelp.svelte';

  // A duration with its unit. `value` stays in seconds; only the display changes with the unit.
  let {
    id,
    label,
    value = $bindable(''),
    minimum,
    maximum,
    help,
    error = null,
    disabled = false,
  }: {
    id: string;
    label: string;
    value?: string;
    minimum: string;
    /** Absent when the server names no upper limit. */
    maximum?: string;
    help?: string;
    error?: string | null;
    disabled?: boolean;
  } = $props();

  let unit = $state<DurationUnit>(untrack(() => bestUnit(value)));
  let text = $state(untrack(() => toUnit(value, unit)));
  // A value set from outside (loaded, saved, discarded) picks its unit again; typing does not.
  $effect.pre(() => {
    const next = value;
    untrack(() => {
      if (toSeconds(text, unit) === next) return;
      unit = bestUnit(next);
      text = toUnit(next, unit);
    });
  });

  const range = $derived(maximum === undefined ? `ab ${formatDuration(minimum)}` : `${formatDuration(minimum)} bis ${formatDuration(maximum)}`);
  // The server names the limits in seconds, which nobody sees here.
  const message = $derived(
    error && outOfRange(value, minimum, maximum) ? `Bitte einen Wert von ${range} angeben.` : error,
  );
</script>

<div>
  <div class="mb-1 flex min-h-8 items-center gap-1">
    <label class="text-sm font-medium" for={id}>{label}</label>
    {#if help}<OpsHelp term={help} />{/if}
  </div>
  <div class="flex gap-2">
    <Input
      {id}
      inputmode="decimal"
      {disabled}
      autocomplete="off"
      class="h-11 min-w-0 flex-1"
      bind:value={() => text, (next) => { text = next; value = toSeconds(next, unit); }}
      aria-invalid={message ? 'true' : undefined}
      aria-describedby={message ? `${id}-hint ${id}-error` : `${id}-hint`}
    />
    <select
      id={`${id}-unit`}
      class="h-11 rounded-lg border bg-background px-2 text-base md:text-sm"
      aria-label={`Einheit für ${label}`}
      {disabled}
      bind:value={() => unit, (next) => { unit = next; value = toSeconds(text, next); }}
    >
      {#each DURATION_UNITS as option (option.unit)}
        <option value={option.unit}>{option.many}</option>
      {/each}
    </select>
  </div>
  <p id={`${id}-hint`} class="mt-1 mb-0 text-xs text-muted-foreground">Erlaubt: {range}</p>
  {#if message}<p id={`${id}-error`} class="mt-1 mb-0 text-sm text-destructive">{message}</p>{/if}
</div>
