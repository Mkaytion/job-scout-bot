"""Tests for fuzzy cross-source deduplication, Okapi BM25, and Rocchio relevance feedback."""

from pathlib import Path

from job_scout.config import load_keywords_config, load_profile_config
from job_scout.matching.bm25 import BM25SkillScorer, RocchioFeedbackBooster
from job_scout.matching.dedupe import FuzzyDeduplicator, normalize_company
from job_scout.matching.scorer import DeterministicScorer
from job_scout.models import GlobalFilters, JobPosting, SearchConfig

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


def test_fuzzy_dedupe_catches_cross_board_duplicates() -> None:
    assert normalize_company("F-Secure Oyj") == "f secure"
    assert normalize_company("Bosch Vietnam Ltd.") == "bosch"

    deduper = FuzzyDeduplicator(
        existing_pairs=[
            ("Cybersecurity Intern - Summer 2026", "F-Secure Oyj"),
            ("Mechanical Design Intern", "Bosch Vietnam Ltd"),
        ]
    )

    # Same job from LinkedIn / JobTeaser with slightly different formatting -> duplicate
    assert deduper.is_duplicate("Cybersecurity Intern", "F-Secure") is True
    assert deduper.is_duplicate("Mechanical Design Intern (HCMC)", "Bosch") is True

    # Different role at same company -> NOT duplicate
    assert deduper.is_duplicate("Cloud Infrastructure Engineer", "F-Secure") is False
    # Same role at different company -> NOT duplicate
    assert deduper.is_duplicate("Cybersecurity Intern", "WithSecure") is False


def test_bm25_weights_rare_high_signal_skills_higher() -> None:
    corpus = [
        "Software engineer using python and git in a team",
        "Backend engineer using python and git in a team",
        "Data engineer using python and git in a team",
        "DevOps engineer using python and git in a team",
        "Security analyst using wireshark, burp suite, and pentest skills",
    ]
    bm25 = BM25SkillScorer(corpus_texts=corpus)
    weights = {"python": 2.0, "wireshark": 2.0}

    score_common = bm25.score_terms("Looking for python experience", weights)
    score_rare = bm25.score_terms("Looking for wireshark experience", weights)
    assert score_rare > score_common


def test_rocchio_feedback_nudges_scores_from_thumbs_up_and_down() -> None:
    feedback = [
        {
            "label": 1,
            "title": "AppSec Penetration Testing Intern",
            "company": "Hoxhunt",
            "track": "cybersecurity",
            "location": "Helsinki",
            "description_snippet": "Hands-on web application pentest, Burp Suite, OWASP, red team vulnerabilities.",
        },
        {
            "label": -1,
            "title": "GRC Compliance Audit Trainee",
            "company": "AuditCorp",
            "track": "cybersecurity",
            "location": "Helsinki",
            "description_snippet": "ISO 27001 paperwork, policy checklists, vendor compliance questionnaires.",
        },
    ]
    booster = RocchioFeedbackBooster(feedback_rows=feedback)

    pentest_delta = booster.score_adjustment(
        "Application Security Pentest Intern using Burp Suite and OWASP testing"
    )
    grc_delta = booster.score_adjustment(
        "GRC Compliance Audit Intern handling ISO 27001 policy questionnaires"
    )
    assert pentest_delta > 0
    assert grc_delta < 0
    assert pentest_delta > grc_delta


def test_scorer_integrates_bm25_and_rocchio_feedback() -> None:
    feedback = [
        {
            "label": 1,
            "title": "Robotics Mechanical Design Intern",
            "company": "ICEYE",
            "track": "mechanical",
            "location": "Espoo",
            "description_snippet": "SolidWorks CAD, FEA, ANSYS, robotics prototyping and mechatronics.",
        }
    ]
    scorer = DeterministicScorer(
        profile_cfg=load_profile_config(CONFIG_DIR),
        keywords_cfg=load_keywords_config(CONFIG_DIR),
        feedback_rows=feedback,
    )
    searches = [
        SearchConfig(
            id="m1",
            name="Mechanical Intern",
            track="mechanical",
            keywords=["mechanical", "solidworks", "robotics"],
            locations=["helsinki"],
            levels=["intern"],
            min_score=35,
        )
    ]
    job = JobPosting(
        source="workday:kone",
        title="Mechanical Design Trainee (Robotics & CAD)",
        company="KONE",
        location="Espoo, Finland",
        url="https://kone.wd3.myworkdayjobs.com/en-US/Careers/job/Espoo/123",
        description="Working language is English. SolidWorks, FEA, ANSYS, robotics prototyping.",
    )
    res = scorer.evaluate(job, searches, GlobalFilters())
    assert res.passed is True
    assert res.feedback_delta > 0
    assert res.score >= 80


def test_duration_filter_and_neutral_timing_skip() -> None:
    from job_scout.matching.duration import extract_duration

    assert extract_duration("Full-time 6 months internship in HCMC").min_months == 6
    assert extract_duration("Thực tập tối thiểu 6 tháng tại TP.HCM").min_months == 6
    assert extract_duration("Duration: 3-6 months flexible").min_months == 3
    assert extract_duration("Kesätyö 3–4 kk Espoossa").min_months == 3

    # Timing skip (label=0) must NOT penalize Bosch / mechanical roles in Rocchio
    booster = RocchioFeedbackBooster(
        feedback_rows=[
            {
                "label": 0,
                "title": "Mechanical Engineering Intern",
                "company": "Bosch",
                "track": "mechanical",
                "location": "Ho Chi Minh City",
                "description_snippet": "SolidWorks CAD 6 months internship",
            }
        ]
    )
    assert booster.score_adjustment("Mechanical Engineering Intern at Bosch using SolidWorks CAD") == 0

    # 6-month internship is filtered out when max_intern_months=4, allowed when None
    scorer = DeterministicScorer(
        profile_cfg=load_profile_config(CONFIG_DIR),
        keywords_cfg=load_keywords_config(CONFIG_DIR),
    )
    searches = [
        SearchConfig(
            id="m2",
            name="Mechanical Intern",
            track="mechanical",
            keywords=["mechanical", "solidworks"],
            locations=["hcmc"],
            levels=["intern"],
            min_score=35,
        )
    ]
    bosch_6m = JobPosting(
        source="smartrecruiters:boschgroup",
        title="Mechanical Engineering Intern",
        company="Bosch",
        location="Ho Chi Minh, VN",
        url="https://jobs.smartrecruiters.com/BoschGroup/123",
        description="Minimum 6 months full-time internship using SolidWorks and CAD.",
    )
    res_capped = scorer.evaluate(bosch_6m, searches, GlobalFilters(max_intern_months=4))
    assert res_capped.passed is False
    assert res_capped.duration_label == "6 months"
    assert any("Duration too long" in r for r in res_capped.rejection_reasons)

    res_uncapped = scorer.evaluate(bosch_6m, searches, GlobalFilters(max_intern_months=None))
    assert res_uncapped.passed is True
