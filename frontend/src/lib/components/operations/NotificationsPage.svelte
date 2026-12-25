<script lang="ts">
  import { hold } from '$lib/unsaved';
  import { onMount } from 'svelte';
  import { Button } from '$lib/components/ui/button';
  import * as Dialog from '$lib/components/ui/dialog';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import { useApp } from '$lib/context';
  import { formatInstant } from '$lib/rooms/logic';
  import { createSettingsStore } from '$lib/operations/settings.svelte';
  import { createSaver } from '$lib/operations/saver.svelte';
  import { generalError, opsFailure, testOutcomeFromFailure, testOutcomeFromResult, type TestOutcome } from '$lib/operations/logic';
  import type { NotificationKey } from '$lib/operations/types';
  import FormCard from './FormCard.svelte';
  import LoadGate from './LoadGate.svelte';
  import OpsHelp from './OpsHelp.svelte';
  import OpsPage from './OpsPage.svelte';
  import SaveRow from './SaveRow.svelte';
  import ToggleRow from './ToggleRow.svelte';

  const { api } = useApp();
  const field = 'h-11 w-full min-w-0 rounded-lg border bg-background px-3';
  const store = createSettingsStore(api);
  const saver = createSaver();
  const KINDS: { key: NotificationKey; label: string; description: string }[] = [
    { key: 'sensor_faults', label: 'Sensorstörungen', description: 'Ein Raum liefert keinen brauchbaren Messwert.' },
    { key: 'bridge_faults', label: 'Brückenstörungen', description: 'Die Verbindung zu den Geräten ist gestört.' },
    { key: 'command_failures', label: 'Fehlgeschlagene Befehle', description: 'Ein Befehl an ein Gerät kam nicht an.' },
    { key: 'stuck_sensor', label: 'Hängender Messwert', description: 'Ein Messwert ändert sich auffällig lange nicht.' },
    { key: 'window_alarm', label: 'Fenster-Alarm', description: 'Ein Fenster steht zu lange offen.' },
    { key: 'tenant_reports', label: 'Meldungen von Bewohnern', description: 'Eine Person meldet ein Problem.' },
  ];
  let draft = $state<Record<NotificationKey, boolean>>({
    sensor_faults: false, bridge_faults: false, command_failures: false, stuck_sensor: false, window_alarm: false, tenant_reports: false,
  });
  let ready = $state(false);
  function reset() {
    if (!store.data) return;
    for (const { key } of KINDS) draft[key] = store.data.notifications[key];
  }
  // Auch beim erneuten Versuch erst füllen, dann zeigen: Das Formular darf nie ohne Werte erscheinen.
  async function load() {
    ready = false;
    await store.load();
    reset();
    ready = true;
  }
  onMount(load);
  const dirty = $derived(store.data !== null && KINDS.some(({ key }) => draft[key] !== store.data!.notifications[key]));

  async function submit() {
    const result = await saver.run(
      () => store.client.saveNotifications({ ...draft }),
      () => 'Meldungseinstellungen gespeichert.',
    );
    if (result) {
      store.adopt(result);
      reset();
    }
  }

  // Adresse und Token: nur schreibbar. Die Felder starten leer und werden nach dem Speichern geleert.
  const recipientSaver = createSaver();
  let url = $state('');
  let token = $state('');
  let confirmDelete = $state(false);
  let confirmToken = $state(false);
  const configured = $derived(store.data?.notifications.webhook_configured ?? false);
  const canSave = $derived(url.trim() !== '' || (configured && token.trim() !== ''));
  $effect(() => (url.trim() !== '' || token.trim() !== '' ? hold() : undefined));
  const fieldError = (name: string) =>
    recipientSaver.failure?.kind === 'validation' && recipientSaver.failure.field === name ? recipientSaver.failure.message : null;

  async function saveRecipient(body: { url?: string; token?: string }, done: string) {
    const result = await recipientSaver.run(() => store.client.saveRecipient(body), () => done);
    if (result) {
      store.adopt(result);
      url = '';
      token = '';
      outcome = null;
    }
  }
  function submitRecipient(event: SubmitEvent) {
    event.preventDefault();
    if (!canSave) return;
    const body: { url?: string; token?: string } = {};
    if (url.trim() !== '') body.url = url.trim();
    if (token.trim() !== '') body.token = token.trim();
    void saveRecipient(body, 'Adresse gespeichert.');
  }
  async function removeToken() {
    confirmToken = false;
    await saveRecipient({ token: '' }, 'Token entfernt.');
  }
  async function deleteRecipient() {
    confirmDelete = false;
    await saveRecipient({ url: '' }, 'Adresse gelöscht.');
  }

  // Test-Versand: sendet wirklich an die Adresse. Einmal je Klick, nie automatisch erneut.
  let testing = $state(false);
  let outcome = $state<TestOutcome | null>(null);
  async function sendTest() {
    if (testing) return;
    testing = true;
    outcome = null;
    try {
      outcome = testOutcomeFromResult(await store.client.testNotification());
    } catch (error) {
      outcome = testOutcomeFromFailure(opsFailure(error));
    } finally {
      testing = false;
    }
    // Der letzte Versuch steht danach in den Einstellungen; Lesen ist gefahrlos.
    try {
      store.adopt({ ...(await store.client.settings()) });
      // Entwurf nicht anfassen: ungespeicherte Schalter bleiben.
    } catch {
      /* Anzeige bleibt beim bisherigen Stand */
    }
  }
</script>

<OpsPage title="Meldungen" description="Welche Ereignisse als Meldung hinausgehen. Adresse und Token werden hier eingerichtet und nie wieder vollständig angezeigt.">
  <LoadGate loaded={ready && store.data !== null} loading={store.loading || !ready} failure={store.failure} onretry={load}>
    {#if store.data}
      {@const n = store.data.notifications}
      <FormCard id="notify-kinds" title="Meldungsarten" description="Jede Art lässt sich einzeln ein- und ausschalten.">
        {#each KINDS as kind (kind.key)}
          <ToggleRow id={`notify-${kind.key}`} label={kind.label} description={kind.description} bind:checked={draft[kind.key]} disabled={!store.data.may_edit} />
        {/each}
        {#if store.data.may_edit}
          <SaveRow {saver} {dirty} label="Meldungen speichern" onsave={submit} onreset={reset} general={generalError(saver.failure, () => false)} />
        {/if}
      </FormCard>

      <FormCard id="notify-test" title="Adresse und Testmeldung" description="Prüft den Weg bis zur Adresse mit einer echten Meldung.">
        <dl class="m-0 grid grid-cols-[auto_1fr] items-baseline gap-x-4 gap-y-1 text-sm">
          <dt class="flex items-center gap-1 text-muted-foreground">Adresse<OpsHelp term="webhook" /></dt>
          <dd class="m-0 min-w-0" data-testid="webhook-state">
            {n.webhook_configured ? 'hinterlegt' : 'nicht hinterlegt'}
            {#if n.recipient_hint}<span class="block break-words">{n.recipient_hint}</span>{/if}
          </dd>
          <dt class="text-muted-foreground">Token</dt>
          <dd class="m-0" data-testid="token-state">{n.token_configured ? 'hinterlegt' : 'keiner'}</dd>
          <dt class="text-muted-foreground">Letzter Versuch</dt>
          <dd class="m-0" data-testid="last-attempt">
            {#if n.last_attempt_at === null}noch keiner{:else}{formatInstant(n.last_attempt_at, store.data.timezone)} · {n.last_ok ? 'zugestellt' : 'fehlgeschlagen'}{/if}
          </dd>
          {#if n.last_error}<dt class="text-muted-foreground">Fehler</dt><dd class="m-0 break-words">{n.last_error}</dd>{/if}
        </dl>
        {#if n.recipient_source === 'umgebung'}
          <p class="m-0 pt-2 text-sm text-muted-foreground" data-testid="recipient-source">
            Vorgabe aus der Server-Einrichtung (Umgebungsvariable oder Add-on-Option).{store.data.may_edit ? ' Sobald du hier speicherst oder löschst, gilt nur noch diese Seite.' : ''}
          </p>
        {:else if n.recipient_source === 'oberflaeche'}
          <p class="m-0 pt-2 text-sm text-muted-foreground" data-testid="recipient-source">
            {n.webhook_configured ? 'Auf dieser Seite gespeichert.' : 'Auf dieser Seite gelöscht.'} Eine Vorgabe aus der Server-Einrichtung (Umgebungsvariable oder Add-on-Option) wird nicht mehr beachtet.
          </p>
        {/if}
        {#if !n.webhook_configured}
          <div class="pt-3">
            <Notice tone="info">Ohne Adresse gibt es nichts zu testen.{store.data.may_edit ? ' Trage sie unten ein.' : ''}</Notice>
          </div>
        {/if}
        {#if store.data.may_edit}
          <form onsubmit={submitRecipient} class="grid gap-3 pt-2" novalidate>
            <div class="grid gap-1 text-sm">
              <label class="font-medium" for="recipient-url">{n.webhook_configured ? 'Neue Adresse' : 'Adresse'}</label>
              <input id="recipient-url" class={field} type="text" inputmode="url" autocomplete="off" spellcheck="false" placeholder="https://…" bind:value={url}
                aria-invalid={fieldError('url') !== null} aria-describedby="recipient-url-hint recipient-url-error" />
              <span id="recipient-url-hint" class="text-xs text-muted-foreground">{n.webhook_configured ? 'Leer lassen, um die gespeicherte Adresse zu behalten.' : 'Beginnt mit http:// oder https://.'}</span>
              <span id="recipient-url-error" class="text-destructive empty:hidden">{fieldError('url')}</span>
            </div>
            <div class="grid gap-1 text-sm">
              <label class="font-medium" for="recipient-token">{n.token_configured ? 'Neuer Token' : 'Token (freiwillig)'}</label>
              <input id="recipient-token" class={field} type="password" autocomplete="new-password" bind:value={token}
                aria-invalid={fieldError('token') !== null} aria-describedby="recipient-token-hint recipient-token-error" />
              <span id="recipient-token-hint" class="text-xs text-muted-foreground">Nur nötig, wenn die Adresse einen verlangt. Bei einer neuen Adresse neu eingeben, der alte Token wird nicht übernommen.</span>
              <span id="recipient-token-error" class="text-destructive empty:hidden">{fieldError('token')}</span>
            </div>
            <div class="flex flex-wrap gap-2">
              <Button type="submit" disabled={recipientSaver.busy || !canSave}>{recipientSaver.busy ? 'Wird gespeichert …' : 'Adresse speichern'}</Button>
              {#if n.token_configured}
                <Button type="button" variant="outline" disabled={recipientSaver.busy} onclick={() => (confirmToken = true)}>Token entfernen</Button>
              {/if}
              {#if n.webhook_configured}
                <Button type="button" variant="outline" disabled={recipientSaver.busy} onclick={() => (confirmDelete = true)}>Adresse löschen</Button>
              {/if}
            </div>
            {#if generalError(recipientSaver.failure, (name) => name === 'url' || name === 'token')}
              <Notice tone="error">{recipientSaver.failure?.message}</Notice>
            {/if}
            {#if recipientSaver.done}<Notice tone="success">{recipientSaver.done}</Notice>{/if}
          </form>
          <Dialog.Root bind:open={confirmToken}>
            <Dialog.Content>
              <Dialog.Header>
                <Dialog.Title>Token entfernen?</Dialog.Title>
                <Dialog.Description>Meldungen gehen danach ohne Token an die Adresse. Der alte Token lässt sich nicht mehr anzeigen; verlangt die Adresse einen, muss er neu eingegeben werden.</Dialog.Description>
              </Dialog.Header>
              <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (confirmToken = false)}>Abbrechen</Button>
                <Button type="button" variant="destructive" onclick={removeToken}>Entfernen</Button>
              </Dialog.Footer>
            </Dialog.Content>
          </Dialog.Root>
          <Dialog.Root bind:open={confirmDelete}>
            <Dialog.Content>
              <Dialog.Header>
                <Dialog.Title>Adresse löschen?</Dialog.Title>
                <Dialog.Description>Adresse und Token werden entfernt. Danach gehen keine Meldungen mehr hinaus, bis eine neue Adresse eingetragen ist.</Dialog.Description>
              </Dialog.Header>
              <Dialog.Footer>
                <Button type="button" variant="outline" onclick={() => (confirmDelete = false)}>Abbrechen</Button>
                <Button type="button" variant="destructive" onclick={deleteRecipient}>Löschen</Button>
              </Dialog.Footer>
            </Dialog.Content>
          </Dialog.Root>
        {/if}
        {#if store.data.may_edit}
          <div class="pt-2">
            <div class="flex items-center gap-1">
              <Button variant="outline" disabled={testing || !n.webhook_configured} onclick={sendTest} data-testid="send-test">{testing ? 'Wird gesendet …' : 'Testmeldung senden'}</Button>
              <OpsHelp term="test_send" />
            </div>
            {#if outcome}<div class="mt-3" data-testid="test-outcome"><Notice tone={outcome.tone}>{outcome.text}</Notice></div>{/if}
          </div>
        {/if}
      </FormCard>
    {/if}
  </LoadGate>
</OpsPage>
