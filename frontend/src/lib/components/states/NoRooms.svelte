<script lang="ts">
  // Leere Anlage in einer Ansicht, die Räume braucht (Wochenpläne, Verlauf).
  import { useApp } from '$lib/context';
  import { appHref } from '$lib/paths';
  import { canOpenRoomList, noRoomsState } from '$lib/states';
  import EmptyState from './EmptyState.svelte';

  let { where }: { where: 'wochenplaene' | 'verlauf' } = $props();
  const { prefix, session } = useApp();
  const content = $derived(noRoomsState(where, canOpenRoomList(session.bootstrap?.navigation ?? [])));
</script>

<EmptyState
  title={content.title}
  text={content.text}
  actionLabel={content.actionLabel}
  actionHref={content.actionPath ? appHref(prefix, content.actionPath) : null}
/>
