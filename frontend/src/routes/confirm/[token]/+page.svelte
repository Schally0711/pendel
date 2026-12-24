<script lang="ts">
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { m } from '#lib/paraglide/messages.js';
	import { api } from '#lib/api.js';
	import { errorText } from '#lib/errors.js';
	import AuthCard from '#lib/components/AuthCard.svelte';
	import Alert from '#lib/components/Alert.svelte';

	let result = $state<{ text: string; tone: 'error' | 'success' } | null>(null);

	onMount(async () => {
		try {
			await api.post(`/register/confirm/${encodeURIComponent(page.params.token ?? '')}`);
			result = { text: m.confirm_done(), tone: 'success' };
		} catch (err) {
			result = { text: errorText(err), tone: 'error' };
		}
	});
</script>

<AuthCard title={m.confirm_title()}>
	{#if result}<Alert message={result.text} tone={result.tone} />{:else}<p class="muted">{m.loading()}</p>{/if}
	<a class="text-brand-600 hover:underline dark:text-brand-400 mt-5 block text-center text-sm" href="/login">{m.back_to_login()}</a>
</AuthCard>
