"""Outgoing e-mail via SMTP (PENDEL_SMTP_*): plain text plus simple HTML, German or English."""

import logging
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr
from html import escape

from . import metrics
from .config import get_settings

log = logging.getLogger("uvicorn.error")
TIMEOUT = 20
DEFAULT_PORTS = {"starttls": 587, "tls": 465, "none": 25}


class MailError(Exception):
    """Sending failed; the message is safe to show to an admin."""


@dataclass
class Mail:
    subject: str
    title: str
    paragraphs: list[str]
    button: tuple[str, str] | None = None  # label, link
    facts: list[tuple[str, str]] = field(default_factory=list)  # label, value
    table: list[list[str]] = field(default_factory=list)  # first row = header
    footer: str = ""


def _text(mail: Mail) -> str:
    parts = [mail.title, *mail.paragraphs]
    if mail.facts:
        width = max(len(label) for label, _ in mail.facts) + 2
        parts.append("\n".join(f"{label + ':':<{width}}{value}" for label, value in mail.facts))
    if mail.table:
        widths = [max(len(row[i]) for row in mail.table) for i in range(len(mail.table[0]))]
        rows = [
            "  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip() for row in mail.table
        ]
        parts.append("\n".join(rows))
    if mail.button:
        parts.append(f"{mail.button[0]}:\n{mail.button[1]}")
    if mail.footer:
        parts.append(f"-- \n{mail.footer}")
    return "\n\n".join(parts) + "\n"


def _html(mail: Mail) -> str:
    cell = "padding:6px 10px 6px 0;border-bottom:1px solid #e2e8f0;text-align:left;font-size:14px"
    out = [f'<h1 style="font-size:20px;margin:0 0 16px">{escape(mail.title)}</h1>']
    out += [f'<p style="margin:0 0 14px;line-height:1.5">{escape(p)}</p>' for p in mail.paragraphs]
    if mail.facts:
        rows = "".join(
            f'<tr><td style="{cell};color:#64748b">{escape(label)}</td>'
            f'<td style="{cell};font-weight:600">{escape(value)}</td></tr>'
            for label, value in mail.facts
        )
        out.append(f'<table style="border-collapse:collapse;width:100%;margin:0 0 20px">{rows}</table>')
    if mail.table:
        head, *body = mail.table
        rows = "<tr>" + "".join(f'<th style="{cell};color:#64748b">{escape(c)}</th>' for c in head) + "</tr>"
        for row in body:
            rows += "<tr>" + "".join(f'<td style="{cell}">{escape(c)}</td>' for c in row) + "</tr>"
        out.append(f'<table style="border-collapse:collapse;width:100%;margin:0 0 20px">{rows}</table>')
    if mail.button:
        label, link = escape(mail.button[0]), escape(mail.button[1])
        out.append(
            f'<p style="margin:20px 0"><a href="{link}" style="background:#0f766e;color:#ffffff;'
            f'text-decoration:none;padding:10px 18px;border-radius:10px;display:inline-block">{label}</a></p>'
            f'<p style="margin:0 0 14px;font-size:12px;color:#64748b;word-break:break-all">{link}</p>'
        )
    if mail.footer:
        out.append(f'<p style="margin:24px 0 0;font-size:12px;color:#64748b">{escape(mail.footer)}</p>')
    return (
        '<!doctype html><html><body style="margin:0;background:#f1f5f9;padding:24px 12px;'
        'font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#0f172a">'
        '<div style="max-width:560px;margin:0 auto;background:#ffffff;border-radius:16px;padding:28px">'
        '<div style="font-weight:700;color:#0f766e;margin-bottom:18px">Pendel</div>'
        + "".join(out)
        + "</div></body></html>"
    )


def build(to: str, mail: Mail) -> EmailMessage:
    settings = get_settings()
    msg = EmailMessage()
    msg["Subject"] = mail.subject
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Date"] = formatdate()
    msg["Message-ID"] = make_msgid(domain=parseaddr(settings.smtp_from or "")[1].rpartition("@")[2] or None)
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(_text(mail))
    msg.add_alternative(_html(mail), subtype="html")
    return msg


def _deliver(msg: EmailMessage, to: str) -> None:
    s = get_settings()
    port = s.smtp_port or DEFAULT_PORTS[s.smtp_security]
    context = ssl.create_default_context()
    sender = parseaddr(s.smtp_from or "")[1]
    if s.smtp_security == "tls":
        smtp: smtplib.SMTP = smtplib.SMTP_SSL(s.smtp_host or "", port, timeout=TIMEOUT, context=context)
    else:
        smtp = smtplib.SMTP(s.smtp_host or "", port, timeout=TIMEOUT)
    with smtp:
        if s.smtp_security == "starttls":
            smtp.starttls(context=context)
        if s.smtp_user:
            smtp.login(s.smtp_user, s.secret("smtp_password") or "")
        smtp.send_message(msg, from_addr=sender, to_addrs=[to])


def send(to: str, mail: Mail) -> None:
    """Send one message; raises MailError. Blocking, so call it from a worker thread."""
    if not get_settings().mail_enabled:
        raise MailError("mail_not_configured")
    try:
        _deliver(build(to, mail), to)
    except (OSError, smtplib.SMTPException, ValueError) as e:
        metrics.MAILS.labels("failed").inc()
        reason = f"{type(e).__name__}: {e}"[:300]
        log.warning("Sending an e-mail failed: %s", reason)
        raise MailError(reason) from e
    metrics.MAILS.labels("ok").inc()


def try_send(to: str, mail: Mail) -> bool:
    """For background tasks and optional mails: failures are only logged."""
    try:
        send(to, mail)
    except MailError:
        return False
    return True


# --- messages ---


def _t(locale: str, de: str, en: str) -> str:
    return en if locale == "en" else de


def test_mail(locale: str) -> Mail:
    title = _t(locale, "Der E-Mail-Versand funktioniert", "Sending e-mail works")
    text = _t(
        locale,
        "Diese Testnachricht wurde in der Verwaltung von Pendel ausgelöst.",
        "This test message was triggered in Pendel's administration.",
    )
    return Mail(f"Pendel: {title}", title, [text])


def invitation(locale: str, link: str, days: int) -> Mail:
    title = _t(locale, "Du wurdest zu Pendel eingeladen", "You have been invited to Pendel")
    return Mail(
        title,
        title,
        [
            _t(
                locale,
                "Pendel erfasst Arbeitszeiten im Homeoffice und im Büro. Lege über den Link dein Konto an.",
                "Pendel tracks working time at home and in the office. Use the link to create your account.",
            ),
            _t(
                locale,
                f"Der Link gilt {days} Tage und kann einmal benutzt werden.",
                f"The link is valid for {days} days and works once.",
            ),
        ],
        button=(_t(locale, "Konto anlegen", "Create account"), link),
    )


def password_reset(locale: str, name: str, link: str, hours: int) -> Mail:
    title = _t(locale, "Neues Passwort festlegen", "Set a new password")
    return Mail(
        f"Pendel: {title}",
        title,
        [
            _t(
                locale,
                f"Hallo {name}, für dein Pendel-Konto wurde ein neues Passwort angefordert.",
                f"Hello {name}, a new password was requested for your Pendel account.",
            ),
            _t(
                locale,
                f"Der Link gilt {hours} Stunden. Warst du das nicht, kannst du diese Nachricht ignorieren.",
                f"The link is valid for {hours} hours. If this wasn't you, you can ignore this message.",
            ),
        ],
        button=(_t(locale, "Passwort festlegen", "Set password"), link),
    )


def confirm_registration(locale: str, name: str, link: str) -> Mail:
    title = _t(locale, "E-Mail-Adresse bestätigen", "Confirm your e-mail address")
    return Mail(
        f"Pendel: {title}",
        title,
        [
            _t(
                locale,
                f"Hallo {name}, bitte bestätige deine Adresse. Danach gibt ein Admin dein Konto frei.",
                f"Hello {name}, please confirm your address. An admin then approves your account.",
            ),
            _t(
                locale,
                "Hast du dich nicht registriert, ignoriere diese Nachricht einfach.",
                "If you did not register, simply ignore this message.",
            ),
        ],
        button=(_t(locale, "Adresse bestätigen", "Confirm address"), link),
    )


def already_registered(locale: str, name: str, link: str) -> Mail:
    title = _t(locale, "Du hast schon ein Pendel-Konto", "You already have a Pendel account")
    return Mail(
        title,
        title,
        [
            _t(
                locale,
                f"Hallo {name}, jemand wollte mit deiner Adresse ein neues Konto anlegen. Melde dich einfach "
                "an; falls nötig, kannst du dort ein neues Passwort anfordern.",
                f"Hello {name}, someone tried to register with your address. Just log in; you can request "
                "a new password there if needed.",
            )
        ],
        button=(_t(locale, "Anmelden", "Log in"), link),
    )


def approval_needed(locale: str, name: str, email: str, link: str) -> Mail:
    title = _t(locale, "Neue Registrierung wartet auf Freigabe", "New registration awaits approval")
    return Mail(
        f"Pendel: {title}",
        title,
        [
            _t(
                locale,
                "Prüfe in der Verwaltung, ob du die Person kennst, und gib das Konto frei oder lehne es ab.",
                "Check whether you know this person, then approve or reject the account.",
            )
        ],
        facts=[(_t(locale, "Name", "Name"), name), (_t(locale, "E-Mail", "E-mail"), email)],
        button=(_t(locale, "Verwaltung öffnen", "Open administration"), link),
    )


def approved(locale: str, name: str, link: str) -> Mail:
    title = _t(locale, "Dein Konto ist freigegeben", "Your account has been approved")
    return Mail(
        f"Pendel: {title}",
        title,
        [_t(locale, f"Hallo {name}, du kannst dich jetzt anmelden.", f"Hello {name}, you can log in now.")],
        button=(_t(locale, "Anmelden", "Log in"), link),
    )
