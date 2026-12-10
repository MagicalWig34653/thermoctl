<script lang="ts">
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { Button } from '$lib/components/ui/button';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import { createDevicesClient } from '$lib/devices/client';
  import { deviceFailure, failureText } from '$lib/devices/errors';
  import { toFailure } from '$lib/rooms/logic';
  import { bindableControllers, buttonBody, draftChanged, draftKey, draftOf, type ButtonDraft } from '$lib/devices/buttons';
  import type { ZoneDevices } from '$lib/devices/types';
  import { addableSources, NO_SOURCE_TEXT, removeStep, SOURCES_HINT, sourcesTitle } from '$lib/devices/sources';

  let { zoneId }: { zoneId: number } = $props();
  const { api } = useApp();
  const client = createDevicesClient(api);

  let data = $state<ZoneDevices | null>(null);
  let loadError = $state<string | null>(null);
  let busy = $state(false);
  let notice = $state<{ tone: 'error' | 'success' | 'warn'; text: string } | null>(null);
  let generation = 0;
  let sourceDevice = $state('');
  let confirmRemove = $state<number | null>(null);

  async function load() {
    const mine = ++generation;
    try {
      const value = await client.zoneDevices(zoneId);
      if (mine !== generation) return;
      data = value;
      loadError = null;
    } catch (error) {
      if (mine !== generation) return;
      loadError = toFailure(error, 'read').message;
    }
  }
  onMount(() => {
    void load();
    return () => (generation += 1);
  });

  // Ein Schreibaufruf läuft einmal; nach einem Fehler wird nur gelesen, nie erneut geschrieben.
  async function run(action: () => Promise<ZoneDevices>, ok: string): Promise<boolean> {
    if (busy) return false;
    busy = true;
    notice = null;
    buttonKey = nextButton;
    nextButton = null;
    try {
      generation += 1;
      data = await action();
      sourceDevice = '';
      notice = { tone: 'success', text: ok };
      return true;
    } catch (error) {
      const f = deviceFailure(error);
      notice = { tone: f.isConflict ? 'warn' : 'error', text: failureText(f) };
      if (f.reload) await load();
      return false;
    } finally {
      busy = false;
    }
  }

  // -- Formulare ---------------------------------------------------------------------------
  let addDevice = $state('');
  let addRole = $state('');
  let swapOld = $state('');
  let swapNew = $state('');
  let confirmSwap = $state(false);
  let confirmDetach = $state<number | null>(null);
  let modeDraft = $state<Record<number, string>>({});

  const grouped = $derived.by(() => {
    const out = new Map<string, NonNullable<typeof data>['assignments']>();
    for (const a of data?.assignments ?? []) out.set(a.role.label, [...(out.get(a.role.label) ?? []), a]);
    return [...out];
  });
  const assignedDevices = $derived.by(() => {
    const seen = new Map<number, string>();
    for (const a of data?.assignments ?? []) seen.set(a.device.id, a.device.name);
    return [...seen];
  });
  const modeInfo = (code: string) => data?.thermostat_modes.find((m) => m.code === code);
  const needs = (role: string) => data?.required_capabilities[role]?.join(', ') ?? '';

  async function add(e: SubmitEvent) {
    e.preventDefault();
    if (await run(() => client.assign(zoneId, Number(addDevice), addRole), 'Gerät zugeordnet.')) {
      addDevice = '';
    }
  }
  async function addSource(e: SubmitEvent) {
    e.preventDefault();
    if (!sourceDevice) return;
    await run(() => client.addSource(zoneId, Number(sourceDevice)), 'Messquelle hinzugefügt.');
  }
  async function removeSource(id: number) {
    if (removeStep(confirmRemove, id) === 'confirm') {
      confirmRemove = id;
      return;
    }
    confirmRemove = null;
    await run(() => client.removeSource(zoneId, id), 'Messquelle gelöst.');
  }
  async function detach(id: number) {
    if (confirmDetach !== id) {
      confirmDetach = id;
      return;
    }
    confirmDetach = null;
    await run(() => client.detach(zoneId, id), 'Zuordnung gelöst. Ein Aktor behält seinen letzten Zustand.');
  }
  async function swap(e: SubmitEvent) {
    e.preventDefault();
    if (!confirmSwap) {
      confirmSwap = true;
      return;
    }
    confirmSwap = false;
    if (await run(() => client.swap(zoneId, Number(swapOld), Number(swapNew)), 'Gerät ausgetauscht. Alle Rollen wurden übernommen.')) {
      swapOld = '';
      swapNew = '';
    }
  }
  // Tastenzuordnung: Entwürfe je Gerät und Taste; Eingegebenes bleibt nach dem Neulesen erhalten.
  let buttonDrafts = $state<Record<string, ButtonDraft>>({});
  let buttonKey = $state<string | null>(null);
  let nextButton: string | null = null;
  const draft = (deviceId: number, action: string, stored: ButtonDraft): ButtonDraft => buttonDrafts[draftKey(deviceId, action)] ?? stored;
  function edit(deviceId: number, action: string, stored: ButtonDraft, patch: Partial<ButtonDraft>) {
    buttonDrafts[draftKey(deviceId, action)] = { ...draft(deviceId, action, stored), ...patch };
  }
  async function saveButton(deviceId: number, action: string, value: ButtonDraft) {
    const key = draftKey(deviceId, action);
    nextButton = key;
    if (await run(() => client.zoneButton(zoneId, buttonBody(deviceId, action, value)), 'Tastenbelegung übernommen.')) delete buttonDrafts[key];
  }
  async function applyMode(id: number) {
    const mode = modeDraft[id];
    if (!mode) return;
    if (await run(() => client.regulation(zoneId, id, mode), 'Betriebsart gesetzt.')) delete modeDraft[id];
  }
</script>

<section aria-labelledby="zone-title" class="grid gap-4" data-testid="zone-assignment">
  {#if loadError && !data}
    <ErrorState message={loadError} onretry={() => { loadError = null; void load(); }} />
  {:else if !data}
    <p class="text-muted-foreground" role="status" data-loading>Wird geladen …</p>
  {:else}
    <div>
      <h2 id="zone-title" class="m-0">{data.zone.name}</h2>
      {#if !data.may_edit}<p class="m-0 text-sm text-muted-foreground">Nur Ansicht: Für das Ändern fehlt die Berechtigung.</p>{/if}
    </div>
    {#if notice && buttonKey === null}<Notice tone={notice.tone}>{notice.text}</Notice>{/if}
    {#if loadError}<Notice tone="error">{loadError}</Notice>{/if}
    {#if data.picture.defects.length}
      <Notice tone="warn">
        <ul class="m-0 list-none p-0">{#each data.picture.defects as d, i (i)}<li>{d}</li>{/each}</ul>
      </Notice>
    {/if}

    <div class="rounded-xl border bg-card p-4">
      <h3 class="m-0 text-base">{sourcesTitle(data.temperature_sources.length)}</h3>
      <p class="m-0 text-sm text-muted-foreground">{SOURCES_HINT}</p>
      {#if data.temperature_sources.length}
        <ul class="mt-2 grid list-none gap-2 p-0" data-testid="sources">
          {#each data.temperature_sources as s (s.id)}
            <li class="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3" data-testid="source">
              <span class="min-w-0 break-words font-medium">{s.name}</span>
              {#if data.may_edit}
                <Button variant={confirmRemove === s.id ? 'destructive' : 'outline'} size="sm" disabled={busy} onclick={() => removeSource(s.id)}>
                  {confirmRemove === s.id ? 'Wirklich lösen' : 'Lösen'}
                </Button>
              {/if}
            </li>
          {/each}
        </ul>
      {:else}
        <p class="mt-2" data-testid="source">{NO_SOURCE_TEXT}</p>
      {/if}
      {#if data.may_edit}
        <form class="mt-3 flex flex-wrap items-end gap-2" onsubmit={addSource}>
          <label class="grid gap-1 text-sm"><span>Fühler hinzufügen</span>
            <select class="h-11 min-w-48 rounded-lg border bg-background px-3" bind:value={sourceDevice}>
              <option value="">Bitte wählen</option>
              {#each addableSources(data) as d (d.id)}<option value={String(d.id)}>{d.name}</option>{/each}
            </select></label>
          <Button type="submit" variant="outline" disabled={busy || !sourceDevice}>Hinzufügen</Button>
        </form>
      {/if}
    </div>

    <div class="rounded-xl border bg-card p-4">
      <h3 class="m-0 text-base">Zugeordnete Geräte</h3>
      <p class="m-0 text-sm text-muted-foreground">Mehrere Fühler und Fensterkontakte je Raum sind möglich; ein Aktor gehört nur zu einem Raum.</p>
      {#if !grouped.length}
        <p class="mt-2 text-muted-foreground">Diesem Raum ist noch kein Gerät zugeordnet.</p>
      {/if}
      {#each grouped as [role, rows] (role)}
        <h4 class="mb-1 mt-3 text-sm font-semibold">{role}{rows.length > 1 ? ` (${rows.length})` : ''}</h4>
        <ul class="m-0 grid list-none gap-2 p-0">
          {#each rows as a (a.id)}
            <li class="grid gap-2 rounded-lg border p-3" data-testid="assignment">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <span class="min-w-0 break-words font-medium">{a.device.name}</span>
                {#if data.may_edit}
                  <Button variant={confirmDetach === a.id ? 'destructive' : 'outline'} size="sm" disabled={busy} onclick={() => detach(a.id)}>
                    {confirmDetach === a.id ? 'Wirklich lösen' : 'Lösen'}
                  </Button>
                {/if}
              </div>
              {#if a.is_thermostat}
                <div class="grid gap-2">
                  <div class="text-sm">Betriebsart: <strong data-testid="mode-label">{a.thermostat_mode_label ?? a.thermostat_mode ?? 'unbekannt'}</strong></div>
                  {#if data.may_edit}
                    {@const draft = modeDraft[a.id] ?? a.thermostat_mode ?? ''}
                    <div class="flex flex-wrap items-end gap-2">
                      <label class="grid gap-1 text-sm"><span>Betriebsart ändern</span>
                        <select class="h-11 rounded-lg border bg-background px-3" value={draft} onchange={(e) => (modeDraft[a.id] = e.currentTarget.value)}>
                          {#each data.thermostat_modes as m (m.code)}<option value={m.code}>{m.label}</option>{/each}
                        </select></label>
                      <Button variant="outline" disabled={busy || draft === a.thermostat_mode} onclick={() => applyMode(a.id)}>Übernehmen</Button>
                    </div>
                    {#if modeInfo(draft)}
                      <p class="m-0 text-sm text-muted-foreground">{modeInfo(draft)?.description}</p>
                    {/if}
                    {#if draft === 'reading_only' && a.thermostat_mode !== 'reading_only'}
                      <Notice tone="warn">Zurückstufen auf „nur lesen“: Der Sollwert am Gerät bleibt stehen und wird von thermoctl nicht mehr angefasst.</Notice>
                    {/if}
                  {/if}
                </div>
              {/if}
            </li>
          {/each}
        </ul>
      {/each}
    </div>

    {#if data.may_edit && bindableControllers(data).length}
      <div class="rounded-xl border bg-card p-4" data-testid="zone-buttons">
        <h3 class="m-0 text-base">Tastenzuordnung</h3>
        <p class="m-0 text-sm text-muted-foreground">Was eine Taste der Bediengeräte dieses Raums auslöst. Die Belegung gilt für das Gerät in allen seinen Räumen. Zu sehen sind Tasten, die schon einmal gedrückt wurden.</p>
        {#each bindableControllers(data) as c (c.device.id)}
          <h4 class="mb-1 mt-3 text-sm font-semibold">{c.device.name}</h4>
          <ul class="m-0 grid list-none gap-2 p-0">
            {#each c.bindings as b (b.action)}
              {@const stored = draftOf(b)}
              {@const v = draft(c.device.id, b.action, stored)}
              <li class="grid gap-2 rounded-lg border p-3" data-testid="zone-binding">
                <div class="font-medium">Taste {b.action}</div>
                <div class="grid gap-2 sm:grid-cols-[1fr_8rem_auto] sm:items-end">
                  <label class="grid gap-1 text-sm"><span>Aktion</span>
                    <select class="h-11 min-w-0 rounded-lg border bg-background px-3" value={v.command} onchange={(e) => edit(c.device.id, b.action, stored, { command: e.currentTarget.value })}>
                      <option value="">— nichts —</option>
                      {#each data.commands as cmd (cmd.id)}<option value={cmd.code}>{cmd.label}</option>{/each}
                    </select></label>
                  <label class="grid gap-1 text-sm"><span>Schrittweite (K)</span>
                    <input class="h-11 min-w-0 rounded-lg border bg-background px-3" inputmode="decimal" placeholder="0,5" value={v.step} oninput={(e) => edit(c.device.id, b.action, stored, { step: e.currentTarget.value })} /></label>
                  <Button variant="outline" disabled={busy || !draftChanged(b, v)} onclick={() => saveButton(c.device.id, b.action, v)}>Übernehmen</Button>
                </div>
                {#if buttonKey === draftKey(c.device.id, b.action) && notice}<Notice tone={notice.tone}>{notice.text}</Notice>{/if}
              </li>
            {/each}
          </ul>
        {/each}
      </div>
    {/if}

    {#if data.may_edit}
      <form class="grid gap-3 rounded-xl border bg-card p-4" onsubmit={add}>
        <h3 class="m-0 text-base">Gerät zuordnen</h3>
        <div class="grid gap-3 sm:grid-cols-2">
          <label class="grid gap-1 text-sm"><span>Gerät</span>
            <select class="h-11 rounded-lg border bg-background px-3" bind:value={addDevice} required>
              <option value="">Bitte wählen</option>
              {#each data.devices as d (d.id)}<option value={String(d.id)}>{d.name}</option>{/each}
            </select></label>
          <label class="grid gap-1 text-sm"><span>Rolle</span>
            <select class="h-11 rounded-lg border bg-background px-3" bind:value={addRole} required>
              <option value="">Bitte wählen</option>
              {#each data.roles as r (r.id)}<option value={r.code}>{r.label}{needs(r.code) ? ` (braucht: ${needs(r.code)})` : ''}</option>{/each}
            </select></label>
        </div>
        <div><Button type="submit" disabled={busy || !addDevice || !addRole}>Zuordnen</Button></div>
      </form>

      {#if assignedDevices.length}
        <form class="grid gap-3 rounded-xl border bg-card p-4" onsubmit={swap}>
          <h3 class="m-0 text-base">Gerät austauschen</h3>
          <p class="m-0 text-sm text-muted-foreground">Das neue Gerät übernimmt alle Rollen des alten in diesem Raum.</p>
          <div class="grid gap-3 sm:grid-cols-2">
            <label class="grid gap-1 text-sm"><span>Altes Gerät</span>
              <select class="h-11 rounded-lg border bg-background px-3" bind:value={swapOld} onchange={() => (confirmSwap = false)} required>
                <option value="">Bitte wählen</option>
                {#each assignedDevices as [id, name] (id)}<option value={String(id)}>{name}</option>{/each}
              </select></label>
            <label class="grid gap-1 text-sm"><span>Neues Gerät</span>
              <select class="h-11 rounded-lg border bg-background px-3" bind:value={swapNew} onchange={() => (confirmSwap = false)} required>
                <option value="">Bitte wählen</option>
                {#each data.devices.filter((d) => String(d.id) !== swapOld) as d (d.id)}<option value={String(d.id)}>{d.name}</option>{/each}
              </select></label>
          </div>
          {#if confirmSwap}<Notice tone="warn">Der Austausch ändert die Regelung dieses Raums. Zum Bestätigen noch einmal wählen.</Notice>{/if}
          <div><Button type="submit" variant={confirmSwap ? 'destructive' : 'default'} disabled={busy || !swapOld || !swapNew}>{confirmSwap ? 'Wirklich austauschen' : 'Austauschen'}</Button></div>
        </form>
      {/if}
    {/if}
  {/if}
</section>
