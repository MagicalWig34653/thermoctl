<script lang="ts">
  // Leere Anlage in einer Ansicht, die Räume braucht (Wochenpläne, Verlauf).
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { createResource } from '$lib/rooms/resource.svelte';
  import type { Rooms } from '$lib/rooms/types';
  import { appHref } from '$lib/paths';
  import { canOpenRoomList, noRoomsState } from '$lib/states';
  import EmptyState from './EmptyState.svelte';

  let { where }: { where: 'wochenplaene' | 'verlauf' } = $props();
  const { api, prefix, session } = useApp();
  // Ob dieses Konto Räume anlegen darf, sagt der Server in der Raumliste (`plant.may_create_zone`);
  // bis die Antwort da ist, wird kein Knopf versprochen.
  const rooms = createResource(() => api.get<Rooms>('/ui-api/rooms'));
  onMount(() => rooms.start());
  const content = $derived(
    noRoomsState(
      where,
      canOpenRoomList(session.bootstrap?.navigation ?? []),
      rooms.data?.plant?.may_create_zone === true,
    ),
  );
</script>

<EmptyState
  title={content.title}
  text={content.text}
  actionLabel={content.actionLabel}
  actionHref={content.actionPath ? appHref(prefix, content.actionPath) : null}
/>
