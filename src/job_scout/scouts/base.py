"""Base scout protocol and shared HTML / JSON-LD extraction utilities."""

from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod
from typing import Any
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from job_scout.models import JobPosting

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": "JobScoutBot/0.1 (personal job-alert aggregator; +https://github.com)",
    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
}


class BaseScout(ABC):
    """Interface implemented by every job source adapter."""

    name: str = "base"

    @abstractmethod
    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        """Fetch raw job postings for the given search queries."""


def html_to_text(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return " ".join(soup.get_text(" ", strip=True).split())


def _extract_location_from_jsonld(raw_loc: Any) -> str:
    if isinstance(raw_loc, str):
        return raw_loc
    if isinstance(raw_loc, list):
        parts = [_extract_location_from_jsonld(item) for item in raw_loc]
        return ", ".join(p for p in parts if p)
    if isinstance(raw_loc, dict):
        addr = raw_loc.get("address", raw_loc)
        if isinstance(addr, str):
            return addr
        if isinstance(addr, dict):
            pieces = [
                addr.get("addressLocality", ""),
                addr.get("addressRegion", ""),
                addr.get("addressCountry", ""),
            ]
            return ", ".join(str(p) for p in pieces if p)
    return ""


def _extract_salary_from_jsonld(raw_salary: Any) -> str | None:
    if not isinstance(raw_salary, dict):
        return None
    currency = raw_salary.get("currency", "")
    val = raw_salary.get("value", {})
    if isinstance(val, dict):
        lo = val.get("minValue")
        hi = val.get("maxValue")
        unit = val.get("unitText", "")
        if lo or hi:
            return f"{lo or ''}-{hi or ''} {currency} {unit}".strip()
        single = val.get("value")
        if single:
            return f"{single} {currency} {unit}".strip()
    return None


def extract_jsonld_jobs(html: str, source: str, base_url: str = "") -> list[JobPosting]:
    """Parse schema.org/JobPosting JSON-LD blocks embedded in public job board HTML."""
    soup = BeautifulSoup(html, "html.parser")
    postings: list[JobPosting] = []

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        items: list[dict[str, Any]] = []
        if isinstance(data, dict):
            if "@graph" in data and isinstance(data["@graph"], list):
                items.extend(x for x in data["@graph"] if isinstance(x, dict))
            else:
                items.append(data)
        elif isinstance(data, list):
            items.extend(x for x in data if isinstance(x, dict))

        for item in items:
            item_type = item.get("@type", "")
            if isinstance(item_type, list):
                is_job = "JobPosting" in item_type
            else:
                is_job = item_type == "JobPosting"
            if not is_job:
                continue

            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            if base_url and url:
                url = urljoin(base_url, url)
            if not title or not url:
                continue

            org = item.get("hiringOrganization", {})
            company = org.get("name", "Unknown") if isinstance(org, dict) else str(org or "Unknown")
            location = _extract_location_from_jsonld(item.get("jobLocation"))
            desc = html_to_text(str(item.get("description") or ""))
            salary = _extract_salary_from_jsonld(item.get("baseSalary"))
            posted_at = str(item.get("datePosted") or "") or None
            remote = str(item.get("jobLocationType") or "") or None

            postings.append(
                JobPosting(
                    source=source,
                    external_id=str(item.get("identifier") or ""),
                    title=title,
                    company=str(company).strip() or "Unknown",
                    location=location,
                    url=url,
                    description=desc[:4000],
                    salary=salary,
                    remote_type=remote,
                    posted_at=posted_at,
                )
            )
    return postings
