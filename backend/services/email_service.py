"""
SMTP-based email delivery service and clean HTML + plain-text template builders
for Support Request notifications and Automatic Chat Transcript emails.
Never hardcodes credentials or exposes secrets in logs.
"""
import html
import logging
import re
import smtplib
from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from backend.config import settings

logger = logging.getLogger(__name__)


def sanitize_email_url(raw_url: str) -> str:
    """Allow only absolute http:// or https:// URLs; reject javascript:, data:, etc."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return url


def _render_inline_markdown_email(escaped_line: str) -> str:
    """Convert inline Markdown (code, bold, italic, images, links, bare URLs) on an HTML-escaped line."""
    # 1. Inline code
    code_tokens: List[str] = []

    def _repl_code(m):
        idx = len(code_tokens)
        code_tokens.append(
            f'<code style="background:#f1f5f9;padding:2px 5px;border-radius:4px;font-family:monospace;font-size:13px;">{m.group(1)}</code>'
        )
        return f"@@CODETOK{idx}@@"

    s = re.sub(r"`([^`\n]+)`", _repl_code, escaped_line)

    # 2. Bold & italic
    s = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"<em>\1</em>", s)

    # 3. Markdown images ![alt](url) -> placeholder
    img_tokens: List[str] = []

    def _repl_img(m):
        alt_txt = (m.group(1) or "Documentation screenshot").strip()
        safe_url = sanitize_email_url(html.unescape(m.group(2)))
        if not safe_url:
            return ""
        safe_esc = html.escape(safe_url, quote=True)
        idx = len(img_tokens)
        img_tokens.append(
            f'<div style="margin:10px 0;">'
            f'<a href="{safe_esc}" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">'
            f'<img src="{safe_esc}" alt="{alt_txt}" style="max-width:100%;height:auto;border-radius:6px;border:1px solid #e2e8f0;display:block;" />'
            f"</a>"
            f'<div style="font-size:12px;margin-top:4px;"><a href="{safe_esc}" target="_blank" rel="noopener noreferrer" style="color:#279BD7;">View screenshot: {alt_txt}</a></div>'
            f"</div>"
        )
        return f"@@IMGTOK{idx}@@"

    s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", _repl_img, s)

    # 4. Markdown links [label](url) -> placeholder
    link_tokens: List[str] = []

    def _repl_link(m):
        label = m.group(1).strip() or "Link"
        safe_url = sanitize_email_url(html.unescape(m.group(2)))
        if not safe_url:
            return label
        safe_esc = html.escape(safe_url, quote=True)
        idx = len(link_tokens)
        link_tokens.append(
            f'<a href="{safe_esc}" target="_blank" rel="noopener noreferrer" style="color:#279BD7;text-decoration:underline;">{label}</a>'
        )
        return f"@@LINKTOK{idx}@@"

    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", _repl_link, s)

    # 5. Bare http(s) URLs
    def _repl_bare(m):
        raw = m.group(0)
        trailing = ""
        while raw and raw[-1] in ".,;:!?)":
            trailing = raw[-1] + trailing
            raw = raw[:-1]
        safe_url = sanitize_email_url(html.unescape(raw))
        if not safe_url:
            return m.group(0)
        safe_esc = html.escape(safe_url, quote=True)
        return f'<a href="{safe_esc}" target="_blank" rel="noopener noreferrer" style="color:#279BD7;text-decoration:underline;">{raw}</a>{trailing}'

    s = re.sub(r"https?://[^\s<>\"']+", _repl_bare, s)

    for i, tok in enumerate(link_tokens):
        s = s.replace(f"@@LINKTOK{i}@@", tok)
    for i, tok in enumerate(img_tokens):
        s = s.replace(f"@@IMGTOK{i}@@", tok)
    for i, tok in enumerate(code_tokens):
        s = s.replace(f"@@CODETOK{i}@@", tok)
    return s


def render_markdown_to_email_html(raw_text: str) -> str:
    """
    Safely render chatbot Markdown into email-compatible HTML.
    Escapes all raw HTML first to prevent XSS/script injection.
    """
    if not raw_text:
        return ""
    lines = html.escape(raw_text.replace("\r\n", "\n")).split("\n")
    out: List[str] = []
    list_type: Optional[str] = None  # "ul" | "ol"

    def close_list():
        nonlocal list_type
        if list_type:
            out.append(f"</{list_type}>")
            list_type = None

    for idx, raw_line in enumerate(lines):
        trimmed = raw_line.strip()
        if not trimmed:
            # Keep list open if next non-empty line continues same list
            if list_type:
                nxt = idx + 1
                while nxt < len(lines) and not lines[nxt].strip():
                    nxt += 1
                if nxt < len(lines):
                    nt = lines[nxt].strip()
                    if (list_type == "ol" and re.match(r"^\d+\.\s+", nt)) or (
                        list_type == "ul" and re.match(r"^[-*]\s+", nt)
                    ):
                        continue
            close_list()
            continue

        # Headings: #, ##, ###, ####
        hm = re.match(r"^(#{1,4})\s+(.+)$", trimmed)
        if hm:
            close_list()
            lvl = min(4, max(3, len(hm.group(1)) + 1))
            out.append(
                f'<h{lvl} style="margin:12px 0 6px;font-size:{16 if lvl == 3 else 14}px;color:#0f172a;">'
                f"{_render_inline_markdown_email(hm.group(2))}</h{lvl}>"
            )
            continue

        # Blockquote: > Quote
        bq = re.match(r"^&gt;\s+(.+)$", trimmed)
        if bq:
            close_list()
            out.append(
                '<blockquote style="margin:8px 0;padding:8px 12px;border-left:3px solid #279BD7;background:#f1f5f9;color:#334155;">'
                f"{_render_inline_markdown_email(bq.group(1))}</blockquote>"
            )
            continue

        # Unordered list
        ulm = re.match(r"^[-*]\s+(.+)$", trimmed)
        if ulm:
            if list_type != "ul":
                close_list()
                list_type = "ul"
                out.append('<ul style="margin:6px 0 10px;padding-left:20px;">')
            out.append(f'<li style="margin:4px 0;">{_render_inline_markdown_email(ulm.group(1))}</li>')
            continue

        # Ordered list
        olm = re.match(r"^(\d+)\.\s+(.+)$", trimmed)
        if olm:
            if list_type != "ol":
                close_list()
                list_type = "ol"
                start_num = int(olm.group(1))
                start_attr = f' start="{start_num}"' if start_num > 1 else ""
                out.append(f'<ol style="margin:6px 0 10px;padding-left:20px;"{start_attr}>')
            out.append(f'<li style="margin:4px 0;">{_render_inline_markdown_email(olm.group(2))}</li>')
            continue

        close_list()
        out.append(f'<p style="margin:6px 0;line-height:1.55;">{_render_inline_markdown_email(trimmed)}</p>')

    close_list()
    return "".join(out)


class SMTPNotConfiguredError(RuntimeError):
    """Raised when SMTP_HOST / SMTP_FROM_EMAIL are not configured for real delivery."""


class EmailService:
    """Clean SMTP sender supporting multipart HTML + plain-text emails with timeouts."""

    def is_configured(self) -> bool:
        host = (settings.smtp_host or "").strip().lower()
        from_email = (settings.smtp_from_email or "").strip()
        if not host or host in ("smtp.example.com", "example.com", "localhost.invalid"):
            return False
        if not from_email or "example.com" in from_email.lower():
            return False
        return True

    def send_email(
        self,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> None:
        """Send a multipart/alternative HTML + plain-text email via SMTP."""
        if not self.is_configured():
            raise SMTPNotConfiguredError(
                "SMTP is not configured (set SMTP_HOST and SMTP_FROM_EMAIL in .env)."
            )

        from_email = settings.smtp_from_email.strip()
        from_name = (settings.smtp_from_name or "XylusThemes Support").strip()

        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = f"{from_name} <{from_email}>"
        msg["To"] = to_email.strip()

        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        msg.attach(MIMEText(html_body, "html", "utf-8"))

        timeout = int(getattr(settings, "smtp_timeout_seconds", 15) or 15)
        port = int(getattr(settings, "smtp_port", 587) or 587)
        host = settings.smtp_host.strip()

        with smtplib.SMTP(host, port, timeout=timeout) as server:
            server.ehlo()
            if getattr(settings, "smtp_use_tls", True):
                server.starttls()
                server.ehlo()
            username = (settings.smtp_username or "").strip()
            password = settings.smtp_password or ""
            if username and password:
                server.login(username, password)
            server.sendmail(from_email, [to_email.strip()], msg.as_string())


def build_support_notification_email(
    website_name: str,
    reference_id: str,
    customer_name: str,
    customer_email: str,
    plugin_name: str,
    subject: str,
    description: str,
    session_id: str,
    created_at: Optional[datetime] = None,
) -> Tuple[str, str, str]:
    """Return (email_subject, html_body, text_body) for a new human support request."""
    ts = (created_at or datetime.utcnow()).strftime("%Y-%m-%d %H:%M UTC")
    email_subject = f"[{reference_id}] New Support Request — {plugin_name}: {subject}"

    text_body = (
        f"New Support Request — {website_name}\n"
        f"{'=' * 50}\n"
        f"Reference ID: {reference_id}\n"
        f"Submitted At: {ts}\n"
        f"Status: open\n"
        f"Customer Name: {customer_name}\n"
        f"Customer Email: {customer_email}\n"
        f"Plugin: {plugin_name}\n"
        f"Session Ref: {session_id}\n"
        f"Subject: {subject}\n\n"
        f"Description:\n{description}\n"
    )

    esc = html.escape
    html_body = f"""<!DOCTYPE html>
<html><body style="font-family:Arial,sans-serif;color:#1e293b;line-height:1.5;margin:0;padding:20px;background:#f8fafc;">
  <div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;">
    <div style="background:#279BD7;color:#ffffff;padding:16px 24px;">
      <h2 style="margin:0;font-size:18px;">New Support Request ({esc(reference_id)})</h2>
      <p style="margin:4px 0 0;font-size:13px;opacity:0.95;">{esc(website_name)} AI Support Escalation</p>
    </div>
    <div style="padding:20px 24px;">
      <table style="width:100%;border-collapse:collapse;font-size:14px;">
        <tr><td style="padding:6px 0;color:#64748b;width:140px;">Reference ID</td><td style="padding:6px 0;font-weight:600;">{esc(reference_id)}</td></tr>
        <tr><td style="padding:6px 0;color:#64748b;">Customer</td><td style="padding:6px 0;">{esc(customer_name)} &lt;{esc(customer_email)}&gt;</td></tr>
        <tr><td style="padding:6px 0;color:#64748b;">Plugin</td><td style="padding:6px 0;">{esc(plugin_name)}</td></tr>
        <tr><td style="padding:6px 0;color:#64748b;">Subject</td><td style="padding:6px 0;font-weight:600;">{esc(subject)}</td></tr>
        <tr><td style="padding:6px 0;color:#64748b;">Submitted</td><td style="padding:6px 0;">{esc(ts)}</td></tr>
        <tr><td style="padding:6px 0;color:#64748b;">Session Ref</td><td style="padding:6px 0;">{esc(session_id)}</td></tr>
      </table>
      <div style="margin-top:16px;padding:14px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;white-space:pre-wrap;font-size:14px;">{esc(description)}</div>
    </div>
  </div>
</body></html>"""

    return email_subject, html_body, text_body


def build_transcript_email(
    website_name: str,
    recipient_role: str,  # "customer" | "support"
    session_id: str,
    customer_name: Optional[str],
    customer_email: Optional[str],
    started_at: Optional[datetime],
    ended_at: Optional[datetime],
    messages: List[Dict[str, Any]],
    support_reference_id: Optional[str] = None,
) -> Tuple[str, str, str]:
    """
    Build clean HTML + plain-text complete chat transcript email.
    Strictly excludes JWTs, API keys, system prompts, and internal metadata.
    """
    start_str = started_at.strftime("%Y-%m-%d %H:%M UTC") if started_at else "N/A"
    end_str = ended_at.strftime("%Y-%m-%d %H:%M UTC") if ended_at else "N/A"
    cname = (customer_name or "").strip() or "Website Visitor"
    cemail = (customer_email or "").strip() or "Not provided"

    if recipient_role == "support":
        email_subject = f"[{website_name}] Chat Transcript — {cname} ({session_id})"
        intro_text = f"A chat conversation with {cname} on {website_name} has concluded. Complete transcript below."
    else:
        email_subject = f"Your {website_name} Chat Transcript"
        intro_text = f"Hi {cname}, thank you for chatting with {website_name}. Here is a copy of your conversation."

    text_lines = [
        f"{website_name} — Chat Transcript",
        "=" * 50,
        intro_text,
        "",
        f"Visitor Name: {cname}",
        f"Visitor Email: {cemail}",
        f"Conversation Started: {start_str}",
        f"Conversation Ended: {end_str}",
        f"Session Reference: {session_id}",
    ]
    if support_reference_id:
        text_lines.append(f"Support Reference ID: {support_reference_id}")
    text_lines.extend(["", "Messages:", "-" * 50])

    esc = html.escape
    html_msgs = []
    for m in messages:
        role_raw = (m.get("role") or "user").lower()
        sender = "You" if role_raw == "user" else f"{website_name} AI Assistant"
        ts_val = m.get("created_at")
        ts_str = ts_val.strftime("%Y-%m-%d %H:%M UTC") if isinstance(ts_val, datetime) else str(ts_val or "")
        content = (m.get("content") or "").strip()
        text_lines.append(f"[{ts_str}] {sender}:")
        text_lines.append(content)

        # Render Markdown safely to HTML
        body_html = render_markdown_to_email_html(content)

        # Append structured doc_images (inline clickable + fallback link) if not already embedded
        doc_images = m.get("doc_images") or []
        img_blocks = []
        for im in doc_images:
            if not isinstance(im, dict):
                continue
            safe_u = sanitize_email_url(im.get("url") or "")
            if not safe_u or safe_u in content:
                continue
            alt_t = esc((im.get("alt") or "Documentation screenshot").strip())
            safe_e = esc(safe_u, quote=True)
            img_blocks.append(
                f'<div style="margin:10px 0;">'
                f'<a href="{safe_e}" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">'
                f'<img src="{safe_e}" alt="{alt_t}" style="max-width:100%;height:auto;border-radius:6px;border:1px solid #e2e8f0;display:block;" />'
                f"</a>"
                f'<div style="font-size:12px;margin-top:4px;"><a href="{safe_e}" target="_blank" rel="noopener noreferrer" style="color:#279BD7;">View screenshot: {alt_t}</a></div>'
                f"</div>"
            )
            text_lines.append(f"  [Screenshot: {im.get('alt') or 'Documentation screenshot'}] {safe_u}")

        # Append clickable helpful_resources links
        resources = m.get("helpful_resources") or []
        res_links_html = []
        for res_item in resources:
            if not isinstance(res_item, dict):
                continue
            safe_u = sanitize_email_url(res_item.get("url") or "")
            if not safe_u:
                continue
            r_title = esc((res_item.get("title") or "Official Documentation").strip())
            safe_e = esc(safe_u, quote=True)
            res_links_html.append(
                f'<div style="margin:3px 0;"><a href="{safe_e}" target="_blank" rel="noopener noreferrer" style="color:#279BD7;text-decoration:underline;font-size:13px;">&#8599; {r_title}</a></div>'
            )
            text_lines.append(f"  Resource: {res_item.get('title') or 'Official Documentation'} - {safe_u}")

        resources_section = (
            '<div style="margin-top:10px;padding-top:8px;border-top:1px solid #e2e8f0;">'
            '<div style="font-size:12px;font-weight:600;color:#475569;margin-bottom:4px;">Helpful Resources</div>'
            + "".join(res_links_html)
            + "</div>"
            if res_links_html
            else ""
        )

        text_lines.append("")

        bg = "#e8f4fc" if role_raw == "user" else "#f8fafc"
        border = "#bae6fd" if role_raw == "user" else "#e2e8f0"
        html_msgs.append(
            f'<div style="margin-bottom:14px;padding:14px 16px;background:{bg};border:1px solid {border};border-radius:8px;">'
            f'<div style="font-size:12px;color:#475569;margin-bottom:6px;"><strong>{esc(sender)}</strong> &middot; {esc(ts_str)}</div>'
            f'<div style="font-size:14px;color:#0f172a;">{body_html}{"".join(img_blocks)}{resources_section}</div>'
            f"</div>"
        )

    support_row = (
        f'<tr><td style="padding:4px 0;color:#64748b;">Support Ref ID</td><td style="padding:4px 0;font-weight:600;">{esc(support_reference_id)}</td></tr>'
        if support_reference_id
        else ""
    )

    html_body = f"""<!DOCTYPE html>
<html><body style="font-family:Arial,sans-serif;color:#1e293b;line-height:1.5;margin:0;padding:20px;background:#f8fafc;">
  <div style="max-width:680px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;">
    <div style="background:#279BD7;color:#ffffff;padding:16px 24px;">
      <h2 style="margin:0;font-size:18px;">{esc(website_name)} — Chat Transcript</h2>
    </div>
    <div style="padding:20px 24px;">
      <p style="margin-top:0;font-size:14px;">{esc(intro_text)}</p>
      <table style="width:100%;border-collapse:collapse;font-size:13px;margin-bottom:16px;">
        <tr><td style="padding:4px 0;color:#64748b;width:150px;">Customer</td><td style="padding:4px 0;">{esc(cname)} ({esc(cemail)})</td></tr>
        <tr><td style="padding:4px 0;color:#64748b;">Started</td><td style="padding:4px 0;">{esc(start_str)}</td></tr>
        <tr><td style="padding:4px 0;color:#64748b;">Ended</td><td style="padding:4px 0;">{esc(end_str)}</td></tr>
        <tr><td style="padding:4px 0;color:#64748b;">Session Ref</td><td style="padding:4px 0;">{esc(session_id)}</td></tr>
        {support_row}
      </table>
      {''.join(html_msgs)}
    </div>
  </div>
</body></html>"""

    return email_subject, html_body, "\n".join(text_lines)


email_service = EmailService()
