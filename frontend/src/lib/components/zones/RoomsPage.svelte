<script lang="ts">
  import { onMount } from 'svelte';
  import { Ellipsis, Pencil, Plus, Trash2, TriangleAlert } from '@lucide/svelte';
  import { DropdownMenu } from 'bits-ui';
  import { useApp } from '$lib/context';
  import { Badge } from '$lib/components/ui/badge';
  import { Button } from '$lib/components/ui/button';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import LoadingState from '$lib/components/states/LoadingState.svelte';
  import { appHref } from '$lib/paths';
  import { formatCelsius } from '$lib/rooms/decimal';
  import { EMPTY_ROOMS, istOf, roomStatus } from '$lib/rooms/logic';
  import { buildVisibleAreas } from '$lib/navigation';
  import { createResource } from '$lib/rooms/resource.svelte';
  import type { Rooms } from '$lib/rooms/types';
  import { roomShortcuts, unconfirmedRoomText } from '$lib/zones/logic';
  import RoomDeleteDialog from './RoomDeleteDialog.svelte';
  import RoomFormDialog from './RoomFormDialog.svelte';

  // Verwaltung der Räume: anlegen, bearbeiten, löschen. Welche Zeile bearbeitbar ist, sagt der
  // Server je Raum (`actions.set_operating_mode` = zone.manage in der Anlagensicht); der Server
  // prüft jeden Aufruf trotzdem erneut. Je Zeile eine sichtbare Hauptaktion (Bearbeiten, ohne
  // Verwaltungsrecht Öffnen), alles Weitere im Menü daneben.
  const { api, prefix, session, router } = useApp();
  const rooms = createResource(() => api.get<Rooms>('/ui-api/rooms'));
  // Anlegen darf nur, wem der Server es in der Anlagensicht erlaubt (`plant.may_create_zone`).
  const canCreate = $derived(rooms.data?.plant?.may_create_zone === true);
  // `?neu=1` (Knopf „Ersten Raum anlegen“ der leeren Anlage) öffnet den Anlegedialog, sobald die
  // Raumliste da ist und das Konto anlegen darf; beim Schließen verschwindet der Parameter wieder.
  let autoOpenPending = new URLSearchParams(router.search).get('neu') === '1';
  onMount(() => rooms.start());
  $effect(() => {
    if (!autoOpenPending || !rooms.data) return;
    autoOpenPending = false;
    if (canCreate) openCreate();
    else dropNewParam();
  });
  $effect(() => {
    if (!formOpen && formWasOpen) dropNewParam();
    formWasOpen = formOpen;
  });
  function dropNewParam() {
    if (new URLSearchParams(router.search).get('neu') === '1') {
      router.navigate('/uebersicht/raeume', { replace: true, keepScroll: true });
    }
  }
  // Der gemeinsame Knopfring ist halbdurchsichtig (dunkel 1,7 : 1). Die Zeilenknöpfe bekommen
  // einen deckenden Rahmen in der kontrastgesicherten Akzentfarbe (WCAG 1.4.11).
  const rowFocus = 'focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-ink';
  const menuItem =
    'flex min-h-11 w-full cursor-pointer items-center gap-2 rounded-md px-3 text-sm no-underline outline-none data-highlighted:bg-muted';
  const areas = $derived(buildVisibleAreas(session.bootstrap?.navigation ?? []));

  let formOpen = $state(false);
  let formWasOpen = false;
  let formZone = $state<number | null>(null);
  let deleteOpen = $state(false);
  let deleteZone = $state(0);
  let notice = $state<string | null>(null);
  let unconfirmed = $state<string | null>(null);

  async function rereadAfterUnclear(name: string, created: boolean) {
    await rooms.refresh();
    if (rooms.failure) return false;
    notice = null;
    unconfirmed = unconfirmedRoomText(name, created);
    return true;
  }

  const list = $derived(rooms.data?.rooms ?? []);

  function openCreate() {
    notice = unconfirmed = null;
    formZone = null;
    formOpen = true;
  }
  function openEdit(id: number) {
    notice = unconfirmed = null;
    formZone = id;
    formOpen = true;
  }
  function openDelete(id: number) {
    notice = unconfirmed = null;
    deleteZone = id;
    deleteOpen = true;
  }
</script>

<header class="mb-6 flex flex-wrap items-start justify-between gap-3">
  <div class="min-w-0">
    <h1>Räume</h1>
    <p class="text-muted-foreground">Räume anlegen, umbenennen, sortieren und löschen.</p>
  </div>
  <!-- Platz für den Knopf bleibt reserviert: ob dieses Konto anlegen darf, weiß erst die Raumliste,
       und die Kopfzeile soll beim Eintreffen der Antwort nicht springen. -->
  <div class="items-start sm:justify-end {rooms.data && !canCreate ? 'hidden' : 'flex min-h-10 min-w-40'}" data-testid="room-create-slot">
    {#if canCreate}
      <Button onclick={openCreate} data-testid="room-create"><Plus aria-hidden="true" />Raum anlegen</Button>
    {/if}
  </div>
</header>

{#if notice}<div class="mb-4"><Notice tone="success">{notice}</Notice></div>{/if}
{#if unconfirmed}<div class="mb-4"><Notice tone="warn">{unconfirmed}</Notice></div>{/if}

{#if rooms.loading && !rooms.data}
  <LoadingState />
{:else if !rooms.data}
  <ErrorState message={rooms.failure?.message ?? 'Die Räume konnten nicht geladen werden.'} onretry={() => rooms.refresh()} />
{:else}
  {#if rooms.failure}
    <div class="mb-4"><Notice tone="warn">Aktualisieren fehlgeschlagen: {rooms.failure.message} Angezeigt ist der letzte bekannte Stand.</Notice></div>
  {/if}
  {#if list.length === 0}
    <p class="text-muted-foreground" data-testid="rooms-empty">
      {canCreate
        ? `${EMPTY_ROOMS.title}. Mit „Raum anlegen“ legst du den ersten an.`
        : 'Noch kein Raum für dein Konto sichtbar. Vielleicht ist noch keiner angelegt oder keiner für dich freigegeben: Bitte die Person, die die Anlage verwaltet, darum.'}
    </p>
  {:else}
    <ul class="m-0 grid max-w-3xl list-none gap-2 p-0" data-testid="room-list">
      {#each list as room (room.id)}
        {@const manage = room.actions.set_operating_mode}
        {@const links = roomShortcuts(areas, room.id)}
        {@const status = roomStatus(room)}
        <li class="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border bg-card p-3 sm:p-4" data-testid="room-row">
          <div class="min-w-0 flex-1 basis-48">
            <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
              <a class="text-base font-medium" href={appHref(prefix, `/raeume/${room.id}`)} data-testid="room-name">{room.name}</a>
              {#if status.attention}
                <Badge variant="destructive" class="h-auto min-h-6 max-w-full gap-1 text-left whitespace-normal" data-testid="room-status"><TriangleAlert aria-hidden="true" />{status.label}</Badge>
              {/if}
            </div>
            <div class="text-sm text-muted-foreground">
              {room.operating_mode.label} · Ist {formatCelsius(istOf(room))} · Soll {formatCelsius(room.setpoint.temperature_c)}
            </div>
          </div>
          <div class="flex gap-2">
            {#if manage}
              <Button variant="outline" class={rowFocus} onclick={() => openEdit(room.id)} aria-label={`Raum ${room.name} bearbeiten`}><Pencil aria-hidden="true" />Bearbeiten</Button>
            {:else}
              <Button variant="outline" class={rowFocus} href={appHref(prefix, `/raeume/${room.id}`)} aria-label={`Raum ${room.name} öffnen`}>Öffnen</Button>
            {/if}
            {#if manage || links.length > 0}
              <DropdownMenu.Root>
                <DropdownMenu.Trigger>
                  {#snippet child({ props })}
                    <Button {...props} variant="outline" size="icon" class={rowFocus} aria-label={`Weitere Aktionen für ${room.name}`} title="Weitere Aktionen"><Ellipsis aria-hidden="true" /></Button>
                  {/snippet}
                </DropdownMenu.Trigger>
                <DropdownMenu.Portal>
                  <DropdownMenu.Content align="end" sideOffset={4} class="z-50 min-w-48 rounded-lg border bg-popover p-1 text-popover-foreground shadow-md">
                    {#each links as link (link.label)}
                      <DropdownMenu.Item>
                        {#snippet child({ props })}
                          <a {...props} class={menuItem} href={appHref(prefix, link.to)}>{link.label}</a>
                        {/snippet}
                      </DropdownMenu.Item>
                    {/each}
                    {#if manage}
                      {#if links.length > 0}<DropdownMenu.Separator class="my-1 h-px bg-border" />{/if}
                      <DropdownMenu.Item class={`${menuItem} text-destructive-ink`} onSelect={() => openDelete(room.id)}>
                        <Trash2 class="size-4" aria-hidden="true" />Löschen
                      </DropdownMenu.Item>
                    {/if}
                  </DropdownMenu.Content>
                </DropdownMenu.Portal>
              </DropdownMenu.Root>
            {/if}
          </div>
        </li>
      {/each}
    </ul>
  {/if}
{/if}

<RoomFormDialog
  bind:open={formOpen}
  zoneId={formZone}
  onunclear={rereadAfterUnclear}
  ondone={(room, created) => {
    notice = created ? `Raum „${room.display_name}“ angelegt.` : `Raum „${room.display_name}“ gespeichert.`;
    void rooms.refresh();
  }}
/>
<RoomDeleteDialog
  bind:open={deleteOpen}
  zoneId={deleteZone}
  ondone={(impact) => {
    notice = `Raum „${impact.display_name}“ gelöscht.`;
    void rooms.refresh();
  }}
/>
