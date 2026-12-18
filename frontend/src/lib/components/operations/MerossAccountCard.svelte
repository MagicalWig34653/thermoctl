<script lang="ts">
  import { onMount } from 'svelte';
  import { Button } from '$lib/components/ui/button';
  import * as Dialog from '$lib/components/ui/dialog';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import type { createOperationsClient } from '$lib/operations/client';
  import { generalError, opsFailure, type OpsFailure } from '$lib/operations/logic';
  import { createSaver } from '$lib/operations/saver.svelte';
  import type { MerossAccount, MerossAccountBody } from '$lib/operations/types';
  import FormCard from './FormCard.svelte';
  import LoadGate from './LoadGate.svelte';

  // Meross-Konto wie die Adresse der Meldungen: Das Passwort ist nur schreibbar, die Felder
  // starten leer und werden nach dem Speichern geleert. `onchanged` lädt die Verbindungen neu.
  let { client, onchanged }: { client: ReturnType<typeof createOperationsClient>; onchanged: () => void } = $props();
  const field = 'h-11 w-full min-w-0 rounded-lg border bg-background px-3';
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
      failure = opsFailure(error);
    } finally {
      loading = false;
    }
  }
  onMount(() => void load());

  const stored = $derived(account !== null && (account.email !== null || account.password_configured));
  const canSave = $derived(email.trim() !== '' || password !== '' || apiBase.trim() !== '');
  const fieldError = (name: string) =>
    saver.failure?.kind === 'validation' && saver.failure.field === name ? saver.failure.message : null;

  async function apply(action: () => Promise<MerossAccount>, done: string) {
    const result = await saver.run(action, () => done);
    if (!result) return;
    account = result;
    email = password = apiBase = '';
    onchanged();
  }
  function submit(event: SubmitEvent) {
    event.preventDefault();
    if (!canSave) return;
    const body: MerossAccountBody = {};
    if (email.trim() !== '') body.email = email.trim();
    if (password !== '') body.password = password;
    if (apiBase.trim() !== '') body.api_base = apiBase.trim();
    void apply(() => client.saveMeross(body), 'Konto gespeichert. Die Geräte werden jetzt abgeglichen, das kann eine Minute dauern.');
  }
  function remove() {
    confirmDelete = false;
    void apply(() => client.deleteMeross(), 'Konto gelöscht.');
  }
</script>

<FormCard id="meross-account" title="Meross-Konto" description="Mit diesem Konto findet und schaltet thermoctl die Meross-Steckdosen. Das Passwort wird nie wieder angezeigt.">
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
          Vorgabe aus der Server-Einrichtung (Umgebungsvariable oder Add-on-Option). Sobald du hier speicherst oder löschst, gilt nur noch diese Seite.
        </p>
      {:else if account.source === 'oberflaeche'}
        <p class="text-sm text-muted-foreground" data-testid="meross-source">
          {stored ? 'Auf dieser Seite gespeichert.' : 'Auf dieser Seite gelöscht.'} Eine Vorgabe aus der Server-Einrichtung (Umgebungsvariable oder Add-on-Option) wird nicht mehr beachtet.
        </p>
      {/if}
      <form onsubmit={submit} class="grid gap-3" novalidate>
        <div class="grid gap-1 text-sm">
          <label class="font-medium" for="meross-email-input">{account.email ? 'Neue E-Mail' : 'E-Mail'}</label>
          <input id="meross-email-input" class={field} type="email" autocomplete="off" spellcheck="false" bind:value={email}
            aria-invalid={fieldError('email') !== null} aria-describedby="meross-email-hint meross-email-error" />
          <span id="meross-email-hint" class="text-xs text-muted-foreground">{account.email ? 'Leer lassen, um die gespeicherte zu behalten.' : 'Damit meldest du dich in der Meross-App an.'}</span>
          <span id="meross-email-error" class="text-destructive empty:hidden">{fieldError('email')}</span>
        </div>
        <div class="grid gap-1 text-sm">
          <label class="font-medium" for="meross-password-input">{account.password_configured ? 'Neues Passwort' : 'Passwort'}</label>
          <input id="meross-password-input" class={field} type="password" autocomplete="new-password" bind:value={password}
            aria-invalid={fieldError('password') !== null} aria-describedby="meross-password-hint meross-password-error" />
          <span id="meross-password-hint" class="text-xs text-muted-foreground">{account.password_configured ? 'Leer lassen, um das gespeicherte zu behalten.' : 'Das Passwort deines Meross-Kontos.'}</span>
          <span id="meross-password-error" class="text-destructive empty:hidden">{fieldError('password')}</span>
        </div>
        <div class="grid gap-1 text-sm">
          <label class="font-medium" for="meross-api-input">Adresse der Meross-Wolke</label>
          <input id="meross-api-input" class={field} type="text" inputmode="url" autocomplete="off" spellcheck="false" placeholder={account.api_base} bind:value={apiBase}
            aria-invalid={fieldError('api_base') !== null} aria-describedby="meross-api-hint meross-api-error" />
          <span id="meross-api-hint" class="text-xs text-muted-foreground">Nur ändern, wenn das Konto nicht in Europa liegt. Dann das Passwort neu eingeben.</span>
          <span id="meross-api-error" class="text-destructive empty:hidden">{fieldError('api_base')}</span>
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
        {#if saver.done}<Notice tone="success">{saver.done}</Notice>{/if}
      </form>
      <Dialog.Root bind:open={confirmDelete}>
        <Dialog.Content>
          <Dialog.Header>
            <Dialog.Title>Meross-Konto löschen?</Dialog.Title>
            <Dialog.Description>E-Mail und Passwort werden entfernt. Danach schaltet thermoctl keine Meross-Steckdose mehr, bis ein Konto eingetragen ist. Die Geräte und ihre Raumzuordnung bleiben erhalten.</Dialog.Description>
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
