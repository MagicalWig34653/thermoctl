<script lang="ts">
  import LoadingState from '$lib/components/states/LoadingState.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import type { Snippet } from 'svelte';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import type { OpsFailure } from '$lib/operations/logic';

  // Laden/Fehler/Inhalt. Die Daten kommen als Argument, damit der Inhalt nie ohne sie gerendert wird.
  let {
    loaded,
    loading,
    failure,
    onretry,
    children,
    cards = false,
  }: { loaded: boolean; loading: boolean; failure: OpsFailure | null; onretry: () => void; children: Snippet; cards?: boolean } = $props();
</script>

{#if loaded}
  {#if failure}<div class="mb-4"><Notice tone="warn">{failure.message}</Notice></div>{/if}
  {@render children()}
{:else if loading}
  <LoadingState {cards} />
{:else}
  <ErrorState message={failure?.message ?? 'Die Daten konnten nicht geladen werden.'} {onretry} />
{/if}
