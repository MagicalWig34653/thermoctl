<script lang="ts">
  import LoadingState from '$lib/components/states/LoadingState.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import { appHref } from '$lib/paths';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import { createOperationResource } from '$lib/operations/operation.svelte';
  import { roleLabel } from '$lib/cluster-role';
  import { clientErrorText } from '$lib/states';
  import OpsHelp from './OpsHelp.svelte';
  import OpsPage from './OpsPage.svelte';

  // Verbund: nur der Lesezustand dieser Instanz. Die Rolle wird vom Verbund vergeben, nicht hier.
  const { api, prefix } = useApp();
  const { resource } = createOperationResource(api);
  onMount(() => resource.start());
  const cluster = $derived(resource.data?.operation.cluster ?? null);
  const actuation = $derived(resource.data?.operation.actuation ?? null);
  const role = $derived(
    actuation ? roleLabel(actuation) : { value: cluster?.standby ? 'Standby – schaltet nicht' : 'Primär' },
  );
  // Ohne Recht nennt der Server nur den Mangel; der gemeinsame Satz sagt dazu, wen man fragt.
  const failureText = $derived(
    resource.failure?.kind === 'forbidden'
      ? clientErrorText(403)
      : (resource.failure?.message ?? 'Der Verbundzustand konnte nicht geladen werden.'),
  );
</script>

<OpsPage title="Verbund" description="Laufen mehrere Instanzen, ist genau eine primär. Hier steht, welche Rolle diese Instanz gerade hat.">
  {#if cluster}
    <section class="max-w-[820px] rounded-xl border bg-card p-5" aria-labelledby="cluster-title" data-testid="cluster">
      <div class="mb-3 flex items-center gap-1"><h2 id="cluster-title" class="m-0">Diese Instanz</h2><OpsHelp term="role" /></div>
      <dl class="m-0 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
        <dt class="text-muted-foreground">Rolle</dt><dd class="m-0 font-medium" data-testid="cluster-role">{role.value}</dd>
        <dt class="text-muted-foreground">Übernahme nach</dt><dd class="m-0">{cluster.takeover_timeout_seconds} Sekunden ohne Lebenszeichen der primären Instanz</dd>
      </dl>
      <details class="mt-3 text-sm">
        <summary class="flex min-h-10 cursor-pointer items-center font-medium">Technische Angaben</summary>
        <dl class="m-0 grid grid-cols-[auto_1fr] gap-x-4">
          <dt class="text-muted-foreground">Kennung</dt><dd class="m-0 break-all font-mono text-xs" data-testid="cluster-id">{cluster.instance_id}</dd>
        </dl>
      </details>
      <p class="mt-4 mb-0 text-sm text-muted-foreground">Die Rolle ist unabhängig von der gespeicherten Freigabe und der MQTT-Sendefreigabe; beide stehen unter <a class="underline" href={appHref(prefix, '/system/betrieb')}>Betrieb & Freigaben</a>.</p>
    </section>
  {:else if resource.loading}
    <LoadingState />
  {:else}
    <ErrorState message={failureText} onretry={() => resource.refresh()} />
  {/if}
</OpsPage>
