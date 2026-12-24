<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { m } from '#lib/paraglide/messages.js';
	import { api, ApiError } from '#lib/api.js';
	import { auth } from '#lib/session.svelte.js';
	import { onMount } from 'svelte';
	import { codeText, errorText } from '#lib/errors.js';
	import { loginOptions } from '#lib/sso.svelte.js';
	import type { User } from '#lib/types.js';
	import AuthCard from '#lib/components/AuthCard.svelte';
	import Alert from '#lib/components/Alert.svelte';
	import SsoButton from '#lib/components/SsoButton.svelte';

	let email = $state('');
	let password = $state('');
	let totp = $state('');
	let needsCode = $state(false);
	let error = $state<string | null>(null);
	let busy = $state(false);

	const ssoError = $derived(page.url.searchParams.get('sso_error'));
	onMount(() => loginOptions.load());

	async function onsubmit(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = null;
		try {
			auth.set(await api.post<User>('/auth/login', { email, password, totp: needsCode ? totp : null }));
			goto('/');
		} catch (err) {
			if (err instanceof ApiError && err.detail === 'totp_required') needsCode = true;
			else error = errorText(err);
		} finally {
			busy = false;
		}
	}
</script>

<AuthCard title={m.login_title()}>
	<div class="space-y-4 not-empty:mb-4">
		{#if page.url.searchParams.has('reset')}
			<Alert message={m.reset_done()} tone="success" />
		{:else if page.url.searchParams.has('restored')}
			<Alert message={m.restore_done()} tone="success" />
		{:else if page.url.searchParams.has('pending')}
			<Alert message={m.account_pending()} tone="success" />
		{:else if ssoError}
			<Alert message={codeText(ssoError)} />
		{/if}
	</div>
	{#if loginOptions.password}
	<form class="space-y-4" {onsubmit}>
		<div>
			<label class="label" for="email">{m.email()}</label>
			<input id="email" class="input" type="email" bind:value={email} required autocomplete="username" />
		</div>
		<div>
			<label class="label" for="password">{m.password()}</label>
			<input
				id="password"
				class="input"
				type="password"
				bind:value={password}
				required
				autocomplete="current-password"
			/>
		</div>
		{#if needsCode}
			<div>
				<label class="label" for="totp">{m.totp_code()}</label>
				<!-- svelte-ignore a11y_autofocus -->
				<input
					id="totp"
					class="input text-center font-mono text-lg tracking-widest"
					bind:value={totp}
					required
					autofocus
					autocomplete="one-time-code"
					inputmode="text"
					maxlength="32"
				/>
				<p class="mt-1.5 text-xs muted">{m.totp_login_hint()}</p>
			</div>
		{/if}
		<Alert message={error} />
		<button class="btn-primary w-full" disabled={busy}>{m.login_button()}</button>
	</form>
	{/if}
	{#if loginOptions.sso}
		<SsoButton mode="login" label={m.sso_login({ name: loginOptions.sso })} divider={loginOptions.password} />
	{/if}
	{#if loginOptions.passwordReset || loginOptions.registration}
		<div class="mt-5 flex flex-wrap justify-center gap-x-5 gap-y-2 text-sm">
			{#if loginOptions.passwordReset}<a class="text-brand-600 hover:underline dark:text-brand-400" href="/forgot">{m.forgot_password()}</a>{/if}
			{#if loginOptions.registration}<a class="text-brand-600 hover:underline dark:text-brand-400" href="/register">{m.register_link()}</a>{/if}
		</div>
	{/if}
</AuthCard>
