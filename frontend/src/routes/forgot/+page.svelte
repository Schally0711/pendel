<script lang="ts">
	import { m } from '#lib/paraglide/messages.js';
	import { api } from '#lib/api.js';
	import { errorText } from '#lib/errors.js';
	import AuthCard from '#lib/components/AuthCard.svelte';
	import Alert from '#lib/components/Alert.svelte';

	let email = $state('');
	let done = $state(false);
	let busy = $state(false);
	let error = $state<string | null>(null);

	async function onsubmit(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = null;
		try {
			await api.post('/password-reset', { email });
			done = true;
		} catch (err) {
			error = errorText(err);
		} finally {
			busy = false;
		}
	}
</script>

<AuthCard title={m.reset_title()} text={done ? undefined : m.forgot_text()}>
	{#if done}
		<Alert message={m.forgot_done()} tone="success" />
	{:else}
		<form class="space-y-4" {onsubmit}>
			<div>
				<label class="label" for="email">{m.email()}</label>
				<input id="email" class="input" type="email" bind:value={email} required autocomplete="username" />
			</div>
			<Alert message={error} />
			<button class="btn-primary w-full" disabled={busy}>{m.forgot_button()}</button>
		</form>
	{/if}
	<a class="text-brand-600 hover:underline dark:text-brand-400 mt-5 block text-center text-sm" href="/login">{m.back_to_login()}</a>
</AuthCard>
