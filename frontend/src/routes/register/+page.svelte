<script lang="ts">
	import { onMount } from 'svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { api } from '#lib/api.js';
	import { loginOptions } from '#lib/sso.svelte.js';
	import AuthCard from '#lib/components/AuthCard.svelte';
	import Alert from '#lib/components/Alert.svelte';
	import RegisterForm from '#lib/components/RegisterForm.svelte';
	import SsoButton from '#lib/components/SsoButton.svelte';

	let done = $state(false);
	onMount(() => loginOptions.load());

	async function submit(data: Record<string, string>) {
		await api.post('/register', data);
		done = true;
	}
</script>

<AuthCard title={m.register_title()} text={loginOptions.registration && !done ? m.register_text() : undefined}>
	{#if !loginOptions.loaded}
		<p class="muted">{m.loading()}</p>
	{:else if done}
		<!-- links by e-mail are possible exactly when password resets are -->
		<Alert message={loginOptions.passwordReset ? m.register_done_mail() : m.register_done()} tone="success" />
	{:else if loginOptions.registration}
		<RegisterForm {submit} label={m.register_button()} />
		{#if loginOptions.sso}
			<SsoButton mode="login" label={m.sso_register({ name: loginOptions.sso })} divider />
		{/if}
	{:else}
		<Alert message={m.registration_closed()} />
	{/if}
	<a class="text-brand-600 hover:underline dark:text-brand-400 mt-5 block text-center text-sm" href="/login">{m.back_to_login()}</a>
</AuthCard>
