"""Job scout implementations (public ATS APIs, regional boards, and Gmail IMAP alert ingester)."""

from job_scout.scouts.ats import (
    AshbyScout,
    GreenhouseScout,
    LeverScout,
    SmartRecruitersScout,
    TeamtailorScout,
    WorkdayScout,
)
from job_scout.scouts.base import BaseScout
from job_scout.scouts.email_imap import EmailAlertScout, parse_alert_email
from job_scout.scouts.finland import DuunitoriScout, TyomarkkinatoriScout
from job_scout.scouts.vietnam import TopDevScout

__all__ = [
    "AshbyScout",
    "BaseScout",
    "DuunitoriScout",
    "EmailAlertScout",
    "GreenhouseScout",
    "LeverScout",
    "SmartRecruitersScout",
    "TeamtailorScout",
    "TopDevScout",
    "TyomarkkinatoriScout",
    "WorkdayScout",
    "parse_alert_email",
]
