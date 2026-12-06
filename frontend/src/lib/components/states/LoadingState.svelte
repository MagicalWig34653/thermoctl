<script lang="ts">
  // Ladezustand. `framed`: ganze Seite mit Kopfzeile, solange die Anmeldung noch lädt (es gibt dann
  // noch keine Navigation); sonst nur der ruhige Hinweis innerhalb einer Seite.
  import { LOADING_TEXT } from '$lib/states';

  let { framed = false }: { framed?: boolean } = $props();
</script>

{#if framed}
  <div class="flex min-h-dvh flex-col" data-testid="loading-frame" aria-busy="true">
    <header class="flex h-14 shrink-0 items-center border-b bg-card px-4 font-semibold sm:px-6">thermoctl</header>
    <main class="mx-auto w-full max-w-3xl flex-1 p-4 sm:p-6">
      <p class="m-0 text-muted-foreground" role="status">{LOADING_TEXT}</p>
      <div class="mt-6 grid gap-3" aria-hidden="true">
        <div class="h-8 w-1/3 animate-pulse rounded-lg bg-muted-foreground/15"></div>
        <div class="h-24 animate-pulse rounded-xl bg-muted-foreground/15"></div>
        <div class="h-24 animate-pulse rounded-xl bg-muted-foreground/15"></div>
      </div>
    </main>
  </div>
{:else}
  <p class="m-0 text-muted-foreground" role="status">{LOADING_TEXT}</p>
{/if}
