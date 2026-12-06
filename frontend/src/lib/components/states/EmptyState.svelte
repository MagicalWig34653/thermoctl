<script lang="ts">
  // Leerzustand: sagt, was fehlt, und führt – wenn möglich – zum nächsten Schritt.
  import { Button } from '$lib/components/ui/button';

  let {
    title,
    text,
    actionLabel = null,
    actionHref = null,
  }: { title: string; text: string; actionLabel?: string | null; actionHref?: string | null } = $props();
</script>

<div class="max-w-xl rounded-xl border bg-card p-6" data-testid="empty-state">
  <h2 class="m-0 mb-1 text-lg">{title}</h2>
  <p class="m-0 text-muted-foreground">{text}</p>
  {#if actionLabel && actionHref}<Button class="mt-4" href={actionHref}>{actionLabel}</Button>{/if}
</div>
