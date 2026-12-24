import { api } from './api.js';
import { getLocale } from '#lib/paraglide/runtime.js';

/** What the login page offers (public, no login needed). */
class LoginOptions {
	password = $state(true);
	sso = $state<string | null>(null);
	registration = $state(false);
	passwordReset = $state(false);
	loaded = $state(false);

	async load(): Promise<void> {
		const r = await api.get<{ password: boolean; sso: string | null; registration: boolean; password_reset: boolean }>(
			'/auth/options'
		);
		this.password = r.password;
		this.sso = r.sso;
		this.registration = r.registration;
		this.passwordReset = r.password_reset;
		this.loaded = true;
	}
}

export const loginOptions = new LoginOptions();

/** Hand the browser over to the single sign-on provider. */
export async function startSso(
	mode: 'login' | 'invite' | 'link' | 'reauth',
	extra: { invitation?: string; password?: string; totp?: string | null } = {}
): Promise<void> {
	const { url } = await api.post<{ url: string }>('/auth/oidc/start', { mode, locale: getLocale(), ...extra });
	location.assign(url);
}
