<script lang="ts">
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { decimalComma } from '$lib/rooms/decimal';
  import { createSettingsStore } from '$lib/operations/settings.svelte';
  import { createSaver } from '$lib/operations/saver.svelte';
  import {
    defaultsPayload, dirtyFields, draftFromFields, errorAt, generalError, sameNumber,
  } from '$lib/operations/logic';
  import { withoutSecondsSuffix } from '$lib/operations/duration';
  import { timeZoneOptions } from '$lib/operations/timezones';
  import type { NumberField } from '$lib/operations/types';
  import DurationField from './DurationField.svelte';
  import FormCard from './FormCard.svelte';
  import LoadGate from './LoadGate.svelte';
  import FieldGroup from './FieldGroup.svelte';
  import NumField from './NumField.svelte';
  import OpsPage from './OpsPage.svelte';
  import SaveRow from './SaveRow.svelte';
  import ToggleRow from './ToggleRow.svelte';

  // Regelvorgaben der Anlage. Der Server verlangt alle Felder und die Zeitzone in einem Aufruf;
  // die beiden Sonnenfelder gehören zur Sonnenabsenkung und werden dort bearbeitet, hier aber
  // unverändert mitgeschickt.
  const { api } = useApp();
  const store = createSettingsStore(api);
  const saver = createSaver();
  let draft = $state<Record<string, string>>({});
  let timezone = $state('');
  let ready = $state(false);

  const UNTIL_SWITCH = 'temporary_setpoint_until_next_switch';
  const SOLAR = ['default_solar_setback_max_k', 'solar_setback_lookahead_hours'];
  const GROUPS: { title: string; help?: string; names: string[] }[] = [
    { title: 'Schaltverhalten', help: 'hysteresis', names: ['default_hysteresis_k', 'default_min_on_seconds', 'default_min_off_seconds'] },
    { title: 'Sensoren und Fenster', names: ['default_sensor_timeout_seconds', 'default_window_resume_delay_seconds', 'stuck_reading_hours'] },
    { title: 'Takt', names: ['polling_interval_seconds', 'shadow_interval_seconds'] },
    { title: 'Aufbewahrung und Sitzung', names: ['measurement_retention_days', 'shadow_decision_retention_days', 'command_log_retention_days', 'command_log_max_mb', 'session_lifetime_seconds'] },
    { title: 'Relais', names: ['assumed_relay_lifetime_operations'] },
  ];

  function reset() {
    if (!store.data) return;
    draft = draftFromFields(store.data.defaults);
    timezone = store.data.timezone;
  }
  // Auch beim erneuten Versuch erst füllen, dann zeigen: Das Formular darf nie ohne Werte erscheinen.
  async function load() {
    ready = false;
    await store.load();
    reset();
    ready = true;
  }
  onMount(load);

  const fields = $derived(store.data?.defaults ?? []);
  const byName = $derived(new Map(fields.map((f) => [f.name, f])));
  const grouped = $derived(new Set([...GROUPS.flatMap((g) => g.names), ...SOLAR]));
  const rest = $derived(fields.filter((f) => !grouped.has(f.name)));
  const shown = $derived(fields.filter((f) => !SOLAR.includes(f.name)));
  const dirty = $derived(
    dirtyFields(shown, draft).length > 0 || (store.data !== null && timezone.trim() !== store.data.timezone),
  );
  const placed = $derived(new Set([...shown.map((f) => f.name), 'timezone']));
  const zones = $derived(timeZoneOptions(store.data?.timezone ?? ''));

  async function submit() {
    if (!store.data) return;
    const result = await saver.run(
      () => {
        const body = defaultsPayload(store.data!, draft, timezone);
        return store.client.saveDefaults(body.values, body.timezone);
      },
      () => 'Regelvorgaben gespeichert.',
    );
    if (result) {
      store.adopt(result);
      reset();
    } else if (saver.failure?.field) {
      document.getElementById(`rv-${saver.failure.field}`)?.focus();
    }
  }

  const hint = (f: NumberField) => `Erlaubt: ${decimalComma(f.minimum)} bis ${decimalComma(f.maximum)}`;
  const helpFor = (name: string) =>
    name === 'default_hysteresis_k' ? 'hysteresis' : name === 'default_min_on_seconds' || name === 'default_min_off_seconds' ? 'min_times' : undefined;
</script>

{#snippet control(field: NumberField)}
  {@const id = `rv-${field.name}`}
  {#if field.name === UNTIL_SWITCH}
    <ToggleRow
      {id}
      label="Sollwertrad: Übersteuerung endet an der nächsten Schaltung"
      description="Aus: Die Übersteuerung endet nach einer festen Dauer."
      bind:checked={() => sameNumber(draft[field.name], '1'), (on) => (draft[field.name] = on ? '1' : '0')}
      disabled={!store.data?.may_edit}
      error={errorAt(saver.failure, field.name)}
    />
  {:else if field.name.endsWith('_seconds')}
    <DurationField
      {id}
      label={withoutSecondsSuffix(field.label)}
      bind:value={draft[field.name]}
      minimum={field.minimum}
      maximum={field.maximum}
      help={helpFor(field.name)}
      disabled={!store.data?.may_edit}
      error={errorAt(saver.failure, field.name)}
    />
  {:else}
    <NumField
      {id}
      label={field.label}
      bind:value={draft[field.name]}
      inputmode={field.integer ? 'numeric' : 'decimal'}
      disabled={!store.data?.may_edit}
      help={helpFor(field.name)}
      hint={hint(field)}
      error={errorAt(saver.failure, field.name)}
    />
  {/if}
{/snippet}

<OpsPage title="Regelvorgaben" description="Vorgaben für die ganze Anlage. Räume übernehmen sie, solange sie keinen eigenen Wert haben.">
  <LoadGate loaded={ready && store.data !== null} loading={store.loading || !ready} failure={store.failure} onretry={load}>
    {#if store.data}
      <FormCard id="regelvorgaben" title="Anlagenvorgaben" description="Eine Änderung gilt für alle Räume ohne eigenen Wert. Die Sonnenabsenkung hat eine eigene Seite.">
        {#each GROUPS as group, gi (group.title)}
          {@const members = group.names.flatMap((n) => (byName.get(n) ? [byName.get(n)!] : []))}
          {#if members.length}
            <FieldGroup id={`rv-g${gi}`} title={group.title}>
              {#each members as field (field.name)}
                {@render control(field)}
              {/each}
            </FieldGroup>
          {/if}
        {/each}
        {#if rest.length}
          <FieldGroup id="rv-rest" title="Weitere Vorgaben">
            {#each rest as field (field.name)}
              {@render control(field)}
            {/each}
          </FieldGroup>
        {/if}
        <FieldGroup id="rv-zone" title="Zeitzone">
          <div>
            <label class="mb-1 flex min-h-8 items-center text-sm font-medium" for="rv-timezone">Zeitzone der Anlage</label>
            <select id="rv-timezone" class="h-11 w-full rounded-lg border bg-background px-3 text-base md:text-sm" bind:value={timezone} disabled={!store.data.may_edit} aria-describedby="rv-timezone-hint" aria-invalid={errorAt(saver.failure, 'timezone') ? 'true' : undefined}>
              {#each zones.common as zone (zone.value)}
                <option value={zone.value}>{zone.label}</option>
              {/each}
              <optgroup label="Weitere Zeitzonen">
                {#each zones.other as zone (zone.value)}
                  <option value={zone.value}>{zone.label}</option>
                {/each}
              </optgroup>
            </select>
            <p id="rv-timezone-hint" class="mt-1 mb-0 text-xs text-muted-foreground">Aus der Liste wählen. Wochenpläne und Anzeigen richten sich danach.</p>
            {#if errorAt(saver.failure, 'timezone')}<p class="mt-1 mb-0 text-sm text-destructive">{errorAt(saver.failure, 'timezone')}</p>{/if}
          </div>
        </FieldGroup>
        {#if store.data.may_edit}
          <SaveRow {saver} {dirty} label="Regelvorgaben speichern" onsave={submit} onreset={reset} general={generalError(saver.failure, (f) => placed.has(f))} />
        {:else}
          <p class="text-sm text-muted-foreground">Du kannst die Vorgaben ansehen, aber nicht ändern.</p>
        {/if}
      </FormCard>
    {/if}
  </LoadGate>
</OpsPage>
