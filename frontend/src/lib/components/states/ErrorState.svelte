<script lang="ts">
  // Fehlerzustand beim Laden: Meldung in Alltagssprache und immer ein „Erneut versuchen“.
  import { Button } from '$lib/components/ui/button';
  import Notice from '$lib/components/rooms/Notice.svelte';
  import { RETRY_LABEL } from '$lib/states';

  let {
    message,
    onretry,
    busy = false,
  }: { message: string; onretry: () => void; busy?: boolean } = $props();
</script>

<div class="max-w-xl space-y-3" data-testid="error-state">
  <Notice tone="error">{message}</Notice>
  <Button variant="outline" disabled={busy} onclick={onretry}>{RETRY_LABEL}</Button>
</div>
