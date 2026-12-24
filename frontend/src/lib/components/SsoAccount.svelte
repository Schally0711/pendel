<script lang="ts">
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { api } from '#lib/api.js';
	import { auth } from '#lib/session.svelte.js';
	import { codeText, errorText } from '#lib/errors.js';
	import { loginOptions, startSso } from '#lib/sso.svelte.js';
	import type { Identity } from '#lib/types.js';
	import Alert from './Alert.svelte';
	import Modal from './Modal.svelte';
	import SsoButton from './SsoButton.svelte';
	import { Link2, Unlink } from '@lucide/svelte';

	let identities = $state<Identity[]>([]);
	let linking = $state(false);
	let password = $state('');
	let code = $state('');
	let busy = $state(false);
	let error = $state<string | null>(null);

	const params = page.url.searchParams;
	const failed = params.get('sso_error');
	const result = failed
		? { text: codeText(failed), tone: 'error' as const }
		: params.get('sso') === 'linked'
			? { text: m.sso_linked(), tone: 'success' as const }
			: params.get('sso') === 'confirmed'
				? { text: m.sso_confirmed(), tone: 'success' as const }
				: null;

	const load = async () => {
		await loginOptions.load();
		if (loginOptions.sso) identities = await api.get<Identity[]>('/me/identities');
	};
	onMount(load);

	async function link(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = null;
		try {
			await startSso('link', { password, totp: code || null });
		} catch (err) {
			error = errorText(err);
			busy = false;
		}
	}

	async function unlink(i: Identity) {
		if (!confirm(m.sso_unlink_confirm({ label: i.label }))) return;
		error = null;
		try {
			await api.del(`/me/identities/${i.id}`);
			await load();
		} catch (err) {
			error = errorText(err);
		}
	}

	const fmt = (iso: string) =>
		new Intl.DateTimeFormat(getLocale(), { dateStyle: 'medium', timeZone: auth.tz }).format(new Date(iso));
</script>

{#if result}<Alert message={result.text} tone={result.tone} />{/if}
{#if loginOptions.sso}
	<section class="card space-y-4">
		<div>
			<h2 class="section-title mb-1">{m.sso_title({ name: loginOptions.sso })}</h2>
			{#if !identities.length}<p class="text-sm muted">{m.sso_text()}</p>{/if}
		</div>
		{#each identities as i (i.id)}
			<div class="flex items-center gap-3 text-sm">
				<Link2 class="size-4 shrink-0 text-brand-600" />
				<span class="min-w-0 flex-1">
					<span class="block truncate font-medium">{i.label || i.issuer}</span>
					{#if i.last_login_at}<span class="block text-xs muted">{m.sso_last_login({ date: fmt(i.last_login_at) })}</span>{/if}
				</span>
				<button class="btn-ghost p-1.5" aria-label={m.sso_unlink()} title={m.sso_unlink()} onclick={() => unlink(i)}>
					<Unlink class="size-4" />
				</button>
			</div>
		{:else}
			<button class="btn-secondary" onclick={() => ((linking = true), (error = null))}><Link2 class="size-4" />{m.sso_link()}</button>
		{/each}
		{#if !linking}<Alert message={error} />{/if}
		{#if !auth.user?.has_password}
			<div class="max-w-xs"><SsoButton mode="reauth" label={m.reauth_button()} /></div>
		{/if}
	</section>
{/if}

{#if linking && loginOptions.sso}
	<Modal title={m.sso_link()} onclose={() => (linking = false)}>
		<form class="space-y-4" onsubmit={link}>
			<p class="text-sm muted">{m.sso_link_text({ name: loginOptions.sso })}</p>
			{#if auth.user?.has_password}
				<div>
					<label class="label" for="link-pw">{m.password()}</label>
					<input id="link-pw" type="password" class="input" bind:value={password} required autocomplete="current-password" />
				</div>
			{/if}
			{#if auth.user?.totp_enabled}
				<div>
					<label class="label" for="link-code">{m.totp_code()}</label>
					<input id="link-code" class="input font-mono" bind:value={code} required autocomplete="one-time-code" maxlength="32" />
				</div>
			{/if}
			<Alert message={error} />
			<div class="flex justify-end"><button class="btn-primary" disabled={busy}>{m.sso_continue({ name: loginOptions.sso })}</button></div>
		</form>
	</Modal>
{/if}
