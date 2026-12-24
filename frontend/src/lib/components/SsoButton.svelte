<script lang="ts">
	import { m } from '#lib/paraglide/messages.js';
	import { errorText } from '#lib/errors.js';
	import { startSso } from '#lib/sso.svelte.js';
	import Alert from './Alert.svelte';
	import { LogIn } from '@lucide/svelte';

	let {
		mode,
		label,
		invitation,
		divider = false
	}: { mode: 'login' | 'invite' | 'reauth'; label: string; invitation?: string; divider?: boolean } = $props();
	let error = $state<string | null>(null);
	let busy = $state(false);

	async function start() {
		busy = true;
		error = null;
		try {
			await startSso(mode, { invitation });
		} catch (err) {
			error = errorText(err);
			busy = false;
		}
	}
</script>

{#if divider}
	<div class="my-4 flex items-center gap-3 text-xs muted">
		<span class="h-px flex-1 bg-slate-200 dark:bg-slate-700"></span>{m.or()}<span class="h-px flex-1 bg-slate-200 dark:bg-slate-700"></span>
	</div>
{/if}
<div class="space-y-3">
	<button type="button" class="btn-secondary w-full" disabled={busy} onclick={start}><LogIn class="size-4" />{label}</button>
	<Alert message={error} />
</div>
