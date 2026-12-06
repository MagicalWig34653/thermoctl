<script lang="ts">
  import LoadingState from '$lib/components/states/LoadingState.svelte';
  import ErrorState from '$lib/components/states/ErrorState.svelte';
  import { onMount } from 'svelte';
  import { useApp } from '$lib/context';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import { createOperationResource } from '$lib/operations/operation.svelte';
  import { operationHeadline, switchingSummary } from '$lib/operations/logic';
  import type { ArmedResult } from '$lib/operations/types';
  import ArmPanel from './ArmPanel.svelte';
  import OpsPage from './OpsPage.svelte';
  import RoomDecisions from './RoomDecisions.svelte';
  import StateCards from './StateCards.svelte';

  const { api } = useApp();
  const { client, resource } = createOperationResource(api);
  onMount(() => resource.start());

  const page = $derived(resource.data);
  const headline = $derived(page ? operationHeadline(page.operation.actuation) : null);

  // Nach einer Freigabeänderung gilt die Antwort des Servers sofort; danach wird neu gelesen.
  function applied(result: ArmedResult) {
    if (resource.data) resource.adopt({ ...resource.data, operation: { ...resource.data.operation, actuation: result.actuation } });
    void resource.refresh();
  }
</script>

<OpsPage title="Betrieb & Freigaben" description="Ob die Regelung schaltet, hängt von mehreren getrennten Zuständen ab. Sie stehen hier nebeneinander und werden nicht zusammengefasst.">
  {#if page && headline}
    {#if resource.failure}<Notice tone="warn">Aktualisierung fehlgeschlagen: {resource.failure.message} Angezeigt wird der letzte bekannte Stand.</Notice>{/if}
    <section aria-labelledby="state-title" >
      <h2 id="state-title" class="ops-h2-bare">Zustand</h2>
      <p class="mb-3 text-base font-medium" data-testid="switching-summary">{switchingSummary(page.operation.actuation).text}</p>
      <StateCards actuation={page.operation.actuation} />
    </section>
    <section aria-labelledby="explain-title" class="max-w-[820px]" data-testid="headline">
      <h2 id="explain-title" class="ops-h2-bare">Was das bedeutet</h2>
      <Notice tone={headline.tone === 'warn' ? 'warn' : 'info'}>{headline.text}</Notice>
    </section>
    {#if page.operation.may_arm}
      <ArmPanel operation={page.operation} {client} onresult={applied} />
    {:else}
      <div class="max-w-[820px]"><Notice tone="info">Die Freigabe ändern dürfen nur Personen mit dem Recht „Freigabe“. Du kannst die Zustände ansehen.</Notice></div>
    {/if}
    <RoomDecisions operation={page.operation} timezone={page.timezone} />
  {:else if resource.loading}
    <LoadingState />
  {:else}
    <ErrorState message={resource.failure?.message ?? 'Der Betriebszustand konnte nicht geladen werden.'} onretry={() => resource.refresh()} />
  {/if}
</OpsPage>
