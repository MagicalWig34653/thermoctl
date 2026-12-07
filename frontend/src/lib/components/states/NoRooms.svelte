<script lang="ts">
  // Leere Anlage in einer Ansicht, die Räume braucht (Wochenpläne, Verlauf).
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { createResource } from '$lib/rooms/resource.svelte';
  import type { Rooms } from '$lib/rooms/types';
  import { appHref } from '$lib/paths';
  import { canOpenRoomList, noRoomsPhase, noRoomsState } from '$lib/states';
  import EmptyState from './EmptyState.svelte';
  import ErrorState from './ErrorState.svelte';
  import LoadingState from './LoadingState.svelte';

  let { where }: { where: 'wochenplaene' | 'verlauf' } = $props();
  const { api, prefix, session } = useApp();
  // Ob dieses Konto Räume anlegen darf, sagt der Server in der Raumliste (`plant.may_create_zone`);
  // bis die Antwort da ist, wird kein Knopf versprochen.
  const rooms = createResource(() => api.get<Rooms>('/ui-api/rooms'));
  onMount(() => rooms.start());
  // Ohne Antwort der Raumliste ist nichts über das Anlegerecht bekannt: weder „frag die Verwaltung“ noch ein Knopf.
  const phase = $derived(noRoomsPhase({ loaded: rooms.data !== null, failed: rooms.failure !== null }));
  const content = $derived(
    noRoomsState(
      where,
      canOpenRoomList(session.bootstrap?.navigation ?? []),
      rooms.data?.plant?.may_create_zone === true,
    ),
  );
</script>

{#if phase === 'loading'}
  <LoadingState />
{:else if phase === 'error'}
  <ErrorState message={`Die Räume konnten nicht geladen werden. ${rooms.failure?.message ?? ''}`.trim()} onretry={() => rooms.refresh()} />
{:else}
  <EmptyState
    title={content.title}
    text={content.text}
    actionLabel={content.actionLabel}
    actionHref={content.actionPath ? appHref(prefix, content.actionPath) : null}
  />
{/if}
