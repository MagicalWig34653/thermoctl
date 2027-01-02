<script lang="ts">
  // Ladezustand. `framed`: ganze Seite mit Kopfzeile, solange die Anmeldung noch lädt (es gibt dann
  // noch keine Navigation); sonst nur der ruhige Hinweis innerhalb einer Seite.
  import { LOADING_TEXT } from '$lib/states';

  // `cards`: Höhen der Platzhalter im Raster der fertigen Seite (zweispaltig ab `lg`, mit
  // `stacked` einspaltig), damit beim Laden nichts wächst oder rutscht. `table`: Kopfzeile und so viele Zeilen, wo eine Tabelle folgt.
  let { framed = false, cards, stacked = false, table }: { framed?: boolean; cards?: number[]; stacked?: boolean; table?: number } = $props();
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
  <ul class={`m-0 grid list-none gap-4 p-0 ${stacked ? '' : 'lg:grid-cols-2'}`} data-testid="loading-cards" aria-busy="true" data-loading>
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
{:else if table}
  <div class="overflow-hidden rounded-xl border bg-card" data-testid="loading-table" aria-busy="true" data-loading>
    <p class="m-0 bg-muted/50 px-3 py-3 text-sm text-muted-foreground" role="status">{LOADING_TEXT}</p>
    <div aria-hidden="true">
      {#each { length: table }, i (i)}
        <div class="grid grid-cols-[2fr_1fr_1fr_1fr] gap-6 border-t px-3 py-7">
          {#each { length: 4 }, j (j)}
            <div class="h-5 animate-pulse rounded-lg bg-muted-foreground/15"></div>
          {/each}
        </div>
      {/each}
    </div>
  </div>
{:else}
  <p class="m-0 text-muted-foreground" role="status" data-loading>{LOADING_TEXT}</p>
{/if}
