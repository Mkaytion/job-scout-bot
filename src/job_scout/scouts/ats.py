"""Public JSON ATS scouts for Greenhouse, Lever, and Ashby career boards."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from typing import Any

import httpx

from job_scout.models import JobPosting
from job_scout.scouts.base import BaseScout, html_to_text

logger = logging.getLogger(__name__)


class GreenhouseScout(BaseScout):
    name = "greenhouse"

    def __init__(self, boards: list[dict[str, str]]) -> None:
        self.boards = boards

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        for board in self.boards:
            slug = board.get("slug", "").strip()
            label = board.get("label", slug)
            if not slug:
                continue
            url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
            try:
                resp = await client.get(url, timeout=15.0)
                if resp.status_code == 404:
                    continue
                resp.raise_for_status()
                payload: dict[str, Any] = resp.json()
            except Exception as exc:
                logger.warning("Greenhouse board '%s' failed: %s", slug, exc)
                continue

            for item in payload.get("jobs", []):
                title = str(item.get("title") or "").strip()
                job_url = str(item.get("absolute_url") or "").strip()
                if not title or not job_url:
                    continue
                loc_obj = item.get("location") or {}
                location = str(loc_obj.get("name") or "") if isinstance(loc_obj, dict) else ""
                desc = html_to_text(str(item.get("content") or ""))
                jobs.append(
                    JobPosting(
                        source=f"greenhouse:{slug}",
                        external_id=str(item.get("id") or ""),
                        title=title,
                        company=label,
                        location=location,
                        url=job_url,
                        description=desc[:4000],
                        posted_at=str(item.get("updated_at") or "") or None,
                    )
                )
        return jobs


class LeverScout(BaseScout):
    name = "lever"

    def __init__(self, boards: list[dict[str, str]]) -> None:
        self.boards = boards

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        for board in self.boards:
            slug = board.get("slug", "").strip()
            label = board.get("label", slug)
            if not slug:
                continue
            url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
            try:
                resp = await client.get(url, timeout=15.0)
                if resp.status_code == 404:
                    continue
                resp.raise_for_status()
                items: list[dict[str, Any]] = resp.json()
            except Exception as exc:
                logger.warning("Lever board '%s' failed: %s", slug, exc)
                continue

            for item in items:
                title = str(item.get("text") or "").strip()
                job_url = str(item.get("hostedUrl") or "").strip()
                if not title or not job_url:
                    continue
                cats = item.get("categories") or {}
                location = str(cats.get("location") or "")
                commitment = str(cats.get("commitment") or "")
                desc = html_to_text(str(item.get("descriptionPlain") or item.get("description") or ""))
                jobs.append(
                    JobPosting(
                        source=f"lever:{slug}",
                        external_id=str(item.get("id") or ""),
                        title=title,
                        company=label,
                        location=location,
                        url=job_url,
                        description=desc[:4000],
                        raw_tags=[t for t in [commitment, str(cats.get("team") or "")] if t],
                    )
                )
        return jobs


class AshbyScout(BaseScout):
    name = "ashby"

    def __init__(self, boards: list[dict[str, str]]) -> None:
        self.boards = boards

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        for board in self.boards:
            slug = board.get("slug", "").strip()
            label = board.get("label", slug)
            if not slug:
                continue
            url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
            try:
                resp = await client.get(url, timeout=15.0)
                if resp.status_code == 404:
                    continue
                resp.raise_for_status()
                payload: dict[str, Any] = resp.json()
            except Exception as exc:
                logger.warning("Ashby board '%s' failed: %s", slug, exc)
                continue

            for item in payload.get("jobs", []):
                title = str(item.get("title") or "").strip()
                job_url = str(item.get("jobUrl") or "").strip()
                if not title or not job_url:
                    continue
                location = str(item.get("location") or "")
                desc = html_to_text(str(item.get("descriptionPlain") or item.get("descriptionHtml") or ""))
                jobs.append(
                    JobPosting(
                        source=f"ashby:{slug}",
                        external_id=str(item.get("id") or ""),
                        title=title,
                        company=label,
                        location=location,
                        url=job_url,
                        description=desc[:4000],
                        remote_type="Remote" if item.get("isRemote") else None,
                        posted_at=str(item.get("publishedAt") or "") or None,
                    )
                )
        return jobs


class SmartRecruitersScout(BaseScout):
    """Official public SmartRecruiters JSON API scout (e.g., Bosch, Konecranes, Grab)."""

    name = "smartrecruiters"

    COUNTRY_FILTERS = ("fi", "vn")

    def __init__(self, boards: list[dict[str, str]]) -> None:
        self.boards = boards

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        seen_ids: set[str] = set()

        for board in self.boards:
            slug = board.get("slug", "").strip()
            label = board.get("label", slug)
            if not slug:
                continue

            for country in self.COUNTRY_FILTERS:
                url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?country={country}&limit=100"
                try:
                    resp = await client.get(url, timeout=15.0)
                    if resp.status_code >= 400:
                        continue
                    payload: dict[str, Any] = resp.json()
                except Exception as exc:
                    logger.warning("SmartRecruiters '%s' (%s) failed: %s", slug, country, exc)
                    continue

                for item in payload.get("content", []):
                    pid = str(item.get("id") or "")
                    dedupe_key = f"{slug}:{pid}"
                    if not pid or dedupe_key in seen_ids:
                        continue
                    seen_ids.add(dedupe_key)

                    title = str(item.get("name") or "").strip()
                    if not title:
                        continue

                    loc = item.get("location") or {}
                    loc_parts = [
                        str(loc.get("city") or "").strip(),
                        str(loc.get("region") or "").strip(),
                        str(loc.get("country") or "").upper().strip(),
                    ]
                    location = ", ".join(p for p in loc_parts if p)

                    dept = (item.get("department") or {}).get("label", "")
                    exp = (item.get("experienceLevel") or {}).get("label", "")
                    job_url = f"https://jobs.smartrecruiters.com/{slug}/{pid}"

                    jobs.append(
                        JobPosting(
                            source=f"smartrecruiters:{slug.lower()}",
                            external_id=pid,
                            title=title,
                            company=label,
                            location=location,
                            url=job_url,
                            description=f"{title} — {dept} ({exp}) at {label}, {location}".strip(),
                            remote_type="Remote" if loc.get("remote") else None,
                            posted_at=str(item.get("releasedDate") or "") or None,
                            raw_tags=[t for t in [str(dept), str(exp)] if t],
                        )
                    )

        # Enrich intern/trainee SmartRecruiters postings with full detail JSON so duration ("6 months") & skills are visible
        intern_hints = ("intern", "trainee", "thực tập", "student", "thesis", "harjoittel")
        enriched = 0
        for job in jobs:
            if enriched >= 15:
                break
            if not any(h in job.title.lower() for h in intern_hints):
                continue
            slug = job.source.split(":", 1)[-1]
            # Look up canonical slug casing from board config
            board_slug = next((b["slug"] for b in self.boards if b.get("slug", "").lower() == slug), slug)
            detail_url = f"https://api.smartrecruiters.com/v1/companies/{board_slug}/postings/{job.external_id}"
            try:
                d_resp = await client.get(detail_url, timeout=10.0)
                if d_resp.status_code == 200:
                    d_json = d_resp.json()
                    sections = ((d_json.get("jobAd") or {}).get("sections") or {})
                    parts = [
                        html_to_text(str((sections.get(k) or {}).get("text") or ""))
                        for k in ("jobDescription", "qualifications", "additionalInformation")
                    ]
                    full_desc = "\n".join(p for p in parts if p)
                    if full_desc:
                        job.description = full_desc[:4000]
                        enriched += 1
            except Exception as exc:
                logger.debug("SmartRecruiters detail fetch failed for %s: %s", job.external_id, exc)

        return jobs


class TeamtailorScout(BaseScout):
    """Public Teamtailor RSS scout (widely used by Helsinki & Nordic tech/engineering firms)."""

    name = "teamtailor"

    def __init__(self, boards: list[dict[str, str]]) -> None:
        self.boards = boards

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        for board in self.boards:
            slug = board.get("slug", "").strip()
            label = board.get("label", slug)
            rss_url = board.get("rss_url") or (f"https://careers.{slug}.com/jobs.rss" if slug else "")
            if not rss_url:
                continue
            try:
                resp = await client.get(rss_url, timeout=15.0)
                if resp.status_code >= 400:
                    continue
                root = ET.fromstring(resp.text)
            except Exception as exc:
                logger.warning("Teamtailor RSS '%s' failed: %s", slug, exc)
                continue

            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                job_url = (item.findtext("link") or "").strip()
                if not title or not job_url:
                    continue
                desc = html_to_text(item.findtext("description") or "")
                pub_date = (item.findtext("pubDate") or "").strip() or None

                # Teamtailor embeds locations in <tt:location> or <location> tags
                loc_names: list[str] = []
                for elem in item.iter():
                    tag_local = elem.tag.split("}")[-1].lower()
                    if tag_local in ("city", "name", "location") and elem.text and elem.text.strip():
                        val = elem.text.strip()
                        if val not in loc_names and len(val) < 60:
                            loc_names.append(val)
                location = ", ".join(loc_names[:3]) or "Helsinki, Finland"

                jobs.append(
                    JobPosting(
                        source=f"teamtailor:{slug}",
                        external_id=(item.findtext("guid") or "").strip(),
                        title=title,
                        company=label,
                        location=location,
                        url=job_url,
                        description=desc[:4000],
                        posted_at=pub_date,
                    )
                )
        return jobs


class WorkdayScout(BaseScout):
    """Official Workday CXS public JSON search scout (e.g., KONE, ABB)."""

    name = "workday"

    SEARCH_TERMS = (
        "Helsinki",
        "Espoo",
        "Finland",
        "Vietnam",
        "trainee",
        "intern",
    )

    def __init__(self, boards: list[dict[str, str]]) -> None:
        self.boards = boards

    async def fetch(self, client: httpx.AsyncClient, queries: list[str]) -> list[JobPosting]:
        jobs: list[JobPosting] = []
        seen_paths: set[str] = set()

        for board in self.boards:
            tenant = board.get("tenant", "").strip()
            wd = board.get("wd", "wd3").strip()
            site = board.get("site", "Careers").strip()
            label = board.get("label", tenant.upper())
            if not tenant:
                continue

            base_host = f"https://{tenant}.{wd}.myworkdayjobs.com"
            api_url = f"{base_host}/wday/cxs/{tenant}/{site}/jobs"

            for term in self.SEARCH_TERMS:
                payload = {"limit": 20, "offset": 0, "searchText": term}
                try:
                    resp = await client.post(
                        api_url,
                        json=payload,
                        headers={"Content-Type": "application/json", "Accept": "application/json"},
                        timeout=15.0,
                    )
                    if resp.status_code >= 400:
                        continue
                    data: dict[str, Any] = resp.json()
                except Exception as exc:
                    logger.warning("Workday '%s' (%s) failed: %s", tenant, term, exc)
                    continue

                for item in data.get("jobPostings", []):
                    ext_path = str(item.get("externalPath") or "").strip()
                    dedupe_key = f"{tenant}:{ext_path}"
                    if not ext_path or dedupe_key in seen_paths:
                        continue
                    seen_paths.add(dedupe_key)

                    title = str(item.get("title") or "").strip()
                    if not title:
                        continue
                    location = str(item.get("locationsText") or "").strip()
                    bullets = [str(b) for b in (item.get("bulletFields") or []) if b]
                    job_url = f"{base_host}/en-US/{site}{ext_path}"

                    jobs.append(
                        JobPosting(
                            source=f"workday:{tenant}",
                            external_id=bullets[0] if bullets else ext_path,
                            title=title,
                            company=label,
                            location=location,
                            url=job_url,
                            description=" | ".join([title, label, location, *bullets]),
                            posted_at=str(item.get("postedOn") or "") or None,
                            raw_tags=bullets[:4],
                        )
                    )
        return jobs
