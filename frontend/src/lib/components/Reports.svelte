<script lang="ts">
	import { onMount } from 'svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { api } from '#lib/api.js';
	import { auth } from '#lib/session.svelte.js';
	import { codeText, errorText } from '#lib/errors.js';
	import { instance } from '#lib/instance.svelte.js';
	import type { MailTestResult, User } from '#lib/types.js';
	import Alert from './Alert.svelte';
	import { Send } from '@lucide/svelte';

	let busy = $state(false);
	let status = $state<{ text: string; tone: 'error' | 'success' } | null>(null);
	onMount(() => instance.load());

	async function change(e: Event & { currentTarget: HTMLInputElement }, key: 'weekly_report' | 'share_metrics') {
		const box = e.currentTarget;
		status = null;
		try {
			auth.set(await api.patch<User>('/me', { [key]: box.checked }));
		} catch (err) {
			box.checked = !box.checked;
			status = { text: errorText(err), tone: 'error' };
		}
	}

	async function sendNow() {
		busy = true;
		status = null;
		try {
			const r = await api.post<MailTestResult>('/me/weekly-report/send');
			status = r.ok
				? { text: m.mail_sent_to({ to: r.to }), tone: 'success' }
				: { text: codeText(r.error ?? 'mail_failed'), tone: 'error' };
		} catch (err) {
			status = { text: errorText(err), tone: 'error' };
		} finally {
			busy = false;
		}
	}
</script>

<section class="card space-y-4">
	<h2 class="section-title">{m.notifications()}</h2>
	<label class="flex items-start gap-3 text-sm">
		<input
			type="checkbox"
			class="mt-0.5 size-4 accent-brand-600"
			checked={auth.user?.weekly_report}
			disabled={!instance.mail && !auth.user?.weekly_report}
			onchange={(e) => change(e, 'weekly_report')}
		/>
		<span>
			<span class="block font-medium">{m.weekly_report()}</span>
			<span class="muted">{instance.mail ? m.weekly_report_text({ email: auth.user?.email ?? '' }) : m.weekly_report_no_mail()}</span>
		</span>
	</label>
	{#if instance.mail}
		<button class="btn-secondary" disabled={busy} onclick={sendNow}><Send class="size-4" />{m.weekly_report_now()}</button>
	{/if}
	<label class="flex items-start gap-3 text-sm">
		<input
			type="checkbox"
			class="mt-0.5 size-4 accent-brand-600"
			checked={auth.user?.share_metrics}
			onchange={(e) => change(e, 'share_metrics')}
		/>
		<span>
			<span class="block font-medium">{m.share_metrics()}</span>
			<span class="muted">{m.share_metrics_text()}</span>
		</span>
	</label>
	{#if status}<Alert message={status.text} tone={status.tone} />{/if}
</section>
