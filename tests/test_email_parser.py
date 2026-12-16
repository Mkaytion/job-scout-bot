"""Tests for Gmail alert email parsing (Aalto JobTeaser, LinkedIn, Indeed)."""

from job_scout.scouts.email_imap import parse_alert_email


def test_parse_jobteaser_alert_email() -> None:
    html = """
    <html><body>
      <div>
        <a href="https://aalto.jobteaser.com/en/job-offers/88421?utm_source=email&utm_campaign=alert">
          Cybersecurity Intern - Summer 2026
        </a>
        <span>F-Secure • Helsinki, Finland</span>
      </div>
      <a href="https://aalto.jobteaser.com/en/settings/unsubscribe">Unsubscribe</a>
    </body></html>
    """
    jobs = parse_alert_email(
        sender="Aalto Career Centre <no-reply@jobteaser.com>",
        subject="New job offers matching your alert",
        html_body=html,
    )
    assert len(jobs) == 1
    assert jobs[0].source == "email:jobteaser"
    assert jobs[0].title == "Cybersecurity Intern - Summer 2026"
    assert jobs[0].url == "https://aalto.jobteaser.com/en/job-offers/88421"
    assert "F-Secure" in jobs[0].company
    assert "Helsinki" in jobs[0].location


def test_parse_linkedin_alert_email() -> None:
    html = """
    <html><body>
      <table><tr><td>
        <a href="https://www.linkedin.com/comm/jobs/view/3987654321/?trk=eml-job-alert&lipi=abc">
          Mechanical Engineering Intern
        </a>
        <div>Wärtsilä · Helsinki, Finland</div>
      </td></tr></table>
    </body></html>
    """
    jobs = parse_alert_email(
        sender="LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
        subject="1 new job for Mechanical Intern in Helsinki",
        html_body=html,
    )
    assert len(jobs) == 1
    assert jobs[0].source == "email:linkedin"
    assert jobs[0].url == "https://www.linkedin.com/comm/jobs/view/3987654321/"
    assert "Wärtsilä" in jobs[0].company


def test_parse_indeed_alert_preserves_jk_param() -> None:
    html = """
    <html><body>
      <div>
        <a href="https://vn.indeed.com/viewjob?jk=abc123def456&utm_source=jobseeker_emails&tk=xyz">
          Security Analyst Intern
        </a>
        <span>TechCorp Vietnam - Ho Chi Minh City</span>
      </div>
    </body></html>
    """
    jobs = parse_alert_email(
        sender="Indeed <alert@indeed.com>",
        subject="New Security Intern jobs in Ho Chi Minh City",
        html_body=html,
    )
    assert len(jobs) == 1
    assert jobs[0].source == "email:indeed"
    assert "jk=abc123def456" in jobs[0].url
    assert "utm_source" not in jobs[0].url
