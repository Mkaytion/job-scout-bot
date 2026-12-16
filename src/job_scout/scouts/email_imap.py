"""Gmail IMAP email-alert ingester for Aalto JobTeaser, LinkedIn, Indeed, and regional boards."""

from __future__ import annotations

import email
import imaplib
import logging
import re
from email.header import decode_header
from email.message import Message
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup

from job_scout.config import Settings
from job_scout.models import JobPosting
from job_scout.scouts.base import BaseScout

logger = logging.getLogger(__name__)

# Tracking query params stripped while preserving job identifiers (e.g. `jk` on Indeed)
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "trk", "trkEmail", "lipi", "midToken", "midSig", "refId", "trackingId",
    "otpToken", "eid", "eBP", "from", "tk",
}

_IGNORE_LINK_TEXT = {
    "unsubscribe", "manage alerts", "settings", "privacy", "help", "view all jobs",
    "see all jobs", "see more jobs", "sign in", "log in", "update preferences",
    "hủy đăng ký", "peruuta tilaus",
}


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    decoded_parts = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            decoded_parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            decoded_parts.append(chunk)
    return "".join(decoded_parts).strip()


def _clean_url(raw_url: str) -> str:
    parsed = urlparse(raw_url.strip())
    if parsed.scheme not in ("http", "https"):
        return ""
    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    return urlunparse(parsed._replace(query=urlencode(filtered_qs), fragment=""))


def _classify_email_source(sender: str, subject: str, body: str) -> str:
    combined = f"{sender} {subject} {body[:1000]}".lower()
    if "jobteaser" in combined or "aalto" in combined and "jobteaser" in combined:
        return "email:jobteaser"
    if "linkedin.com" in combined or "jobalerts-noreply@linkedin" in combined:
        return "email:linkedin"
    if "indeed.com" in combined or "indeedemail" in combined:
        return "email:indeed"
    if "duunitori.fi" in combined:
        return "email:duunitori"
    if "oikotie.fi" in combined:
        return "email:oikotie"
    if "vietnamworks" in combined:
        return "email:vietnamworks"
    if "itviec" in combined:
        return "email:itviec"
    return "email:generic"


def _is_job_link(url: str, source: str) -> bool:
    lower = url.lower()
    if any(skip in lower for skip in ("unsubscribe", "preferences", "privacy", "help.", "mailto:", "/settings")):
        return False
    if source == "email:jobteaser":
        return "jobteaser.com" in lower and any(tok in lower for tok in ("/job-offers/", "/offers/", "/jobs/"))
    if source == "email:linkedin":
        return "linkedin.com" in lower and any(tok in lower for tok in ("/jobs/view/", "/comm/jobs/view/"))
    if source == "email:indeed":
        return "indeed" in lower and any(tok in lower for tok in ("/viewjob", "/rc/clk", "jk="))
    # Generic heuristic for other job alert emails
    return any(tok in lower for tok in ("/job", "/jobs/", "/offer", "/tyopaik", "/viec-lam", "/career", "/position"))


def _guess_company_and_location(context: str, title: str) -> tuple[str, str]:
    cleaned = context.replace(title, "").strip(" -|•·\n\t")
    parts = [p.strip() for p in re.split(r"\s*[•·|—–]\s*|\s+-\s+|\n+", cleaned) if p.strip()]
    company = parts[0][:80] if len(parts) >= 1 else "Unknown"
    location = parts[1][:80] if len(parts) >= 2 else ""
    return company, location


def parse_alert_email(
    sender: str,
    subject: str,
    html_body: str = "",
    text_body: str = "",
) -> list[JobPosting]:
    """Pure parser converting a job-alert email (JobTeaser, LinkedIn, Indeed, etc.) into JobPostings."""
    source = _classify_email_source(sender, subject, html_body or text_body)
    postings: list[JobPosting] = []
    seen_urls: set[str] = set()

    if html_body:
        soup = BeautifulSoup(html_body, "html.parser")
        for anchor in soup.find_all("a", href=True):
            href = _clean_url(str(anchor["href"]))
            if not href or href in seen_urls or not _is_job_link(href, source):
                continue

            link_text = " ".join(anchor.get_text(" ", strip=True).split())
            if len(link_text) < 4 or link_text.lower() in _IGNORE_LINK_TEXT:
                continue

            parent_block = anchor.find_parent(["tr", "td", "div", "li", "p"])
            context = " ".join(parent_block.get_text(" ", strip=True).split()) if parent_block else link_text
            company, location = _guess_company_and_location(context, link_text)

            seen_urls.add(href)
            postings.append(
                JobPosting(
                    source=source,
                    title=link_text[:160],
                    company=company,
                    location=location,
                    url=href,
                    description=f"Email Subject: {subject}\n{context}"[:2000],
                )
            )

    # Fallback for plain-text alert emails
    if not postings and text_body:
        url_pattern = re.compile(r"https?://[^\s<>\"')]+")
        lines = [ln.strip() for ln in text_body.splitlines() if ln.strip()]
        for idx, line in enumerate(lines):
            for match in url_pattern.findall(line):
                href = _clean_url(match)
                if not href or href in seen_urls or not _is_job_link(href, source):
                    continue
                title = lines[idx - 1] if idx > 0 else subject
                context = " ".join(lines[max(0, idx - 2) : min(len(lines), idx + 2)])
                company, location = _guess_company_and_location(context, title)
                seen_urls.add(href)
                postings.append(
                    JobPosting(
                        source=source,
                        title=title[:160],
                        company=company,
                        location=location,
                        url=href,
                        description=f"Email Subject: {subject}\n{context}"[:2000],
                    )
                )

    return postings


def _extract_email_bodies(msg: Message) -> tuple[str, str]:
    html_parts: list[str] = []
    text_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            disposition = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disposition:
                continue
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/html":
                html_parts.append(decoded)
            elif ctype == "text/plain":
                text_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
            else:
                text_parts.append(decoded)

    return "\n".join(html_parts), "\n".join(text_parts)


class EmailAlertScout(BaseScout):
    """Reads unread job-alert emails from a dedicated Gmail IMAP inbox."""

    name = "email_imap"

    def __init__(self, settings: Settings, mark_seen: bool = False) -> None:
        self.settings = settings
        self.mark_seen = mark_seen

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        if not self.settings.imap_configured:
            return []
        return self.fetch_sync()

    def fetch_sync(self, limit: int = 30) -> list[JobPosting]:
        postings: list[JobPosting] = []
        mail: imaplib.IMAP4_SSL | None = None
        try:
            mail = imaplib.IMAP4_SSL(self.settings.imap_host, self.settings.imap_port)
            mail.login(self.settings.imap_user, self.settings.imap_password)
            mail.select(self.settings.imap_folder)

            status, data = mail.search(None, self.settings.imap_search_criteria)
            if status != "OK" or not data or not data[0]:
                return []

            msg_ids = data[0].split()[-limit:]
            for msg_id in msg_ids:
                fetch_cmd = "(RFC822)" if self.mark_seen else "(BODY.PEEK[])"
                res, msg_data = mail.fetch(msg_id, fetch_cmd)
                if res != "OK" or not msg_data:
                    continue
                raw_bytes = next((part[1] for part in msg_data if isinstance(part, tuple)), None)
                if not raw_bytes:
                    continue
                msg = email.message_from_bytes(raw_bytes)
                sender = _decode_mime_header(msg.get("From"))
                subject = _decode_mime_header(msg.get("Subject"))
                # Skip non-job personal emails when scanning a general INBOX
                if (
                    self.settings.imap_folder.upper() == "INBOX"
                    and _classify_email_source(sender, subject, "") == "email:generic"
                    and not any(
                        kw in f"{sender} {subject}".lower()
                        for kw in ("job alert", "new jobs", "työpaik", "việc làm", "career", "hiring", "intern")
                    )
                ):
                    continue
                html_body, text_body = _extract_email_bodies(msg)
                postings.extend(parse_alert_email(sender, subject, html_body, text_body))
        except Exception as exc:
            logger.warning("IMAP email ingestion failed: %s", exc)
        finally:
            if mail is not None:
                try:
                    mail.logout()
                except Exception:
                    pass
        return postings
