<script lang="ts">
  import { hold } from '$lib/unsaved';
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { appHref } from '$lib/paths';
  import { Button } from '$lib/components/ui/button';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import { createDevicesClient } from '$lib/devices/client';
  import { deviceFailure, failureText } from '$lib/devices/errors';
  import { toFailure } from '$lib/rooms/logic';
  import type { Controller, ControllerChannel, Controllers } from '$lib/devices/types';
  import { lastValueLine } from '$lib/devices/last-value';
  import {
    NOT_ASSIGNED,
    READ_KINDS,
    canSaveChannel,
    channelDraft,
    channelPayload,
    draftChanged,
    fixedInput,
    fixedValueMissing,
    noteBeyondStatus,
    rangeLine,
    readSave,
    sourceFields,
    staleKindHint,
    writeKindOptions,
    type ChannelDraft,
    type FixedInput,
  } from '$lib/devices/channel-draft';
  import ConfirmDialog from '$lib/components/access/ConfirmDialog.svelte';
  import { formatInstant } from '$lib/rooms/logic';

  const { api, prefix } = useApp();
  const client = createDevicesClient(api);

  let data = $state<Controllers | null>(null);
  let loadError = $state<string | null>(null);
  let busy = $state(false);
  let notice = $state<{ tone: 'error' | 'success' | 'warn'; text: string; where: string } | null>(null);
  let generation = 0;

  async function load() {
    const mine = ++generation;
    try {
      const value = await client.controllers();
      if (mine !== generation) return;
      seed(value);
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

  // `forget`: Entwurf, der aus dem neuen Serverstand neu entsteht (sonst gälte „1“ ≠ „1.00“
  // bzw. stünde die entfernte Belegung weiter im Formular).
  async function run(where: string, action: () => Promise<Controllers>, ok: string, forget?: string) {
    if (busy) return;
    busy = true;
    notice = null;
    try {
      generation += 1;
      const next = await action();
      // Ohne `await` dazwischen: Die Seite zeichnet nie ein Feld ohne Entwurf.
      if (forget) {
        delete drafts[forget];
        delete buttons[forget];
      }
      seed(next);
      data = next;
      notice = { tone: 'success', text: ok, where };
    } catch (error) {
      const f = deviceFailure(error);
      notice = { tone: f.isConflict ? 'warn' : 'error', text: failureText(f), where };
      if (f.reload) await load();
    } finally {
      busy = false;
    }
  }

  // -- Kanäle ------------------------------------------------------------------------------
  let buttons = $state<Record<string, { command: string; step: string }>>({});
  const bkey = (d: Controller, action: string) => `${d.id}|${action}`;
  let drafts = $state<Record<string, ChannelDraft>>({});
  const key = (d: Controller, prop: string, dir: string) => `${d.id}|${prop}|${dir}`;

  function channelOf(d: Controller, prop: string, dir: string): ControllerChannel | undefined {
    return d.channels.find((c) => c.property_name === prop && c.direction === dir);
  }
  // Entwürfe werden nach jedem Laden angelegt, nie beim Zeichnen (dort wäre das Schreiben in
  // den Zustand verboten). Bereits Eingegebenes bleibt erhalten.
  function seed(value: Controllers) {
    for (const d of value.controllers) {
      for (const p of d.properties) {
        for (const dir of ['read', 'write'] as const) {
          const k = key(d, p.name, dir);
          if (drafts[k]) continue;
          drafts[k] = channelDraft(channelOf(d, p.name, dir), dir);
        }
      }
      for (const b of d.bindings) {
        const k = bkey(d, b.action);
        if (!buttons[k]) buttons[k] = { command: b.command_code ?? '', step: b.step_text ?? '' };
      }
    }
  }
  const draftOf = (d: Controller, prop: string, dir: string): ChannelDraft => drafts[key(d, prop, dir)];
  const kindLabel = (code: string) => data?.kinds.find((k) => k.code === code)?.label ?? code;
  // B3: a choice that differs from what is stored holds the page.
  const channelsDirty = $derived(
    !!data?.controllers.some((d) =>
      d.manageable && d.properties.some((p) =>
        (['read', 'write'] as const).some((dir) => {
          const v = drafts[key(d, p.name, dir)];
          return v !== undefined && draftChanged(v, channelOf(d, p.name, dir), dir);
        }),
      ),
    ),
  );
  // B3: the same for a key assignment that is typed but not yet applied.
  const buttonsDirty = $derived(
    !!data?.controllers.some((d) =>
      d.manageable && d.bindings.some((b) => {
        const v = buttons[bkey(d, b.action)];
        return v !== undefined && (v.command !== (b.command_code ?? '') || v.step !== (b.step_text ?? ''));
      }),
    ),
  );
  $effect(() => (channelsDirty || buttonsDirty ? hold() : undefined));
  const manageableZones = $derived(data?.zones.filter((z) => z.manageable) ?? []);

  function saveChannel(d: Controller, prop: string, dir: 'read' | 'write', fixed: FixedInput = 'both') {
    const v = draftOf(d, prop, dir);
    return run(
      key(d, prop, dir),
      () =>
        client.channel({ device_id: d.id, property_name: prop, direction: dir, ...channelPayload(v, dir, fixed) }),
      'Gespeichert.',
      key(d, prop, dir),
    );
  }

  // Entfernen fragt nach wie die übrigen Löschaktionen der App.
  let removal = $state<{ where: string; id: number; title: string; text: string } | null>(null);
  let removalOpen = $state(false);
  function askRemoval(where: string, id: number, device: string, kind: string, dir: string, blocked = true) {
    removal = {
      where,
      id,
      title: `Kanal an „${device}“ entfernen?`,
      text:
        dir === 'read'
          ? `thermoctl übernimmt „${kindLabel(kind)}“ dann nicht mehr von diesem Gerät, auch wenn es den Wert wieder meldet. Das lässt sich nicht rückgängig machen.`
          : `Die gespeicherte Belegung „${kindLabel(kind)}“ wird gelöscht. Das lässt sich nicht rückgängig machen${blocked ? '; eine gesperrte Belegung kannst du nicht neu anlegen' : ''}.`,
    };
    removalOpen = true;
  }

  function removeChannel(where: string, id: number) {
    return run(where, () => client.removeChannel(id), 'Kanal entfernt.', where);
  }

  // -- Tasten ------------------------------------------------------------------------------
  const buttonDraft = (d: Controller, action: string) => buttons[bkey(d, action)];
  function saveButton(d: Controller, action: string) {
    const v = buttonDraft(d, action);
    return run(bkey(d, action), () => client.button({ device_id: d.id, action_code: action, command: v.command || null, step_k: v.step.trim() || null }), 'Tastenbelegung übernommen.', bkey(d, action));
  }
  const KELVIN = '1\u00a0K = 1\u00a0°C Unterschied';
  const input = 'h-11 min-w-0 rounded-lg border bg-background px-3';
</script>

<header class="mb-6">
  <h1>Bediengeräte</h1>
  <p class="text-muted-foreground">Je Merkmal: was vom Gerät ankommt und was thermoctl dorthin sendet, dazu die Belegung der Tasten.</p>
  <p class="text-muted-foreground">Soll ein Gerät etwas anzeigen, gib ihm unter <a class="underline" href={appHref(prefix, '/geraete/liste')}>Geräte & Zuordnung</a> die Rolle Bediengerät.</p>
</header>

{#snippet warning(d: Controller, prop: string, dir: 'read' | 'write')}
  {@const c = channelOf(d, prop, dir)}
  {#if c?.note || c?.removable}
    {@const rest = c.note ? noteBeyondStatus(c) : null}
    <div class="grid justify-items-start gap-2" data-testid="channel-note">
      <!-- Den Grund nennt schon die Standzeile darüber: hier nur, was darüber hinausgeht. -->
      {#if rest}<Notice tone="warn">Gespeichert: {kindLabel(c.kind)}. {rest}</Notice>{/if}
      {#if c.removable}
        <Button variant="outline" disabled={busy} onclick={() => askRemoval(key(d, prop, dir), c.id, d.name, c.kind, dir, !!c.note)}>Kanal entfernen</Button>
      {/if}
    </div>
  {/if}
{/snippet}

{#snippet technical(p: { name: string })}
  <details class="text-xs text-muted-foreground">
    <summary class="w-fit cursor-pointer py-3.5">Technische Details</summary>
    <div class="wrap-anywhere" data-testid="raw-name">Feldname am Gerät: {p.name}</div>
  </details>
{/snippet}

{#snippet unsaved(d: Controller, prop: string, dir: 'read' | 'write')}
  {@const c = channelOf(d, prop, dir)}
  {#if draftChanged(draftOf(d, prop, dir), c, dir)}
    <p class="m-0 text-sm font-medium" data-testid="unsaved">Noch nicht gespeichert. Gespeichert ist: {c ? kindLabel(c.kind) : 'Nicht belegt'}.</p>
  {/if}
{/snippet}

{#if loadError && !data}
  <ErrorState message={loadError} onretry={() => { loadError = null; void load(); }} />
{:else if !data}
  <p class="text-muted-foreground" role="status" data-loading>Wird geladen …</p>
{:else}
  {#if loadError}<div class="mb-3"><Notice tone="error">{loadError}</Notice></div>{/if}
  {#if !data.controllers.length}
    <p class="text-muted-foreground">Noch kein Bediengerät ist einem sichtbaren Raum zugeordnet.</p>
  {/if}
  {#if notice?.where === 'orphaned'}<div class="mb-3"><Notice tone={notice.tone}>{notice.text}</Notice></div>{/if}
  {#if data.orphaned.length}
    <section class="mb-6 grid gap-2 rounded-xl border bg-card p-4" aria-labelledby="orphaned-title" data-testid="orphaned">
      <h2 id="orphaned-title" class="m-0">Gespeicherte Kanäle ohne passendes Gerätefeld</h2>
      <p class="m-0 text-sm text-muted-foreground">Noch gespeichert, aber das Gerät ist kein Bediengerät mehr oder meldet das Feld nicht mehr. thermoctl löscht sie nicht von selbst.</p>
      {#each data.orphaned as o (o.id)}
        <div class="grid justify-items-start gap-2 rounded-lg border p-3" data-testid="orphan">
          <div class="min-w-0 font-medium wrap-anywhere">{o.device_name} · {o.field_label}
            <div class="text-sm font-normal text-muted-foreground">{o.direction === 'write' ? 'Hingeschickt' : 'Kommt an'}: {kindLabel(o.kind)}</div>
          </div>
          {@render technical({ name: o.property_name })}
          <Notice tone="warn">{o.note}</Notice>
          {#if o.manageable}
            <Button variant="outline" disabled={busy} onclick={() => askRemoval('orphaned', o.id, o.device_name, o.kind, o.direction)}>Kanal entfernen</Button>
          {:else}
            <p class="m-0 text-sm text-muted-foreground">Nur Ansicht – zum Entfernen fehlt das Recht, Geräte zu verwalten.</p>
          {/if}
        </div>
      {/each}
    </section>
  {/if}
  <div class="grid gap-6">
    {#each data.controllers as d (d.id)}
      <section class="grid gap-4 rounded-xl border bg-card p-4" aria-labelledby={`ctl-${d.id}`} data-testid="controller">
        <div>
          <h2 id={`ctl-${d.id}`} class="m-0">{d.name}</h2>
          <p class="m-0 text-sm text-muted-foreground">Räume: {d.zones.length ? d.zones.map((z) => z.name).join(', ') : '—'}{d.manageable ? '' : ' · nur Ansicht'}</p>
        </div>

        <div data-testid="incoming">
          <h3 class="m-0 text-base">Was ankommt</h3>
          {#each d.properties.filter((p) => p.readable) as p (p.id)}
            {@const v = draftOf(d, p.name, 'read')}
            {@const stored = channelOf(d, p.name, 'read')}
            {@const save = readSave(v, stored)}
            <div class="mt-2 grid gap-2 rounded-lg border p-3" data-testid="channel-read" data-property={p.name}>
              <div class="font-medium wrap-anywhere" data-testid="field-title">{p.label}</div>
              <div class="text-sm" data-testid="last-value"><span class="mr-1 text-muted-foreground">Letzter Wert:</span>{lastValueLine(p, data.timezone)}</div>
              {#if d.manageable}
                <div class="grid gap-2 sm:grid-cols-[1fr_1fr_auto] sm:items-end">
                  <label class="grid gap-1 text-sm"><span>Verwendung</span>
                    <select class={input} bind:value={v.kind}><option value={NOT_ASSIGNED}>Nicht belegt</option>{#each READ_KINDS as k (k)}<option value={k}>{kindLabel(k)}</option>{/each}</select></label>
                  <label class="grid gap-1 text-sm"><span>Raum</span>
                    <select class={input} bind:value={v.zone}><option value="">Bitte wählen</option>{#each manageableZones as z (z.id)}<option value={String(z.id)}>{z.name}</option>{/each}</select></label>
                  <Button variant="outline" disabled={busy || !save.action} onclick={() => {
                    if (save.action === 'save') void saveChannel(d, p.name, 'read');
                    else if (stored) askRemoval(key(d, p.name, 'read'), stored.id, d.name, stored.kind, 'read');
                  }}>Speichern</Button>
                </div>
                {#if save.hint}<p class="m-0 text-sm text-muted-foreground" data-testid="save-hint">{save.hint}</p>{/if}
                {@render unsaved(d, p.name, 'read')}
              {:else}
                <div class="text-sm">{channelOf(d, p.name, 'read') ? kindLabel(channelOf(d, p.name, 'read')!.kind) : 'Nicht belegt'}</div>
              {/if}
              {@render warning(d, p.name, 'read')}
              {@render technical(p)}
              {#if notice?.where === key(d, p.name, 'read')}<Notice tone={notice.tone}>{notice.text}</Notice>{/if}
            </div>
          {:else}
            <p class="m-0 mt-1 text-sm text-muted-foreground">Keine lesbaren Merkmale.</p>
          {/each}
        </div>

        <div>
          <h3 class="m-0 text-base">Was hingeschickt wird</h3>
          {#each d.properties.filter((p) => p.writable) as p (p.id)}
            {@const v = draftOf(d, p.name, 'write')}
            {@const saved = channelOf(d, p.name, 'write')}
            {@const options = writeKindOptions(p, saved)}
            {@const show = sourceFields(v.kind)}
            {@const range = rangeLine(p)}
            {@const stale = staleKindHint(p, saved)}
            {@const fixed = fixedInput(p)}
            <div class="mt-2 grid gap-2 rounded-lg border p-3" data-testid="channel-write" data-property={p.name}>
              <div>
                <!-- Ein Ding, ein Name (wie Gerätekarte und Liste ohne Gerätefeld), der Rohname unter „Technische Details“. -->
                <div class="font-medium wrap-anywhere" data-testid="field-title">{p.label}</div>
                {#if range}<div class="text-xs text-muted-foreground" data-testid="range">erlaubt: {range}{p.unit === 'K' ? ` (${KELVIN})` : ''}</div>{/if}
              </div>
              {#if d.manageable}
                <div class="grid gap-2 sm:grid-cols-2">
                  <label class="grid gap-1 text-sm"><span>Quelle</span>
                    <select class={input} bind:value={v.kind}>{#if !saved}<option value="">Nicht belegt</option>{/if}{#each options as o (o.code)}<option value={o.code} disabled={!o.allowed}>{kindLabel(o.code)}{o.allowed ? '' : ' (nicht mehr erlaubt)'}</option>{/each}</select></label>
                  {#if show.zone}
                    <label class="grid gap-1 text-sm"><span>Raum</span>
                      <select class={input} bind:value={v.zone}><option value="">Bitte wählen</option>{#each manageableZones as z (z.id)}<option value={String(z.id)}>{z.name}</option>{/each}</select></label>
                  {/if}
                  {#if show.source}
                    <label class="grid gap-1 text-sm"><span>Quellgerät</span>
                      <select class={input} bind:value={v.source}><option value="">Bitte wählen</option>{#each data.source_devices as s (s.id)}<option value={String(s.id)}>{s.name}</option>{/each}</select></label>
                  {/if}
                  {#if show.fixed && fixed === 'choice'}
                    <label class="grid gap-1 text-sm"><span>Fester Wert</span>
                      <select class={input} bind:value={v.text}><option value="">Bitte wählen</option>{#each p.values as value (value)}<option {value}>{value}</option>{/each}</select></label>
                  {:else if show.fixed}
                    <div class={fixed === 'both' ? 'grid grid-cols-2 gap-2' : 'grid gap-2'}>
                      {#if fixed !== 'number'}<label class="grid gap-1 text-sm"><span>Fester Text</span><input class={input} bind:value={v.text} /></label>{/if}
                      {#if fixed !== 'text'}<label class="grid gap-1 text-sm"><span>Feste Zahl</span><input class={input} inputmode="decimal" bind:value={v.number} /></label>{/if}
                    </div>
                  {/if}
                </div>
                <!-- Steht der Grund schon im Hinweis am gespeicherten Kanal, nicht zweimal. -->
                {#if p.write_hint && !saved?.note}<p class="m-0 text-sm text-muted-foreground" data-testid="write-hint">{p.write_hint}</p>{/if}
                {#if stale}<p class="m-0 text-sm text-destructive" data-testid="stale-kind">{stale}</p>{/if}
                {@render unsaved(d, p.name, 'write')}
                {@const missing = fixedValueMissing(v, fixed)}
                <!-- Bedienhilfe, kein Fehler: grau. Die eigentliche Sperre bleibt der Server. -->
                {#if missing}<p class="m-0 text-sm text-muted-foreground" data-testid="fixed-missing">{missing}</p>{/if}
                <div><Button variant="outline" disabled={busy || !canSaveChannel(v, 'write', p.write_kinds, fixed) || !draftChanged(v, saved, 'write')} onclick={() => saveChannel(d, p.name, 'write', fixed)}>Speichern</Button></div>
              {:else}
                <div class="text-sm">{saved ? kindLabel(saved.kind) : 'Nicht belegt'}</div>
                {#if p.write_hint}<p class="m-0 text-sm text-muted-foreground" data-testid="write-hint">{p.write_hint}</p>{/if}
              {/if}
              {#if saved?.display_state}<p class="m-0 text-sm text-muted-foreground" data-testid="display-status" data-state={saved.display_state.state}>{saved.display_state.text}</p>{/if}
              {@render warning(d, p.name, 'write')}
              {@render technical(p)}
              {#if notice?.where === key(d, p.name, 'write')}<Notice tone={notice.tone}>{notice.text}</Notice>{/if}
            </div>
          {:else}
            <p class="m-0 mt-1 text-sm text-muted-foreground">Keine beschreibbaren Merkmale.</p>
          {/each}
        </div>

        <div>
          <h3 class="m-0 text-base">Tastenbelegung</h3>
          {#if !d.bindings.length}
            <p class="m-0 mt-1 text-sm text-muted-foreground">Noch keinen Tastendruck empfangen.</p>
          {/if}
          {#each d.bindings as b (b.action)}
            {@const v = buttonDraft(d, b.action)}
            <div class="mt-2 grid gap-2 rounded-lg border p-3" data-testid="binding">
              <div class="font-medium">Taste {b.action}{#if b.last_seen}<span class="text-sm font-normal text-muted-foreground">{' '}· zuletzt {formatInstant(b.last_seen, data.timezone)}</span>{/if}</div>
              {#if d.manageable}
                <div class="grid gap-2 sm:grid-cols-[1fr_8rem_auto] sm:items-end">
                  <label class="grid gap-1 text-sm"><span>Aktion</span>
                    <select class={input} bind:value={v.command}><option value="">— nichts —</option>{#each data.commands as c (c.id)}<option value={c.code}>{c.label}</option>{/each}</select></label>
                  <label class="grid gap-1 text-sm"><span>Schrittweite (K)</span><input class={input} inputmode="decimal" placeholder="0,5" bind:value={v.step} /></label>
                  <Button variant="outline" disabled={busy} onclick={() => saveButton(d, b.action)}>Übernehmen</Button>
                </div>
                <p class="m-0 text-xs text-muted-foreground">{KELVIN}</p>
              {:else}
                <div class="text-sm">{b.command_name ?? 'Nicht belegt'}{b.step_text ? ` · ${b.step_text}\u00a0K` : ''}</div>
                {#if b.step_text}<p class="m-0 text-xs text-muted-foreground">{KELVIN}</p>{/if}
              {/if}
              {#if notice?.where === bkey(d, b.action)}<Notice tone={notice.tone}>{notice.text}</Notice>{/if}
            </div>
          {/each}
        </div>
      </section>
    {/each}
  </div>
{/if}

<ConfirmDialog
  bind:open={removalOpen}
  title={removal?.title ?? ''}
  description={removal?.text ?? ''}
  confirmLabel="Kanal entfernen"
  {busy}
  onconfirm={async () => {
    if (removal) await removeChannel(removal.where, removal.id);
  }}
/>
