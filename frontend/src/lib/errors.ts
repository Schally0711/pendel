import { ApiError } from './api';
import { m } from '#lib/paraglide/messages.js';

const KNOWN: Record<string, () => string> = {
	invalid_credentials: m.login_failed,
	too_many_attempts: m.too_many_attempts,
	email_taken: m.email_taken,
	invitation_invalid: m.invite_invalid,
	wrong_password: m.wrong_password,
	valid_from_taken: m.valid_from_taken,
	last_work_model: m.last_work_model,
	invalid_totp: m.invalid_totp,
	totp_required: m.totp_required,
	employment_overlap: m.employment_overlap,
	employment_open_not_last: m.employment_open_not_last,
	employment_end_before_start: m.employment_end_before_start,
	employment_invalid_end: m.employment_invalid_end,
	employment_still_active: m.employment_still_active,
	session_running: m.session_running,
	no_session_running: m.no_session_running,
	invalid_setup_code: m.invalid_setup_code,
	reset_link_invalid: m.reset_link_invalid,
	last_admin: m.last_admin,
	backup_not_pendel: m.backup_not_pendel,
	backup_damaged: m.backup_damaged,
	backup_too_new: m.backup_too_new,
	request_too_large: m.request_too_large,
	sso_failed: m.sso_failed,
	sso_unavailable: m.sso_unavailable,
	sso_expired: m.sso_expired,
	sso_cancelled: m.sso_cancelled,
	sso_no_account: m.sso_no_account,
	sso_email_taken: m.sso_email_taken,
	sso_no_email: m.sso_no_email,
	sso_not_allowed: m.sso_not_allowed,
	sso_setup_needed: m.sso_setup_needed,
	sso_identity_taken: m.sso_identity_taken,
	sso_wrong_account: m.sso_wrong_account,
	last_login_method: m.last_login_method,
	reauth_required: m.reauth_required,
	password_needed: m.password_needed,
	password_login_disabled: m.password_login_disabled,
	registration_closed: m.registration_closed,
	registration_full: m.registration_full,
	account_pending: m.account_pending,
	confirm_link_invalid: m.confirm_link_invalid,
	mail_failed: m.mail_failed,
	nothing_to_report: m.nothing_to_report
};

export function codeText(code: string): string {
	return (Object.hasOwn(KNOWN, code) ? KNOWN[code]() : null) ?? m.error_generic({ code: code.slice(0, 40) });
}

export function errorText(e: unknown): string {
	return codeText(e instanceof ApiError ? e.detail : 'network');
}
