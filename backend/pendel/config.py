from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables prefixed with PENDEL_."""

    model_config = SettingsConfigDict(env_prefix="PENDEL_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./data")
    database_url: str | None = None
    # Directory with the built SvelteKit SPA; served at / when it exists.
    static_dir: Path = Path("../frontend/build")
    # Secure flag of the session cookie. Unset = automatic: secure when the request came in via
    # HTTPS (behind a proxy this needs PENDEL_FORWARDED_ALLOW_IPS so the scheme is known).
    secure_cookies: bool | None = None
    # Default for the public address (e.g. a Cloudflare tunnel); admins can override it in the UI.
    public_url: str | None = None
    # One-time code for creating the first (admin) account. Random and written to
    # <data_dir>/setup-code while no user exists, unless set here (e.g. for automated installs).
    setup_token: str | None = None

    # Prometheus metrics at /metrics; off (404) without a token.
    metrics_token: str | None = None
    metrics_token_file: Path | None = None

    # Turning password login off only takes effect while single sign-on is configured.
    password_login: bool = True
    # Single sign-on via OpenID Connect; on when issuer and client ID are set.
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_client_secret_file: Path | None = None
    oidc_name: str = "SSO"  # label of the login button
    oidc_scopes: str = "openid email profile"
    oidc_auto_provision: bool = False  # create accounts for unknown people without an invitation
    oidc_groups_claim: str = "groups"
    oidc_allowed_group: str | None = None  # only members may log in via SSO
    oidc_admin_group: str | None = None  # membership decides about admin rights on every SSO login

    # Outgoing e-mail; on when host and sender address are set.
    smtp_host: str | None = None
    smtp_port: int | None = None  # default: 587 (starttls), 465 (tls), 25 (none)
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_password_file: Path | None = None
    smtp_from: str | None = None  # "pendel@example.com" or "Pendel <pendel@example.com>"

    def secret(self, name: str) -> str | None:
        """Value of a secret given directly or via `<name>_file` (Docker secrets, systemd credentials)."""
        file: Path | None = getattr(self, f"{name}_file")
        if file is not None:
            return file.read_text().strip() or None
        return getattr(self, name) or None

    @property
    def oidc_enabled(self) -> bool:
        return bool(self.oidc_issuer and self.oidc_client_id)

    @property
    def password_login_enabled(self) -> bool:
        return self.password_login or not self.oidc_enabled

    @property
    def mail_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def effective_database_url(self) -> str:
        return self.database_url or f"sqlite:///{self.data_dir / 'pendel.db'}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
