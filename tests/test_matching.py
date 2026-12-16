"""Tests for EN/FI/VI language filtering, seniority classification, and CV scoring."""

from pathlib import Path

from job_scout.config import load_keywords_config, load_profile_config
from job_scout.matching.scorer import DeterministicScorer
from job_scout.models import GlobalFilters, JobPosting, SearchConfig

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


def _make_scorer() -> DeterministicScorer:
    return DeterministicScorer(
        profile_cfg=load_profile_config(CONFIG_DIR),
        keywords_cfg=load_keywords_config(CONFIG_DIR),
    )


def _default_searches() -> list[SearchConfig]:
    return [
        SearchConfig(
            id="s1",
            name="Cybersecurity Intern",
            track="cybersecurity",
            keywords=["cybersecurity", "security", "soc", "tietoturva", "an ninh mạng"],
            locations=["helsinki", "hcmc", "hanoi"],
            levels=["intern", "thesis", "student"],
            min_score=35,
        ),
        SearchConfig(
            id="s2",
            name="Mechanical Intern",
            track="mechanical",
            keywords=["mechanical", "solidworks", "cad", "mekaniikka", "kỹ sư cơ khí"],
            locations=["helsinki", "hcmc", "hanoi"],
            levels=["intern", "thesis", "student"],
            min_score=35,
        ),
    ]


def test_helsinki_english_cybersecurity_intern_passes() -> None:
    scorer = _make_scorer()
    job = JobPosting(
        source="email:jobteaser",
        title="Cybersecurity Summer Trainee (SOC / AppSec)",
        company="WithSecure",
        location="Helsinki, Finland",
        url="https://aalto.jobteaser.com/en/job-offers/12345",
        description=(
            "Join our security operations team in Helsinki! Working language is English. "
            "Skills: Python, Linux, SIEM, Wireshark, OWASP, cloud security."
        ),
    )
    res = scorer.evaluate(job, _default_searches(), GlobalFilters())
    assert res.passed is True
    assert res.matched_track == "cybersecurity"
    assert res.matched_location == "helsinki"
    assert "intern" in res.detected_levels
    assert res.score >= 70
    assert "python" in res.matched_skills


def test_helsinki_finnish_required_rejected_when_english_only_enabled() -> None:
    scorer = _make_scorer()
    job = JobPosting(
        source="duunitori",
        title="Mekaniikkasuunnittelija harjoittelija",
        company="Suomi Kone Oy",
        location="Espoo, Finland",
        url="https://duunitori.fi/tyopaikat/tyo/999",
        description=(
            "Haemme konetekniikan opiskelijaa kesätyöhön. Edellytämme sujuvaa suomen kieltä "
            "sekä SolidWorks ja CAD osaamista."
        ),
    )
    res_strict = scorer.evaluate(job, _default_searches(), GlobalFilters(helsinki_english_only=True))
    assert res_strict.passed is False
    assert res_strict.language.finnish_required is True
    assert any("English-only" in r for r in res_strict.rejection_reasons)

    # Turning off helsinki_english_only allows it through
    res_open = scorer.evaluate(job, _default_searches(), GlobalFilters(helsinki_english_only=False))
    assert res_open.passed is True
    assert res_open.matched_track == "mechanical"


def test_vietnamese_hcmc_mechanical_intern_passes() -> None:
    scorer = _make_scorer()
    job = JobPosting(
        source="email:vietnamworks",
        title="Thực tập sinh Kỹ sư cơ khí (CAD / SolidWorks)",
        company="Bosch Vietnam",
        location="TP.HCM, Vietnam",
        url="https://vietnamworks.com/job/555",
        description="Tuyển thực tập sinh thiết kế cơ khí sử dụng SolidWorks, AutoCAD, FEA tại Hồ Chí Minh.",
    )
    res = scorer.evaluate(job, _default_searches(), GlobalFilters())
    assert res.passed is True
    assert res.matched_track == "mechanical"
    assert res.matched_location == "hcmc"
    assert res.language.language == "vi"
    assert "intern" in res.detected_levels


def test_hanoi_cybersecurity_intern_passes() -> None:
    scorer = _make_scorer()
    job = JobPosting(
        source="topdev",
        title="Thực tập sinh An ninh mạng (SOC Intern)",
        company="Viettel Cyber Security",
        location="Hà Nội",
        url="https://topdev.vn/detail-jobs/soc-intern-123",
        description="Thực tập sinh bảo mật hệ thống, Linux, Python, Wireshark, pentest tại Hà Nội.",
    )
    res = scorer.evaluate(job, _default_searches(), GlobalFilters())
    assert res.passed is True
    assert res.matched_track == "cybersecurity"
    assert res.matched_location == "hanoi"


def test_seniority_toggle_switches_from_intern_to_junior() -> None:
    scorer = _make_scorer()
    job = JobPosting(
        source="greenhouse:iceye",
        title="Junior Mechanical Design Engineer",
        company="ICEYE",
        location="Espoo, Finland",
        url="https://boards.greenhouse.io/iceye/jobs/42",
        description="Full-time entry-level mechanical design role using SolidWorks, ANSYS, FEA. Working language is English.",
    )
    searches = _default_searches()

    # Default intern-only filters reject a full-time junior role
    res_intern_only = scorer.evaluate(job, searches, GlobalFilters(allowed_levels=["intern", "thesis", "student"]))
    assert res_intern_only.passed is False

    # Updating search + global allowed levels to include junior/fulltime accepts it
    searches[1].levels = ["intern", "junior", "fulltime"]
    res_junior = scorer.evaluate(job, searches, GlobalFilters(allowed_levels=["intern", "junior", "fulltime"]))
    assert res_junior.passed is True
    assert res_junior.matched_track == "mechanical"


def test_english_title_card_in_helsinki_not_misclassified_as_finnish() -> None:
    scorer = _make_scorer()
    job = JobPosting(
        source="duunitori",
        title="Summer Trainee, Cybersecurity Management",
        company="UPM",
        location="Helsinki",
        url="https://duunitori.fi/tyopaikat/tyo/upm-cyber-trainee",
        description="",
    )
    res = scorer.evaluate(job, _default_searches(), GlobalFilters(helsinki_english_only=True))
    assert res.language.language == "en"
    assert res.language.finnish_required is False
    assert res.passed is True
    assert res.score >= 70


def test_english_post_requiring_both_english_and_finnish_is_filtered() -> None:
    scorer = _make_scorer()
    job = JobPosting(
        source="duunitori",
        title="Cyber Security Trainee / Associate",
        company="PwC Suomi",
        location="Helsinki",
        url="https://duunitori.fi/tyopaikat/tyo/pwc-cyber-trainee",
        description=(
            "Join our Cyber Security team in Helsinki! "
            "You are fluent in English and Finnish (written and spoken)."
        ),
    )
    res_strict = scorer.evaluate(job, _default_searches(), GlobalFilters(helsinki_english_only=True))
    assert res_strict.language.finnish_required is True
    assert res_strict.passed is False

    res_open = scorer.evaluate(job, _default_searches(), GlobalFilters(helsinki_english_only=False))
    assert res_open.passed is True
