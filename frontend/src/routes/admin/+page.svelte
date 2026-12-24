<script lang="ts">
	import { onMount } from 'svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { api } from '#lib/api.js';
	import { auth } from '#lib/session.svelte.js';
	import { errorText } from '#lib/errors.js';
	import { instance } from '#lib/instance.svelte.js';
	import type { AdminInstance, AdminUser, Invitation, MailTestResult, User } from '#lib/types.js';
	import Alert from '#lib/components/Alert.svelte';
	import InstanceBackup from '#lib/components/InstanceBackup.svelte';
	import { Check, Copy, Crown, Globe, KeyRound, Plus, Send, ShieldOff, Trash2, UserCheck } from '@lucide/svelte';

	let invitations = $state<Invitation[]>([]);
	let all = $state<AdminUser[]>([]);
	const users = $derived(all.filter((u) => !u.pending));
	const pending = $derived(all.filter((u) => u.pending));
	let info = $state<AdminInstance | null>(null);
	let note = $state('');
	let inviteEmail = $state('');
	let emailed = $state<boolean | null>(null);
	let validDays = $state(7);
	let link = $state<string | null>(null);
	let copied = $state(false);
	let error = $state<string | null>(null);

	const fmt = (iso: string) =>
		new Intl.DateTimeFormat(getLocale(), { dateStyle: 'medium', timeZone: auth.tz }).format(new Date(iso));

	let publicUrl = $state('');
	let instanceMsg = $state<{ text: string; tone: 'error' | 'success' } | null>(null);

	async function saveInstance(e: SubmitEvent) {
		e.preventDefault();
		instanceMsg = null;
		try {
			const r = await api.put<AdminInstance>('/admin/instance', { public_url: publicUrl || null });
			info = r;
			await instance.load(true);
			publicUrl = r.public_url ?? '';
			instanceMsg = { text: m.saved(), tone: 'success' };
		} catch {
			instanceMsg = { text: m.public_url_invalid(), tone: 'error' };
		}
	}

	async function load() {
		await instance.load();
		publicUrl = instance.publicUrl ?? '';
		[info, invitations, all] = await Promise.all([
			api.get<AdminInstance>('/admin/instance'),
			api.get<Invitation[]>('/admin/invitations'),
			api.get<AdminUser[]>('/admin/users')
		]);
	}
	onMount(load);

	async function toggleRegistration(e: Event & { currentTarget: HTMLInputElement }) {
		const box = e.currentTarget;
		error = null;
		try {
			info = await api.put<AdminInstance>('/admin/instance', { registration_open: box.checked });
		} catch (err) {
			box.checked = !box.checked;
			error = errorText(err);
		}
	}

	let mailBusy = $state(false);
	let mailMsg = $state<{ text: string; tone: 'error' | 'success' } | null>(null);
	async function testMail() {
		mailBusy = true;
		mailMsg = null;
		try {
			const r = await api.post<MailTestResult>('/admin/mail/test');
			mailMsg = r.ok
				? { text: m.mail_sent_to({ to: r.to }), tone: 'success' }
				: { text: `${m.mail_failed()} ${r.error ?? ''}`, tone: 'error' };
		} catch (err) {
			mailMsg = { text: errorText(err), tone: 'error' };
		} finally {
			mailBusy = false;
		}
	}

	async function decide(u: AdminUser, approve: boolean) {
		const who = { name: u.display_name, email: u.email };
		if (approve ? !u.email_confirmed && !confirm(m.approve_unconfirmed(who)) : !confirm(m.reject_confirm(who))) return;
		error = null;
		try {
			await (approve ? api.post(`/admin/users/${u.id}/approve`) : api.del(`/admin/users/${u.id}`));
			await load();
		} catch (err) {
			error = errorText(err);
		}
	}

	async function create(e: SubmitEvent) {
		e.preventDefault();
		error = null;
		try {
			const inv = await api.post<Invitation>('/admin/invitations', {
				note: note || inviteEmail,
				valid_days: validDays,
				email: inviteEmail || null,
				locale: getLocale()
			});
			link = `${instance.baseUrl}/invite/${inv.token}`;
			copied = false;
			emailed = inv.emailed ?? null;
			note = inviteEmail = '';
			await load();
		} catch (err) {
			error = errorText(err);
		}
	}

	async function copy() {
		if (!link) return;
		await navigator.clipboard.writeText(link);
		copied = true;
	}

	async function removeInvitation(inv: Invitation) {
		await api.del(`/admin/invitations/${inv.id}`);
		await load();
	}

	// one-time link to set a new password (Pendel sends no e-mails: the admin passes it on)
	let resetFor = $state<{ name: string; link: string } | null>(null);
	let resetCopied = $state(false);
	async function passwordLink(u: User) {
		error = null;
		try {
			const r = await api.post<{ token: string }>(`/admin/users/${u.id}/password-reset`);
			resetFor = { name: u.display_name, link: `${instance.baseUrl}/reset/${r.token}` };
			resetCopied = false;
		} catch (err) {
			error = errorText(err);
		}
	}
	async function copyReset() {
		if (!resetFor) return;
		await navigator.clipboard.writeText(resetFor.link);
		resetCopied = true;
	}

	async function toggleAdmin(u: User) {
		const text = u.is_admin ? m.revoke_admin_confirm({ name: u.display_name }) : m.make_admin_confirm({ name: u.display_name });
		if (!confirm(text)) return;
		error = null;
		try {
			await api.patch(`/admin/users/${u.id}`, { is_admin: !u.is_admin });
			await load();
			if (u.id === auth.user?.id) auth.set(await api.get<User>('/me'));
		} catch (err) {
			error = errorText(err);
		}
	}

	async function resetTotp(u: User) {
		if (!confirm(m.reset_totp_confirm({ name: u.display_name }))) return;
		try {
			await api.del(`/admin/users/${u.id}/totp`);
			await load();
		} catch (err) {
			error = errorText(err);
		}
	}

	async function removeUser(u: User) {
		if (!confirm(`${m.confirm_delete()} ${u.display_name} (${u.email})`)) return;
		try {
			await api.del(`/admin/users/${u.id}`);
			await load();
		} catch (err) {
			error = errorText(err);
		}
	}

	const expired = (inv: Invitation) => !inv.used_at && new Date(inv.expires_at) < new Date();
</script>

<div class="space-y-6">
	<h1 class="text-2xl font-semibold tracking-tight">{m.admin_title()}</h1>

	<form class="card space-y-3" onsubmit={saveInstance}>
		<div class="flex items-start gap-3">
			<div class="rounded-xl bg-brand-50 p-2 text-brand-600 dark:bg-brand-900/40 dark:text-brand-400"><Globe class="size-5" /></div>
			<div>
				<h2 class="section-title mb-1">{m.instance()}</h2>
				<p class="text-sm muted">{m.public_url_help()}</p>
			</div>
		</div>
		<div class="flex flex-wrap items-end gap-2">
			<div class="min-w-64 flex-1">
				<label class="label" for="purl">{m.public_url()}</label>
				<input id="purl" class="input" type="url" placeholder="https://pendel.example.com" bind:value={publicUrl} />
			</div>
			<button class="btn-primary">{m.save()}</button>
		</div>
		{#if instanceMsg}<Alert message={instanceMsg.text} tone={instanceMsg.tone} />{/if}
		{#if instance.version}<p class="text-xs muted">{m.version({ v: instance.version })}</p>{/if}
	</form>

	<section class="card space-y-4">
		<h2 class="section-title">{m.invitations()}</h2>
		<label class="flex items-start gap-3 text-sm">
			<input type="checkbox" class="mt-0.5 size-4 accent-brand-600" checked={info?.registration_open} onchange={toggleRegistration} />
			<span>
				<span class="block font-medium">{m.registration_open()}</span>
				<span class="muted">{m.registration_open_text()}</span>
			</span>
		</label>
		<form class="grid gap-2 sm:items-end {info?.mail && info.public_url ? 'sm:grid-cols-[1fr_1fr_8rem_auto]' : 'sm:grid-cols-[1fr_8rem_auto]'}" onsubmit={create}>
			<div>
				<label class="label" for="note">{m.invite_note()}</label>
				<input id="note" class="input" bind:value={note} maxlength="255" />
			</div>
			{#if info?.mail && info.public_url}
				<div>
					<label class="label" for="invite-email">{m.invite_email()}</label>
					<input id="invite-email" type="email" class="input" bind:value={inviteEmail} maxlength="255" autocomplete="off" />
				</div>
			{/if}
			<div>
				<label class="label" for="days">{m.valid_days()}</label>
				<input id="days" type="number" min="1" max="90" class="input" bind:value={validDays} />
			</div>
			<button class="btn-primary"><Plus class="size-4" />{m.create_invitation()}</button>
		</form>

		{#if link}
			<div class="rounded-2xl bg-brand-50 p-4 dark:bg-brand-900/30">
				{#if emailed !== null}
					<div class="mb-3"><Alert message={emailed ? m.invite_emailed() : m.invite_not_emailed()} tone={emailed ? 'success' : 'error'} /></div>
				{/if}
				<p class="mb-2 text-sm font-medium">{m.invitation_link()}</p>
				<div class="flex gap-2">
					<input class="input font-mono text-xs" readonly value={link} onfocus={(e) => e.currentTarget.select()} />
					<button class="btn-secondary shrink-0" onclick={copy}>
						{#if copied}<Check class="size-4" />{m.copied()}{:else}<Copy class="size-4" />{m.copy()}{/if}
					</button>
				</div>
			</div>
		{/if}
		<Alert message={error} />

		{#if invitations.length}
			<ul class="divide-y divide-slate-100 dark:divide-slate-800">
				{#each invitations as inv (inv.id)}
					<li class="flex items-center gap-3 py-2.5 text-sm">
						<span class="flex-1 truncate font-medium">{inv.note || '—'}</span>
						<span class="muted">
							{#if inv.used_at}{m.used({ date: fmt(inv.used_at) })}
							{:else if expired(inv)}{m.expired()}
							{:else}{m.expires({ date: fmt(inv.expires_at) })}{/if}
						</span>
						<button class="btn-danger p-1.5" aria-label={m.delete()} onclick={() => removeInvitation(inv)}>
							<Trash2 class="size-4" />
						</button>
					</li>
				{/each}
			</ul>
		{/if}
	</section>

	{#if pending.length}
		<section class="card">
			<h2 class="section-title">{m.pending_users()}</h2>
			<ul class="divide-y divide-slate-100 dark:divide-slate-800">
				{#each pending as u (u.id)}
					<li class="flex flex-wrap items-center gap-3 py-2.5 text-sm">
						<span class="min-w-40 flex-1">
							<span class="block truncate font-medium">{u.display_name}</span>
							<span class="block truncate text-xs muted">{u.email} · {fmt(u.created_at)}</span>
						</span>
						{#if !u.email_confirmed}
							<span class="rounded-md bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-900/40 dark:text-amber-300">{m.email_unconfirmed()}</span>
						{/if}
						<button class="btn-primary" onclick={() => decide(u, true)}><UserCheck class="size-4" />{m.approve()}</button>
						<button class="btn-danger" onclick={() => decide(u, false)}>{m.reject()}</button>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	<section class="card">
		<h2 class="section-title">{m.users()}</h2>
		<ul class="divide-y divide-slate-100 dark:divide-slate-800">
			{#each users as u (u.id)}
				<li class="flex items-center gap-3 py-2.5 text-sm">
					<span class="grid size-8 shrink-0 place-items-center rounded-full bg-brand-100 font-semibold text-brand-700 dark:bg-brand-900/50 dark:text-brand-300">
						{u.display_name.slice(0, 1).toUpperCase()}
					</span>
					<span class="min-w-0 flex-1">
						<span class="block truncate font-medium">{u.display_name}</span>
						<span class="block truncate text-xs muted">{u.email}</span>
					</span>
					{#if u.is_admin}
						<span class="rounded-md bg-brand-100 px-2 py-0.5 text-xs font-medium text-brand-700 dark:bg-brand-900/50 dark:text-brand-300">{m.admin_badge()}</span>
					{/if}
					{#if u.totp_enabled}
						<span class="rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-300">2FA</span>
						{#if u.id !== auth.user?.id}
							<button class="btn-ghost p-1.5" aria-label={m.reset_totp()} title={m.reset_totp()} onclick={() => resetTotp(u)}>
								<ShieldOff class="size-4" />
							</button>
						{/if}
					{/if}
					<button
						class="btn-ghost p-1.5 {u.is_admin ? 'text-brand-600' : ''}"
						aria-label={u.is_admin ? m.revoke_admin() : m.make_admin()}
						title={u.is_admin ? m.revoke_admin() : m.make_admin()}
						onclick={() => toggleAdmin(u)}
					>
						<Crown class="size-4" />
					</button>
					{#if u.id !== auth.user?.id}
						<button class="btn-ghost p-1.5" aria-label={m.password_link()} title={m.password_link()} onclick={() => passwordLink(u)}>
							<KeyRound class="size-4" />
						</button>
						<button class="btn-danger p-1.5" aria-label={m.delete()} onclick={() => removeUser(u)}>
							<Trash2 class="size-4" />
						</button>
					{/if}
				</li>
			{/each}
		</ul>
		{#if resetFor}
			<div class="mt-3 rounded-2xl bg-brand-50 p-4 dark:bg-brand-900/30">
				<p class="mb-1 text-sm font-medium">{m.password_link_for({ name: resetFor.name })}</p>
				<p class="mb-2 text-xs muted">{m.password_link_hint()}</p>
				<div class="flex gap-2">
					<input class="input font-mono text-xs" readonly value={resetFor.link} onfocus={(e) => e.currentTarget.select()} />
					<button class="btn-secondary shrink-0" onclick={copyReset}>
						{#if resetCopied}<Check class="size-4" />{m.copied()}{:else}<Copy class="size-4" />{m.copy()}{/if}
					</button>
				</div>
			</div>
		{/if}
	</section>

	{#if info}
		<section class="card space-y-3">
			<div>
				<h2 class="section-title mb-1">{m.services()}</h2>
				<p class="text-sm muted">{m.services_text()}</p>
			</div>
			<dl class="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
				<dt class="font-medium">{m.service_mail()}</dt>
				<dd class="muted break-words">{info.mail ? `${info.mail_from} · ${info.mail_server}` : m.service_off()}</dd>
				<dt class="font-medium">{m.service_sso()}</dt>
				<dd class="muted break-words">
					{info.sso_name ? `${info.sso_name} · ${info.sso_issuer}` : m.service_off()}
					{#if !info.password_login}· {m.password_login_off()}{/if}
				</dd>
				<dt class="font-medium">{m.service_metrics()}</dt>
				<dd class="muted">{info.metrics ? m.service_metrics_on() : m.service_off()}</dd>
			</dl>
			{#if info.mail}
				{#if !info.public_url}<p class="text-sm text-amber-700 dark:text-amber-400">{m.mail_needs_url()}</p>{/if}
				<button class="btn-secondary" disabled={mailBusy} onclick={testMail}><Send class="size-4" />{m.mail_test()}</button>
				{#if mailMsg}<Alert message={mailMsg.text} tone={mailMsg.tone} />{/if}
			{/if}
		</section>
	{/if}

	<InstanceBackup />
</div>
