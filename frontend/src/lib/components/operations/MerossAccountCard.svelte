<script lang="ts">
  import { hold } from '$lib/unsaved';
  import { onMount } from 'svelte';
  import { Button } from '$lib/components/ui/button';
  import * as Dialog from '$lib/components/ui/dialog';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import type { createOperationsClient } from '$lib/operations/client';
  import { generalError, opsFailure, type OpsFailure } from '$lib/operations/logic';
  import { createSaver } from '$lib/operations/saver.svelte';
  import { formatInstant } from '$lib/rooms/logic';
  import type { InterfaceInfo, MerossAccount, MerossAccountBody } from '$lib/operations/types';
  import FormCard from './FormCard.svelte';
  import LoadGate from './LoadGate.svelte';

  // Inputs hold edits only. The server never returns the password.
  let { client, connection, timezone, unavailable, onchanged }: {
    client: ReturnType<typeof createOperationsClient>;
    connection?: InterfaceInfo;
    timezone: string;
    unavailable: boolean;
    onchanged: () => void;
  } = $props();
  let feedback = $state<HTMLDivElement>();
  const field = 'h-11 w-full min-w-0 rounded-lg border border-muted-foreground bg-background px-3';
  const saver = createSaver();
  let account = $state<MerossAccount | null>(null);
  let failure = $state<OpsFailure | null>(null);
  let loading = $state(true);
  let email = $state('');
  let password = $state('');
  let apiBase = $state('');
  let confirmDelete = $state(false);

  async function load() {
    loading = true;
    try {
      account = await client.meross();
      failure = null;
    } catch (error) {
      failure = opsFailure(error, 'read');
    } finally {
      loading = false;
    }
  }
  onMount(() => void load());

  const stored = $derived(account !== null && (account.email !== null || account.password_configured));
  const canSave = $derived(email.trim() !== '' || password !== '' || apiBase.trim() !== '');
  $effect(() => (canSave ? hold() : undefined));
  const fieldError = (name: string) =>
    saver.failure?.kind === 'validation' && saver.failure.field === name ? saver.failure.message : null;

  async function apply(action: () => Promise<MerossAccount>, done: string) {
    const result = await saver.run(action, () => done);
    if (!result) return;
    account = result;
    email = password = apiBase = '';
    onchanged();
  }

  // The rejection can be taller than the pending notice. Keep the final reason
  // visible on a phone, but stop following it as soon as the user edits again.
  $effect(() => {
    if (saver.done && (connection || unavailable)) {
      feedback?.scrollIntoView({ block: 'nearest' });
    }
  });

  function submit(event: SubmitEvent) {
    event.preventDefault();
    if (!canSave) return;
    const body: MerossAccountBody = {};
    if (email.trim() !== '') body.email = email.trim();
    if (password !== '') body.password = password;
    if (apiBase.trim() !== '') body.api_base = apiBase.trim();
    void apply(() => client.saveMeross(body), 'Konto gespeichert.');
  }
  function remove() {
    confirmDelete = false;
    void apply(() => client.deleteMeross(), 'Konto gelöscht.');
  }
</script>

<FormCard id="meross-account" title="Meross-Konto" description="Mit diesem Konto findet und schaltet thermoctl die Meross-Steckdosen. Das Passwort wird nie wieder angezeigt.">
  {#if loading}
    <div aria-busy="true" aria-label="Meross-Konto" class="grid gap-4">
      <div class="h-16 w-2/3 rounded-lg bg-muted" aria-hidden="true"></div>
      {#each [1, 2, 3] as fieldIndex (fieldIndex)}
        <div class="grid gap-2" aria-hidden="true">
          <div class="h-4 w-1/3 rounded bg-muted"></div>
          <div class="h-11 rounded-lg bg-muted"></div>
          <div class="h-3 w-2/3 rounded bg-muted"></div>
        </div>
      {/each}
    </div>
  {/if}
  <LoadGate loaded={account !== null} {loading} {failure} onretry={load}>
    {#if account}
      <dl class="grid grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-1 text-sm">
        <dt class="text-muted-foreground">E-Mail</dt>
        <dd class="m-0 min-w-0 break-words" data-testid="meross-email">{account.email ?? 'nicht hinterlegt'}</dd>
        <dt class="text-muted-foreground">Passwort</dt>
        <dd class="m-0" data-testid="meross-password-state">{account.password_configured ? 'hinterlegt' : 'keins'}</dd>
        <dt class="text-muted-foreground">Adresse</dt>
        <dd class="m-0 min-w-0 break-words">{account.api_base}</dd>
      </dl>
      {#if account.source === 'umgebung'}
        <p class="text-sm text-muted-foreground" data-testid="meross-source">
          Die Angaben kommen vom Server. Sobald du hier speicherst oder löschst, gilt nur noch deine Auswahl auf dieser Seite.
        </p>
      {:else if account.source === 'oberflaeche'}
        <p class="text-sm text-muted-foreground" data-testid="meross-source">
          {stored ? 'Auf dieser Seite gespeichert.' : 'Auf dieser Seite gelöscht.'} Die Vorgabe vom Server gilt nicht mehr.
        </p>
      {/if}
      <form onsubmit={submit} oninput={saver.clear} class="grid gap-3" novalidate>
        <div class="grid gap-1 text-sm">
          <label class="font-medium" for="meross-email-input">{account.email ? 'Neue E-Mail' : 'E-Mail'}</label>
          <input id="meross-email-input" class={field} type="email" autocomplete="off" spellcheck="false" bind:value={email}
            aria-invalid={fieldError('email') !== null} aria-describedby="meross-email-hint meross-email-error" />
          <span id="meross-email-hint" class="text-xs text-muted-foreground">{account.email ? 'Leer lassen, um die gespeicherte zu behalten.' : 'Damit meldest du dich in der Meross-App an.'}</span>
          <span id="meross-email-error" role="alert" class="text-destructive-ink empty:hidden">{fieldError('email')}</span>
        </div>
        <div class="grid gap-1 text-sm">
          <label class="font-medium" for="meross-password-input">{account.password_configured ? 'Neues Passwort' : 'Passwort'}</label>
          <input id="meross-password-input" class={field} type="password" autocomplete="new-password" bind:value={password}
            aria-invalid={fieldError('password') !== null} aria-describedby="meross-password-hint meross-password-error" />
          <span id="meross-password-hint" class="text-xs text-muted-foreground">{account.password_configured ? 'Leer lassen, um das gespeicherte zu behalten.' : 'Das Passwort deines Meross-Kontos.'}</span>
          <span id="meross-password-error" role="alert" class="text-destructive-ink empty:hidden">{fieldError('password')}</span>
        </div>
        <div class="grid gap-1 text-sm">
          <label class="font-medium" for="meross-api-input">Adresse der Meross-Wolke</label>
          <input id="meross-api-input" class={field} type="text" inputmode="url" autocomplete="off" spellcheck="false" placeholder={account.api_base} bind:value={apiBase}
            aria-invalid={fieldError('api_base') !== null} aria-describedby="meross-api-hint meross-api-error" />
          <span id="meross-api-hint" class="text-xs text-muted-foreground">Für Europa ist die Adresse voreingestellt. Wenn du sie änderst, gib das Passwort erneut ein.</span>
          <span id="meross-api-error" role="alert" class="text-destructive-ink empty:hidden">{fieldError('api_base')}</span>
        </div>
        <div class="flex flex-wrap gap-2">
          <Button type="submit" disabled={saver.busy || !canSave}>{saver.busy ? 'Wird gespeichert …' : 'Konto speichern'}</Button>
          {#if stored}
            <Button type="button" variant="outline" disabled={saver.busy} onclick={() => (confirmDelete = true)}>Konto löschen</Button>
          {/if}
        </div>
        {#if generalError(saver.failure, (name) => ['email', 'password', 'api_base'].includes(name))}
          <Notice tone="error">{saver.failure?.message}</Notice>
        {/if}
        <div bind:this={feedback} class="empty:hidden scroll-mb-6">
          {#if unavailable}
            <Notice tone="error">Der letzte Versuch konnte nicht geladen werden.</Notice>
            <Button class="mt-2" variant="outline" onclick={onchanged}>Erneut versuchen</Button>
          {:else if stored && connection}
            <Notice tone={connection.state === 'error' ? 'error' : connection.state === 'running' ? 'success' : 'info'}>
              {#if connection.last_attempt_at}
                <p class="mb-1 font-medium">Letzter Versuch: {formatInstant(connection.last_attempt_at, timezone)}</p>
              {/if}
              {saver.done && connection.state === 'running' ? saver.done + ' ' + connection.finding : connection.finding}
            </Notice>
          {:else if saver.done}
            <Notice tone={stored ? 'info' : 'success'}>{stored ? 'Der Stand wird geladen …' : saver.done}</Notice>
          {/if}
        </div>
      </form>
      <Dialog.Root bind:open={confirmDelete}>
        <Dialog.Content>
          <Dialog.Header>
            <Dialog.Title>Meross-Konto löschen?</Dialog.Title>
            <Dialog.Description>E-Mail und Passwort werden aus thermoctl entfernt. Die Adresse wird auf Europa zurückgesetzt. Danach schaltet thermoctl keine Meross-Steckdose mehr, bis ein Konto eingetragen ist. Die Geräte und ihre Raumzuordnung bleiben erhalten.</Dialog.Description>
          </Dialog.Header>
          <Dialog.Footer>
            <Button type="button" variant="outline" onclick={() => (confirmDelete = false)}>Abbrechen</Button>
            <Button type="button" variant="destructive" onclick={remove}>Löschen</Button>
          </Dialog.Footer>
        </Dialog.Content>
      </Dialog.Root>
    {/if}
  </LoadGate>
</FormCard>
