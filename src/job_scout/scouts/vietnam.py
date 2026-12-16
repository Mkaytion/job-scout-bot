"""Vietnam (Ho Chi Minh City & Hanoi) public job scouts."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote_plus

import httpx

from job_scout.models import JobPosting
from job_scout.scouts.base import BaseScout, extract_jsonld_jobs, html_to_text

logger = logging.getLogger(__name__)


class TopDevScout(BaseScout):
    """TopDev public job feed scout for HCMC & Hanoi (strong for Cybersecurity / Tech interns)."""

    name = "topdev"
    API_URL = "https://api.topdev.vn/td/v2/jobs"

    DEFAULT_QUERIES = [
        "security",
        "cybersecurity",
        "intern",
        "mechanical",
        "embedded",
    ]

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        search_terms = queries or self.DEFAULT_QUERIES
        jobs: list[JobPosting] = []
        seen_urls: set[str] = set()

        for query in search_terms[:6]:
            url = f"{self.API_URL}?q={quote_plus(query)}&page=1"
            try:
                resp = await client.get(url, timeout=15.0)
                if resp.status_code >= 400:
                    continue
                payload: dict[str, Any] = resp.json()
            except Exception as exc:
                logger.warning("TopDev query '%s' failed: %s", query, exc)
                continue

            for item in payload.get("data", []):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                job_url = str(item.get("detail_url") or item.get("url") or "").strip()
                if not title or not job_url or job_url in seen_urls:
                    continue
                seen_urls.add(job_url)

                company_obj = item.get("company") or {}
                company = (
                    str(company_obj.get("display_name") or company_obj.get("name") or "Unknown")
                    if isinstance(company_obj, dict)
                    else "Unknown"
                )
                addresses = item.get("addresses") or {}
                if isinstance(addresses, dict):
                    location = str(addresses.get("full_addresses") or addresses.get("address_region_list") or "Vietnam")
                else:
                    location = "Vietnam"

                skills = item.get("skills_arr") or []
                raw_tags = [str(s) for s in skills if isinstance(s, str)]
                desc = html_to_text(str(item.get("content") or item.get("requirements") or ""))

                jobs.append(
                    JobPosting(
                        source="topdev",
                        external_id=str(item.get("id") or ""),
                        title=title,
                        company=company,
                        location=location,
                        url=job_url,
                        description=desc[:4000],
                        raw_tags=raw_tags,
                        posted_at=str(item.get("published", {}).get("date") or "") if isinstance(item.get("published"), dict) else None,
                    )
                )
        return jobs


class GenericJsonLdBoardScout(BaseScout):
    """Configurable scout for any public job listing URL that embeds schema.org/JobPosting JSON-LD."""

    name = "jsonld_board"

    def __init__(self, targets: list[dict[str, str]]) -> None:
        self.targets = targets

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        for target in self.targets:
            url = target.get("url", "").strip()
            label = target.get("source", "web")
            if not url:
                continue
            try:
                resp = await client.get(url, timeout=15.0)
                resp.raise_for_status()
            except Exception as exc:
                logger.warning("JSON-LD board '%s' failed: %s", url, exc)
                continue
            jobs.extend(extract_jsonld_jobs(resp.text, source=label, base_url=url))
        return jobs
