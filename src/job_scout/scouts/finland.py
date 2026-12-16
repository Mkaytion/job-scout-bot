"""Finland / Helsinki public job board scouts (Duunitori & Työmarkkinatori)."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

from job_scout.models import JobPosting
from job_scout.scouts.base import BaseScout, extract_jsonld_jobs, html_to_text

logger = logging.getLogger(__name__)

_VIETNAMESE_ONLY = re.compile(r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]")


def _filter_nordic_queries(queries: list[str], defaults: list[str], limit: int) -> list[str]:
    cleaned = [q for q in queries if q and not _VIETNAMESE_ONLY.search(q.lower())]
    combined = list(dict.fromkeys(defaults + cleaned))
    return combined[:limit]


class DuunitoriScout(BaseScout):
    """Public Duunitori search scout for Helsinki/Espoo/Vantaa roles."""

    name = "duunitori"

    DEFAULT_QUERIES = [
        "cybersecurity trainee",
        "security intern",
        "mechanical trainee",
        "mechanical intern",
        "summer trainee engineering",
        "tietoturva harjoittelija",
        "mekaniikka harjoittelija",
    ]

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        search_terms = _filter_nordic_queries(queries, self.DEFAULT_QUERIES, limit=10)
        results: list[JobPosting] = []
        seen_urls: set[str] = set()

        for query in search_terms:
            url = f"https://duunitori.fi/tyopaikat?haku={quote_plus(query)}&alue=Helsinki"
            try:
                resp = await client.get(url, timeout=15.0)
                resp.raise_for_status()
            except Exception as exc:
                logger.warning("Duunitori query '%s' failed: %s", query, exc)
                continue

            # Prefer structured JSON-LD if present, fallback to clean HTML cards
            parsed = extract_jsonld_jobs(resp.text, source="duunitori", base_url="https://duunitori.fi")
            if not parsed:
                parsed = self._parse_cards(resp.text)

            for job in parsed:
                if job.url not in seen_urls:
                    seen_urls.add(job.url)
                    results.append(job)

        # Enrich card-only listings that look like entry-level/intern roles so language rules see the full description
        entry_hints = ("intern", "trainee", "harjoittel", "kesätyö", "thesis", "diplomityö", "student", "junior")
        enriched_count = 0
        for job in results:
            if job.description or enriched_count >= 15:
                continue
            if not any(h in job.title.lower() for h in entry_hints):
                continue
            try:
                detail_resp = await client.get(job.url, timeout=12.0)
                if detail_resp.status_code == 200:
                    detail_jobs = extract_jsonld_jobs(detail_resp.text, source="duunitori", base_url="https://duunitori.fi")
                    if detail_jobs and detail_jobs[0].description:
                        job.description = detail_jobs[0].description
                    else:
                        soup = BeautifulSoup(detail_resp.text, "html.parser")
                        body_el = soup.select_one(".description-box, .gtm-apply-clicks, article, main")
                        if body_el:
                            job.description = html_to_text(str(body_el))[:4000]
                    enriched_count += 1
            except Exception as exc:
                logger.debug("Duunitori detail fetch failed for %s: %s", job.url, exc)

        return results

    @staticmethod
    def _parse_cards(html: str) -> list[JobPosting]:
        soup = BeautifulSoup(html, "html.parser")
        jobs: list[JobPosting] = []
        for link in soup.select("a.job-box__hover"):
            href = str(link.get("href") or "").strip()
            if not href:
                continue
            full_url = urljoin("https://duunitori.fi", href)
            title = str(link.get("data-job-title") or link.get_text(" ", strip=True)).strip()
            company = str(link.get("data-company") or "").strip()
            parent = link.find_parent(class_="job-box")
            loc_el = parent.select_one(".job-box__job-location") if parent else None
            location = loc_el.get_text(" ", strip=True).strip(" –-") if loc_el else "Helsinki, Finland"
            if not company and parent:
                comp_el = parent.select_one(".job-box__company-name, img[alt]")
                if comp_el:
                    company = str(comp_el.get("alt") or comp_el.get_text(" ", strip=True)).strip()
            if title:
                jobs.append(
                    JobPosting(
                        source="duunitori",
                        title=title,
                        company=company or "Unknown",
                        location=location or "Helsinki, Finland",
                        url=full_url,
                    )
                )
        return jobs


class TyomarkkinatoriScout(BaseScout):
    """Finland's official Job Market Finland (Työmarkkinatori) public search API."""

    name = "tyomarkkinatori"
    SEARCH_URL = "https://tyomarkkinatori.fi/api/jobpostingfulltext/search/v1/search"

    DEFAULT_QUERIES = [
        "cybersecurity",
        "security trainee",
        "mechanical",
        "mechanical trainee",
        "tietoturva",
        "mekaniikka",
    ]

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        search_terms = _filter_nordic_queries(queries, self.DEFAULT_QUERIES, limit=8)
        jobs: list[JobPosting] = []
        seen_ids: set[str] = set()

        for query in search_terms:
            payload = {
                "query": query,
                "paging": {"pageSize": 25, "pageNumber": 0},
            }
            try:
                resp = await client.post(self.SEARCH_URL, json=payload, timeout=15.0)
                if resp.status_code >= 400:
                    continue
                data: dict[str, Any] = resp.json()
            except Exception as exc:
                logger.warning("Työmarkkinatori query '%s' failed: %s", query, exc)
                continue

            for item in data.get("content", []):
                job_id = str(item.get("id") or "")
                if not job_id or job_id in seen_ids:
                    continue
                seen_ids.add(job_id)

                title = self._pick_localized(item.get("title"))
                desc = self._pick_localized(item.get("jobDescription") or item.get("description"))

                employer = item.get("employer") or {}
                company = "Unknown"
                if isinstance(employer, dict):
                    company = (
                        str(employer.get("name") or "").strip()
                        or self._pick_localized(employer.get("ownerName"))
                        or str(employer.get("ownerOfficeName") or "").split(",")[0].strip()
                        or "Unknown"
                    )

                location = self._extract_location(item.get("location"))
                app_url = self._pick_localized(item.get("applicationUrl"))
                job_url = app_url if app_url.startswith("http") else f"https://tyomarkkinatori.fi/henkiloasiakkaat/avoimet-tyopaikat/{job_id}/en"

                if title:
                    jobs.append(
                        JobPosting(
                            source="tyomarkkinatori",
                            external_id=job_id,
                            title=title,
                            company=company,
                            location=location,
                            url=job_url,
                            description=desc[:4000],
                            posted_at=str(item.get("publishDate") or "") or None,
                        )
                    )
        return jobs

    @classmethod
    def _extract_location(cls, loc_obj: Any) -> str:
        if not isinstance(loc_obj, dict):
            return "Finland"
        municipalities = loc_obj.get("municipalities")
        if isinstance(municipalities, list) and municipalities:
            names = []
            for m in municipalities:
                if isinstance(m, dict):
                    name = cls._pick_localized(m.get("label"))
                    if name:
                        names.append(name)
            if names:
                return ", ".join(dict.fromkeys(names)) + ", Finland"
        addr = loc_obj.get("address")
        if isinstance(addr, dict) and addr.get("postOffice"):
            return f"{str(addr['postOffice']).title()}, Finland"
        return "Finland"

    @staticmethod
    def _pick_localized(field: Any) -> str:
        if isinstance(field, str):
            return field.strip()
        if isinstance(field, dict):
            # Format A: {"values": {"en": "...", "fi": "..."}} or {"values": [{"languageIsoCode": ...}]}
            values = field.get("values")
            if isinstance(values, dict):
                return str(values.get("en") or values.get("fi") or next(iter(values.values()), "")).strip()
            if isinstance(values, list):
                by_lang = {
                    str(v.get("languageIsoCode", "")).lower(): str(v.get("value", ""))
                    for v in values
                    if isinstance(v, dict)
                }
                return (by_lang.get("en") or by_lang.get("fi") or next(iter(by_lang.values()), "")).strip()
            # Format B: {"en": "...", "fi": "..."}
            return str(field.get("en") or field.get("fi") or next(iter(field.values()), "")).strip()
        return ""
