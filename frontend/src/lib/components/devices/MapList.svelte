<script lang="ts">
  import { useApp } from '$lib/context';
  import { appHref } from '$lib/paths';
  import { undrawnConnections } from '$lib/devices/map-logic';
  import { loadPrefs, savePrefs } from '$lib/devices/storage';
  import type { DeviceMap } from '$lib/devices/types';

  // Listenalternative zur Karte, wie sie nur zum Ansehen: zugeordnet wird unter
  // „Geräte & Zuordnung“ und „Bediengeräte“.
  let { map }: { map: DeviceMap } = $props();
  const { prefix } = useApp();

  // Derselbe Schalter wie auf der Karte (im Browser gemerkt): zeigt die Rohnamen.
  let technical = $state(loadPrefs().technical);
  function setTechnical(v: boolean) {
    technical = v;
    savePrefs({ ...loadPrefs(), technical: v });
  }
  const loose = $derived(undrawnConnections(map));
</script>

<div class="grid gap-3" data-testid="map-list">
  <section aria-labelledby="conn-title">
    <h2 id="conn-title" class="m-0">Verbindungen</h2>
    {#if map.connections.length}
      <ul class="m-0 mt-2 grid list-none gap-2 p-0">
        {#each map.connections as c (c.id)}
          <li class="rounded-lg border bg-card px-3 py-2" data-testid="connection-row">
            <!-- Svelte 5 schluckt ein führendes Leerzeichen im Inhalt eines Elements: daher {' '} vor den Zusätzen. -->
            <span class="min-w-0 break-words">{c.title}{#if technical && c.property_name}{' '}<span class="text-sm text-muted-foreground" data-testid="raw-name">· {c.property_name}</span>{/if}{#if !c.out_port || !c.in_port}{' '}<span class="text-sm text-muted-foreground" data-testid="undrawn">(auf der Karte nicht gezeichnet)</span>{/if}{#if c.display_status}<span class="block text-sm text-muted-foreground" data-testid="display-status" data-state={c.display_status.state}>{c.display_status.text}</span>{/if}</span>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-muted-foreground">Noch keine Verbindungen.</p>
    {/if}
    {#if loose.length}<p class="mt-2 text-sm text-muted-foreground">Verbindungen ohne passenden Anschluss am Gerät stehen nur hier, auf der Karte sind sie nicht zu sehen.</p>{/if}
  </section>

  <label class="flex min-h-10 items-center gap-2 text-sm">
    <input type="checkbox" class="size-4" checked={technical} onchange={(e) => setTechnical(e.currentTarget.checked)} />
    technische Werte zeigen
  </label>
  <p class="m-0 text-sm text-muted-foreground" data-testid="map-status">
    Nur zum Ansehen. Zuordnen unter <a class="underline underline-offset-2" href={appHref(prefix, '/geraete/liste')}>„Geräte & Zuordnung“</a>, Anzeigen unter <a class="underline underline-offset-2" href={appHref(prefix, '/geraete/bediengeraete')}>„Bediengeräte“</a>.
  </p>
</div>
