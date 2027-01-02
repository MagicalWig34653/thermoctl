<script lang="ts">
  // "Zähler" (card D9336213, concept section 4): the one place to administer water meters.
  // Rights are checked by the server; values only arrive for people who may see consumption.
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { appHref } from '$lib/paths';
  import { hold } from '$lib/unsaved';
  import { Button } from '$lib/components/ui/button';
  import * as Dialog from '$lib/components/ui/dialog';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import LoadingState from '$lib/components/states/LoadingState.svelte';
  import ToggleRow from '$lib/components/operations/ToggleRow.svelte';
  import { deviceFailure, failureText } from '$lib/devices/errors';
  import { toFailure } from '$lib/rooms/logic';
  import { createMetersClient, type FoundMeter, type MeterPoint, type MeterSettings, type MetersPage } from '$lib/meters/client';
  import {
    MONTHS,
    ago,
    cutoffDays,
    inputNumber,
    kindLabel,
    lastReception,
    readingText,
    receptionLine,
    retentionLabel,
    withCurrent,
  } from '$lib/meters/logic';

  const { api, prefix, session } = useApp();
  const client = createMetersClient(api);
  const REFRESH_MS = 15_000;

  let data = $state<MetersPage | null>(null);
  let loadError = $state<string | null>(null);
  let now = $state(new Date());
  let busy = $state(false);
  let notice = $state<{ tone: 'error' | 'success' | 'warn'; text: string; where: string } | null>(null);
  let form = $state<MeterSettings | null>(null);
  let generation = 0;

  const same = (a: MeterSettings, b: MeterSettings) =>
    (Object.keys(b) as (keyof MeterSettings)[]).every((k) => a[k] === b[k]);
  const dirty = $derived(!!form && !!data && !same(form, data.settings));
  $effect(() => (dirty ? hold() : undefined));

  // A form somebody is typing in survives the refresh; `discard` takes the stored values.
  function take(next: MetersPage, discard = false) {
    if (discard || !form || !data || same(form, data.settings)) form = { ...next.settings };
    dropStaleDialog(next);
    data = next;
    now = new Date();
    loadError = null;
  }

  // An open dialog belongs to the meter it was opened on. If that one was replaced or removed,
  // or the values are no longer for this person, the dialog and its prefilled value go.
  function dropStaleDialog(next: MetersPage) {
    const d = dialog;
    if (!d || d.type === 'adopt') return;
    const current = next.points.find((p) => p.id === d.point.id);
    if (current && current.meter_number === d.point.meter_number && current.values_visible === d.point.values_visible) return;
    dialog = null;
    notice = { tone: 'warn', text: 'Der Zähler wurde inzwischen geändert. Bitte prüfe ihn noch einmal.', where: 'page' };
  }

  async function load() {
    const mine = ++generation;
    try {
      const next = await client.page();
      if (mine === generation) take(next);
    } catch (error) {
      if (mine === generation) loadError = toFailure(error, 'read').message;
    }
  }

  onMount(() => {
    void load();
    // New meters and values appear by themselves.
    const timer = setInterval(() => {
      if (!document.hidden && !busy) void load();
    }, REFRESH_MS);
    return () => {
      clearInterval(timer);
      generation += 1;
    };
  });

  /** Runs one write once; true if it worked. A failure is said at `where`, success at `done`
   *  (next to what was changed, unless that is gone). */
  async function run(where: string, action: () => Promise<MetersPage>, ok: string, done = where): Promise<boolean> {
    if (busy) return false;
    busy = true;
    notice = null;
    generation += 1;
    try {
      take(await action(), where === 'settings');
      dialog = null;
      notice = { tone: 'success', text: ok, where: done };
      return true;
    } catch (error) {
      const f = deviceFailure(error);
      notice = { tone: f.isConflict ? 'warn' : 'error', text: failureText(f), where };
      if (f.reload) await load();
      return false;
    } finally {
      busy = false;
    }
  }

  // -- dialogs -------------------------------------------------------------------------------
  type Dialogs =
    | { type: 'adopt'; found: FoundMeter; name: string; zone: number | ''; start: string }
    | { type: 'rename'; point: MeterPoint; name: string }
    | { type: 'replace'; point: MeterPoint; day: string; end: string; found: string; start: string }
    | { type: 'remove'; point: MeterPoint; keep: boolean };
  let dialog = $state<Dialogs | null>(null);

  function open(next: Dialogs) {
    notice = null;
    dialog = next;
  }
  const candidates = (point: MeterPoint) => data?.discovered.filter((d) => d.kind === point.kind) ?? [];

  function submit(event: SubmitEvent) {
    event.preventDefault();
    const d = dialog;
    if (!d) return;
    if (d.type === 'adopt') {
      void run('dialog', () => client.adopt({
        discovered_id: d.found.id, name: d.name, zone_id: d.zone === '' ? null : d.zone,
        start_value: d.start.trim() || null,
      }), `Zähler übernommen: ${d.name.trim()}`, 'page');
    } else if (d.type === 'rename') {
      void run('dialog', () => client.update(d.point.id, { name: d.name }), 'Name gespeichert.', `point-${d.point.id}`);
    } else if (d.type === 'replace') {
      void run('dialog', () => client.replace(d.point.id, {
        discovered_id: d.found, end_value: d.end, start_value: d.start.trim() || null, day: d.day || null,
        meter_number: d.point.meter_number ?? '',
      }), 'Tausch gespeichert.', `point-${d.point.id}`);
    } else {
      void run('dialog', () => client.remove(d.point.id, d.keep, d.point.meter_number ?? ''),
        d.keep ? 'Zähler entfernt. Die Werte bleiben.' : 'Zähler und Werte gelöscht.',
        d.keep ? `point-${d.point.id}` : 'page');
    }
  }

  async function move(point: MeterPoint, select: HTMLSelectElement) {
    const zone = select.value === '' ? null : Number(select.value);
    const done = await run(`point-${point.id}`, () => client.update(point.id, { zone_id: zone }), 'Raum gespeichert.');
    if (!done) select.value = String(point.zone_id ?? '');
  }

  function dismiss(found: FoundMeter) {
    return run(`found-${found.id}`, () => client.dismiss(found.id),
      'Nicht übernommen. Bis zum nächsten Neustart bleibt der Zähler ausgeblendet; dauerhaft weg ist er, wenn du am Empfänger die Markierung entfernst.',
      'page');
  }

  function saveSettings(event: SubmitEvent) {
    event.preventDefault();
    const values = form;
    if (values) void run('settings', () => client.settings(values), 'Vorgaben gespeichert.');
  }
  function fitDay() {
    if (form) form.cutoff_day = Math.min(form.cutoff_day, cutoffDays(form.cutoff_month).length);
  }

  const paths = $derived(new Set((session.bootstrap?.navigation ?? []).map((i) => i.path)));
  const canPeople = $derived(paths.has('/users') || paths.has('/groups'));
  const newest = $derived(
    lastReception([
      ...(data?.points.map((p) => p.last_received_at) ?? []),
      ...(data?.discovered.map((d) => d.received_at) ?? []),
    ]),
  );
  const input = 'h-11 w-full min-w-0 rounded-lg border bg-background px-3 text-base md:text-sm';
  const card = 'rounded-xl border bg-card p-4 sm:p-5';
</script>

<header class="mb-5">
  <h1>Zähler</h1>
  <p class="m-0 text-muted-foreground">Welche Zähler zur Wohnung gehören und in welchem Raum sie sitzen.</p>
</header>

{#snippet message(where: string)}
  {#if notice?.where === where}<Notice tone={notice.tone}>{notice.text}</Notice>{/if}
{/snippet}

{#snippet zoneOptions()}
  <option value="">Ganze Wohnung</option>
  {#each data?.zones ?? [] as z (z.id)}<option value={z.id}>{z.name}</option>{/each}
{/snippet}

{#if loadError && !data}
  <ErrorState message={loadError} onretry={() => { loadError = null; void load(); }} />
{:else if !data || !form}
  <div class="max-w-3xl"><LoadingState cards={[180, 180]} stacked /></div>
{:else}
  <div class="grid max-w-3xl gap-4">
    {#if loadError}<Notice tone="warn">{loadError} Die Angaben unten sind vielleicht nicht mehr aktuell.</Notice>{/if}

    {#if data.receiver.state === 'connected'}
      <p class="m-0 flex flex-wrap items-center gap-x-2" data-testid="receiver">
        <span class="size-2.5 shrink-0 rounded-full bg-primary" aria-hidden="true"></span>
        <strong>Zähler-Empfänger verbunden</strong>
        {#if newest}<span class="text-muted-foreground">letzter Wert {ago(newest, now)}</span>{/if}
      </p>
    {:else}
      <div data-testid="receiver">
        <Notice tone="warn">
          <strong class="block">Der Zähler-Empfänger ist nicht verbunden.</strong>
          {data.receiver.state === 'never' || !data.receiver.since
            ? 'Er hat sich noch nicht bei thermoctl gemeldet.'
            : `Seine Verbindung ist ${ago(data.receiver.since, now)} abgebrochen.`}
          {#if newest}Letzter Wert {ago(newest, now)}.{/if}
        </Notice>
      </div>
    {/if}

    {@render message('page')}

    {#each data.discovered as found (found.id)}
      <section class="{card} grid gap-3" data-testid="found-meter" aria-labelledby={`found-${found.id}`}>
        <div>
          <h2 id={`found-${found.id}`} class="m-0 text-lg">Neuer Zähler gefunden</h2>
          <p class="m-0 wrap-anywhere">
            {kindLabel(found.kind)}, Zählernummer {found.meter_number}. Gehört er zu dieser Wohnung? Die Nummer steht auf dem Zähler.
          </p>
        </div>
        <div class="flex flex-wrap gap-2">
          <Button class="min-h-11" disabled={busy} onclick={() => open({ type: 'adopt', found, name: kindLabel(found.kind), zone: '', start: '' })}>Zähler übernehmen</Button>
          <Button class="min-h-11" variant="outline" disabled={busy} onclick={() => dismiss(found)}>Nicht übernehmen</Button>
        </div>
        {@render message(`found-${found.id}`)}
      </section>
    {/each}

    {#each data.points as p (p.id)}
      <section class="{card} grid gap-3" data-testid="meter-point" aria-labelledby={`point-${p.id}`}>
        <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div class="min-w-0">
            <h2 id={`point-${p.id}`} class="m-0 text-lg wrap-anywhere">{p.name}</h2>
            <p class="m-0 text-sm text-muted-foreground wrap-anywhere">
              {kindLabel(p.kind)}{p.removed ? ' · Zähler entfernt, Werte behalten' : ` · Zählernummer ${p.meter_number}`}
            </p>
          </div>
          <div class="sm:text-right">
            {#if p.values_visible && p.reading !== null}
              <p class="m-0 text-xl font-semibold tabular-nums" data-testid="reading">{readingText(p.reading)}</p>
            {:else if !p.values_visible}
              <p class="m-0 text-sm" data-testid="reading-hidden">Zählerstand für dich nicht sichtbar</p>
            {/if}
            {#if !p.removed}
              <p class="m-0 text-sm text-muted-foreground" data-testid="reception">{receptionLine(p.reception, p.last_received_at, now)}</p>
            {/if}
          </div>
        </div>
        {#if p.counter_went_down}
          <Notice tone="warn">Der Zähler meldet weniger als zuvor. Wurde er getauscht?</Notice>
        {/if}
        {#if p.flow_alert}
          <Notice tone="warn">Hier läuft seit mindestens {data.settings.flow_alert_hours} Stunden ohne Pause Wasser.</Notice>
        {/if}
        <div class="flex flex-wrap items-center gap-2">
          <label class="flex min-w-0 items-center gap-2">
            <span class="text-muted-foreground">Raum</span>
            <select class="{input} max-w-56" value={p.zone_id ?? ''} disabled={busy} onchange={(e) => move(p, e.currentTarget)}>
              {@render zoneOptions()}
            </select>
          </label>
          {#if !p.removed}
            <Button class="min-h-11" variant="outline" disabled={busy} onclick={() => open({
              type: 'replace', point: p, day: data!.today, end: inputNumber(p.reading), found: candidates(p)[0]?.id ?? '', start: '',
            })}>Zähler wurde getauscht</Button>
          {/if}
          <Button class="min-h-11" variant="outline" disabled={busy} onclick={() => open({ type: 'rename', point: p, name: p.name })}>Umbenennen</Button>
          <Button class="min-h-11" variant="ghost" disabled={busy} onclick={() => open({ type: 'remove', point: p, keep: !p.removed })}>
            {p.removed ? 'Werte löschen' : 'Entfernen'}
          </Button>
        </div>
        {@render message(`point-${p.id}`)}
      </section>
    {/each}

    {#if data.receiver.state !== 'connected'}
      <section class={card} data-testid="connect-guide">
        <h2 class="m-0 mb-2 text-lg">So verbindest du den Empfänger</h2>
        <ol class="m-0 grid list-decimal gap-2 pl-5">
          <li>Prüfe, ob der Empfänger Strom und WLAN hat.</li>
          <li>Öffne seine Seite im Browser, meist <strong>zaehlerfunk.local</strong>.</li>
          <li>Trag dort denselben MQTT-Server ein, den thermoctl benutzt.</li>
        </ol>
        {#if paths.has('/interfaces')}
          <a class="mt-2 inline-flex min-h-11 items-center underline" href={appHref(prefix, '/system/verbindungen')}>MQTT-Server unter „Verbindungen“ ansehen</a>
        {/if}
      </section>
    {:else if !data.points.length && !data.discovered.length}
      <section class={card} data-testid="empty-guide">
        <h2 class="m-0 mb-2 text-lg">Noch kein Zähler gefunden</h2>
        <ol class="m-0 grid list-decimal gap-2 pl-5">
          <li>Öffne die Seite des Zähler-Empfängers im Browser, meist <strong>zaehlerfunk.local</strong>.</li>
          <li>Markiere dort deine Zähler als eigene und trag ihre Schlüssel ein. Die Schlüssel bekommst du vom Vermieter oder Messdienst, sie bleiben auf dem Empfänger.</li>
          <li>Komm hierher zurück. Der Zähler erscheint von selbst, sobald der Empfänger ihn gehört hat.</li>
        </ol>
      </section>
    {/if}

    <section class={card} data-testid="readers">
      <h2 class="m-0 mb-1 text-lg">Wer den Verbrauch sieht</h2>
      <p class="m-0">
        {#if data.readers.length}
          {data.readers.length === 1 ? 'Gruppe' : 'Gruppen'} {data.readers.map((name) => `„${name}“`).join(', ')}.
        {:else}
          <strong>Noch niemand darf den Verbrauch sehen.</strong>
        {/if}
        Der Verbrauch verrät, ob jemand zu Hause ist.
      </p>
      {#if canPeople}
        <a class="inline-flex min-h-11 items-center underline" href={appHref(prefix, '/personen/rechte')}>Unter „Personen & Rechte“ ändern</a>
      {:else}
        <p class="m-0 mt-1 text-muted-foreground">Ändern kann das, wer Gruppen und Rechte verwaltet.</p>
      {/if}
    </section>

    <form class={card} onsubmit={saveSettings} data-testid="meter-settings">
      <!-- Locked while saving: the answer replaces the form. -->
      <fieldset class="m-0 grid min-w-0 gap-3 border-0 p-0" disabled={busy}>
      <h2 class="m-0 text-lg">Hinweise und Aufbewahrung</h2>
      <ToggleRow id="meter-flow" label="Auf Wasser ohne Pause achten" bind:checked={form.flow_alert_enabled} disabled={busy}
        description="Läuft Wasser stundenlang ohne Pause, steht das beim Zähler. Eine Nachricht verschickt thermoctl dazu noch nicht." />
      <div class="grid gap-3 sm:grid-cols-2">
        <label class="grid content-start gap-1"><span>Hinweis nach</span>
          <select class={input} bind:value={form.flow_alert_hours} disabled={!form.flow_alert_enabled}>
            {#each { length: 48 }, i (i)}<option value={i + 1}>{i === 0 ? '1 Stunde' : `${i + 1} Stunden`}</option>{/each}
          </select>
        </label>
        <fieldset class="m-0 grid content-start gap-1 border-0 p-0">
          <legend class="mb-1 p-0">Stichtag für den Jahresstand</legend>
          <div class="grid grid-cols-[1fr_2fr] gap-2">
            <select class={input} aria-label="Stichtag: Tag" bind:value={form.cutoff_day}>
              {#each cutoffDays(form.cutoff_month) as day (day)}<option value={day}>{day}.</option>{/each}
            </select>
            <select class={input} aria-label="Stichtag: Monat" bind:value={form.cutoff_month} onchange={fitDay}>
              {#each MONTHS as month, i (month)}<option value={i + 1}>{month}</option>{/each}
            </select>
          </div>
        </fieldset>
        <label class="grid content-start gap-1"><span>Stundenwerte behalten</span>
          <select class={input} bind:value={form.reading_retention_days}>
            {#each withCurrent([7, 14, 30, 60, 90, 180, 365], data.settings.reading_retention_days) as days (days)}<option value={days}>{retentionLabel(days)}</option>{/each}
          </select>
        </label>
        <label class="grid content-start gap-1"><span>Tageswerte behalten</span>
          <select class={input} bind:value={form.day_retention_days}>
            {#each withCurrent([365, 730, 1095, 1825, 3650], data.settings.day_retention_days) as days (days)}<option value={days}>{retentionLabel(days)}</option>{/each}
          </select>
        </label>
      </div>
      <p class="m-0 text-sm text-muted-foreground">
        Kürzere Zeiten löschen ältere Werte beim nächsten Aufräumen. Monatswerte bleiben, bis du den Zähler mit seinen Werten entfernst.
      </p>
      <div><Button class="min-h-11" type="submit" variant={dirty ? 'default' : 'outline'} disabled={busy || !dirty}>Vorgaben speichern</Button></div>
      {@render message('settings')}
      </fieldset>
    </form>
  </div>
{/if}

<Dialog.Root open={dialog !== null} onOpenChange={(o) => { if (!o) dialog = null; }}>
  <Dialog.Content class="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-md">
    {#if dialog}
      <form class="grid gap-4" onsubmit={submit}>
        <Dialog.Header>
          <Dialog.Title>
            {#if dialog.type === 'adopt'}Zähler übernehmen
            {:else if dialog.type === 'rename'}Umbenennen
            {:else if dialog.type === 'replace'}Zähler wurde getauscht
            {:else if dialog.point.removed}Werte von „{dialog.point.name}“ löschen?
            {:else}„{dialog.point.name}“ entfernen?{/if}
          </Dialog.Title>
          <Dialog.Description>
            {#if dialog.type === 'adopt'}{kindLabel(dialog.found.kind)}, Zählernummer {dialog.found.meter_number}
            {:else if dialog.type === 'rename'}So heißt der Zähler überall in thermoctl.
            {:else if dialog.type === 'replace'}{dialog.point.name}: Der Verbrauch läuft ohne Sprung weiter. Die alten Werte bleiben.
            {:else if dialog.point.removed}Alle gespeicherten Werte werden gelöscht. Das lässt sich nicht rückgängig machen.
            {:else}thermoctl nimmt von diesem Zähler nichts mehr an.{/if}
          </Dialog.Description>
        </Dialog.Header>

        {#if dialog.type === 'adopt'}
          <label class="grid gap-1"><span>Name</span><input class={input} bind:value={dialog.name} required maxlength="128" /></label>
          <label class="grid gap-1"><span>Raum</span><select class={input} bind:value={dialog.zone}>{@render zoneOptions()}</select></label>
          <label class="grid gap-1"><span>Anfangsstand (m³), falls abweichend</span>
            <input class={input} bind:value={dialog.start} inputmode="decimal" aria-describedby="meter-start-hint" />
            <span id="meter-start-hint" class="text-xs text-muted-foreground">Leer lassen: Gezählt wird ab dem Stand, den der Zähler jetzt meldet.</span>
          </label>
        {:else if dialog.type === 'rename'}
          <label class="grid gap-1"><span>Name</span><input class={input} bind:value={dialog.name} required maxlength="128" /></label>
        {:else if dialog.type === 'replace'}
          {#if candidates(dialog.point).length}
            <label class="grid gap-1"><span>Getauscht am</span><input class={input} type="date" bind:value={dialog.day} max={data?.today} required /></label>
            <label class="grid gap-1"><span>Letzter Stand alter Zähler (m³)</span><input class={input} bind:value={dialog.end} inputmode="decimal" required /></label>
            <label class="grid gap-1"><span>Neuer Zähler</span>
              <select class={input} bind:value={dialog.found} required>
                <option value="" disabled>Bitte wählen</option>
                {#each candidates(dialog.point) as c (c.id)}<option value={c.id}>{kindLabel(c.kind)}, {c.meter_number}</option>{/each}
              </select>
            </label>
            <label class="grid gap-1"><span>Erster Stand neuer Zähler (m³)</span>
              <input class={input} bind:value={dialog.start} inputmode="decimal" aria-describedby="meter-new-hint" />
              <span id="meter-new-hint" class="text-xs text-muted-foreground">Leer lassen: der Stand, den er jetzt meldet.</span>
            </label>
          {:else}
            <Notice tone="warn">
              Der neue Zähler wurde noch nicht gefunden. Markiere ihn am Empfänger als eigenen und trag seinen Schlüssel dort ein. Sobald er hier erscheint, kannst du den Tausch speichern.
            </Notice>
          {/if}
        {:else if !dialog.point.removed}
          <fieldset class="m-0 grid gap-2 border-0 p-0">
            <legend class="sr-only">Was passiert mit den Werten?</legend>
            <label class="flex min-h-11 items-center gap-3"><input class="size-5 shrink-0" type="radio" name="keep" value={true} bind:group={dialog.keep} /> Werte behalten</label>
            <label class="flex min-h-11 items-center gap-3"><input class="size-5 shrink-0" type="radio" name="keep" value={false} bind:group={dialog.keep} /> Werte mitlöschen, nicht rückgängig zu machen</label>
          </fieldset>
        {/if}

        {@render message('dialog')}
        <Dialog.Footer>
          <Button class="min-h-11" variant="outline" onclick={() => (dialog = null)}>Abbrechen</Button>
          {#if dialog.type === 'adopt'}<Button class="min-h-11" type="submit" disabled={busy}>Übernehmen</Button>
          {:else if dialog.type === 'rename'}<Button class="min-h-11" type="submit" disabled={busy}>Speichern</Button>
          {:else if dialog.type === 'replace'}<Button class="min-h-11" type="submit" disabled={busy || !candidates(dialog.point).length}>Tausch speichern</Button>
          {:else}<Button class="min-h-11" type="submit" variant="destructive" disabled={busy}>{dialog.keep ? 'Entfernen' : 'Endgültig löschen'}</Button>{/if}
        </Dialog.Footer>
      </form>
    {/if}
  </Dialog.Content>
</Dialog.Root>
