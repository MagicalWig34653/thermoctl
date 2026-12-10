<script lang="ts">
  // Ladezustand. `framed`: ganze Seite mit Kopfzeile, solange die Anmeldung noch lädt (es gibt dann
  // noch keine Navigation); sonst nur der ruhige Hinweis innerhalb einer Seite.
  import { LOADING_TEXT } from '$lib/states';

  // `cards`: Höhen der Platzhalter im Raster der fertigen Seite (zweispaltig ab `lg`), damit beim
  // Laden nichts wächst oder rutscht.
  let { framed = false, cards }: { framed?: boolean; cards?: number[] } = $props();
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
{:else if cards}
  <ul class="m-0 grid list-none gap-4 p-0 lg:grid-cols-2" data-testid="loading-cards" aria-busy="true" data-loading>
    {#each cards as height, i (i)}
      <li class="overflow-hidden rounded-xl border bg-card p-5" style:height={`${height}px`}>
        {#if i === 0}<p class="m-0 mb-3 text-muted-foreground" role="status">{LOADING_TEXT}</p>{/if}
        <div class="grid gap-3" aria-hidden="true">
          <div class="h-5 w-1/2 animate-pulse rounded-lg bg-muted-foreground/15"></div>
          <div class="h-20 animate-pulse rounded-lg bg-muted-foreground/15"></div>
        </div>
      </li>
    {/each}
  </ul>
{:else}
  <p class="m-0 text-muted-foreground" role="status" data-loading>{LOADING_TEXT}</p>
{/if}
