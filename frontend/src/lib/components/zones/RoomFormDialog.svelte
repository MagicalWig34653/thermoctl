<script lang="ts">
  import { untrack } from 'svelte';
  import { useApp } from '$lib/context';
  import { Button } from '$lib/components/ui/button';
  import * as Dialog from '$lib/components/ui/dialog';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import { toFailure, type Failure } from '$lib/rooms/logic';
  import { createZonesClient } from '$lib/zones/client';
  import { ROOM_NAME_EXAMPLE, createBody, patchOf, roomNameHint, valuesOf, validateRoomValues } from '$lib/zones/logic';
  import type { RoomForm, RoomFormOptions, RoomPatch, RoomValues } from '$lib/zones/types';

  // Raum anlegen (`zoneId` null) oder bearbeiten. Die Auswahllisten und die aktuellen Werte
  // kommen beim Öffnen vom Server; gespeichert wird genau einmal je Klick, nie automatisch
  // wiederholt. Bei Fehlern bleibt die Eingabe stehen -- außer der Ausgang ist unklar und der
  // Aufrufer konnte neu lesen: dann schließt der Dialog und zeigt den Blick auf den Stand frei.
  let {
    open = $bindable(false),
    zoneId,
    ondone,
    onunclear,
  }: {
    open: boolean;
    zoneId: number | null;
    ondone: (room: RoomForm, created: boolean) => void;
    /** Liest den Stand neu; `true`, wenn das gelang und die Seite den Hinweis dazu zeigt. */
    onunclear: (name: string, created: boolean) => Promise<boolean>;
  } = $props();

  const { api } = useApp();
  const client = createZonesClient(api);

  let options = $state<RoomFormOptions | null>(null);
  let loading = $state(false);
  let loadFailure = $state<Failure | null>(null);
  let values = $state<RoomValues>({ name: '', display_name: '', operating_mode: '', sort_order: '0' });
  let busy = $state(false);
  let failure = $state<Failure | null>(null);
  let problem = $state<{ field: string; message: string } | null>(null);
  let generation = 0;
  /** Unklarer Ausgang, zu dem die Seite noch nicht neu lesen konnte. */
  let pending: { name: string; created: boolean } | null = null;
  /** Felder aus Versuchen mit unklarem Ausgang (siehe `patchOf`). */
  let doubtful = new Set<keyof RoomPatch>();

  async function load() {
    const mine = ++generation;
    loading = true;
    loadFailure = null;
    options = null;
    failure = null;
    problem = null;
    pending = null;
    doubtful = new Set();
    try {
      const result = await client.form(zoneId ?? undefined);
      if (mine !== generation) return;
      options = result;
      values = valuesOf(result.room, result.operating_modes[0]?.code ?? '');
    } catch (error) {
      if (mine !== generation) return;
      loadFailure = toFailure(error, 'read');
    } finally {
      if (mine === generation) loading = false;
    }
  }

  $effect(() => {
    // Nur ans Öffnen gebunden: liest die Seite dahinter neu, darf das die Eingabe nicht verwerfen.
    if (open) untrack(() => void load());
    else {
      generation += 1;
      // Blieb der Dialog nach unklarem Ausgang offen (Lesen gestört), beim Schließen erneut lesen.
      if (pending) {
        const { name, created } = pending;
        pending = null;
        untrack(() => void onunclear(name, created));
      }
    }
  });

  const creating = $derived(zoneId === null);
  const field = (name: string) => (problem?.field === name ? problem : failure?.field === name ? failure : null);
  const invalid = (name: string) => field(name) !== null;
  const message = (name: string) => problem?.field === name ? problem.message : failure?.field === name ? failure.message : '';
  const inputClass = 'h-10 w-full rounded-lg border bg-background px-3 text-sm aria-[invalid=true]:border-destructive';

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    if (busy || !options) return;
    failure = null;
    problem = validateRoomValues(values, options, creating);
    if (problem) return;
    let patch = null;
    if (!creating && options.room) {
      patch = patchOf(values, options.room, doubtful);
      if (Object.keys(patch).length === 0) {
        open = false;
        return;
      }
    }
    busy = true;
    const mine = generation;
    const name = options.room?.display_name ?? values.display_name.trim();
    const created = creating;
    try {
      const room = created
        ? await client.create(createBody(values))
        : await client.save(zoneId as number, patch ?? {});
      // Kommt die Antwort erst, nachdem der Dialog zu war, bleibt ein neuer Dialog unberührt.
      if (mine === generation) open = false;
      ondone(room, created);
    } catch (error) {
      const result = toFailure(error);
      if (mine === generation) {
        failure = result;
        if (result.unclear) {
          pending = { name, created };
          for (const key of Object.keys(patch ?? {})) doubtful.add(key as keyof RoomPatch);
        }
      }
      if (result.unclear && (await onunclear(name, created)) && mine === generation) {
        pending = null;
        open = false;
      }
    } finally {
      busy = false;
    }
  }

  // Der Fokus gehört in das erste Feld, nicht auf das Schließen-Kreuz (der Dialog setzt ihn beim
  // Öffnen selbst, das Formular erscheint aber erst nach dem Laden der Optionen).
  function focusOnOpen(node: HTMLInputElement) {
    const timer = setTimeout(() => node.focus(), 0);
    return () => clearTimeout(timer);
  }
  // Fehler ohne Feld (Berechtigung, Sitzung, Netzwerk) stehen über den Tasten.
  const generalFailure = $derived(failure && !(creating ? ['display_name', 'operating_mode', 'sort_order'] : ['name', 'display_name', 'operating_mode', 'sort_order']).includes(failure.field ?? '') ? failure : null);
</script>

<Dialog.Root bind:open>
  <Dialog.Content class="sm:max-w-md">
    <Dialog.Header>
      <Dialog.Title>{creating ? 'Raum anlegen' : 'Raum bearbeiten'}</Dialog.Title>
      <Dialog.Description>
        {creating
          ? 'Der Anzeigename erscheint in der Oberfläche.'
          : 'Änderungen gelten sofort für den ganzen Raum.'}
      </Dialog.Description>
    </Dialog.Header>

    {#if loading}
      <p class="m-0 text-muted-foreground" role="status" data-loading>Wird geladen …</p>
    {:else if loadFailure}
      <Notice tone="error">{loadFailure.message}</Notice>
      <Dialog.Footer>
        <Button variant="outline" onclick={() => (open = false)}>Schließen</Button>
        {#if loadFailure.kind !== 'forbidden' && loadFailure.kind !== 'not_found'}
          <Button onclick={load}>Erneut versuchen</Button>
        {/if}
      </Dialog.Footer>
    {:else if options}
      <form class="grid gap-3" onsubmit={submit} novalidate>
        <div>
          <label class="mb-1 block text-sm font-medium" for="rf-display">Anzeigename</label>
          <input id="rf-display" {@attach focusOnOpen} class={inputClass} bind:value={values.display_name} autocomplete="off" aria-invalid={invalid('display_name')} aria-describedby={invalid('display_name') ? 'rf-display-msg' : undefined} />
          {#if invalid('display_name')}<p id="rf-display-msg" class="mt-1 mb-0 text-sm text-destructive">{message('display_name')}</p>{/if}
        </div>
        {#if !creating}
          <div>
            <label class="mb-1 block text-sm font-medium" for="rf-name">Technischer Name</label>
            <input id="rf-name" class={inputClass} bind:value={values.name} autocomplete="off" maxlength={options.name_limit + 20} aria-invalid={invalid('name')} aria-describedby="rf-name-hint{invalid('name') ? ' rf-name-msg' : ''}" />
            <p id="rf-name-hint" class="mt-1 mb-0 text-xs text-muted-foreground">{roomNameHint(options.name_limit)}</p>
            {#if invalid('name')}<p id="rf-name-msg" class="mt-1 mb-0 text-sm text-destructive">{message('name')}</p>{/if}
          </div>
        {/if}
        <div>
          <label class="mb-1 block text-sm font-medium" for="rf-mode">Betriebsart</label>
          <select id="rf-mode" class={inputClass} bind:value={values.operating_mode} aria-invalid={invalid('operating_mode')} aria-describedby={invalid('operating_mode') ? 'rf-mode-msg' : undefined}>
            {#each options.operating_modes as kind (kind.code)}
              <option value={kind.code}>{kind.label}</option>
            {/each}
          </select>
          {#if invalid('operating_mode')}<p id="rf-mode-msg" class="mt-1 mb-0 text-sm text-destructive">{message('operating_mode')}</p>{/if}
        </div>
        <div>
          <label class="mb-1 block text-sm font-medium" for="rf-order">Sortierung</label>
          <input id="rf-order" class={inputClass} inputmode="numeric" bind:value={values.sort_order} autocomplete="off" aria-invalid={invalid('sort_order')} aria-describedby="rf-order-hint{invalid('sort_order') ? ' rf-order-msg' : ''}" />
          <p id="rf-order-hint" class="mt-1 mb-0 text-xs text-muted-foreground">Kleinere Zahlen stehen weiter oben.</p>
          {#if invalid('sort_order')}<p id="rf-order-msg" class="mt-1 mb-0 text-sm text-destructive">{message('sort_order')}</p>{/if}
        </div>
        {#if generalFailure}<Notice tone="error">{generalFailure.message}</Notice>{/if}
        <Dialog.Footer>
          <Button type="button" variant="outline" onclick={() => (open = false)}>Abbrechen</Button>
          <Button type="submit" disabled={busy}>{busy ? 'Wird gespeichert …' : creating ? 'Raum anlegen' : 'Speichern'}</Button>
        </Dialog.Footer>
      </form>
    {/if}
  </Dialog.Content>
</Dialog.Root>
