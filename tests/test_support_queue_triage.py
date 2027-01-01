"""Tests for regional support queue triage and root-cause routing."""

from __future__ import annotations

import pytest

from src.survey_runtime.support_queue_triage import (
    SupportTicket,
    SupportTriageError,
    run_support_triage_benchmark,
    triage_support_queue,
)


def _ticket(**overrides) -> SupportTicket:
    base = {
        "ticket_id": "tkt-101",
        "region": "APAC",
        "severity": "high",
        "created_at_iso": "2027-01-01T08:00:00+00:00",
        "sla_minutes": 60,
        "summary": "Timeout calling upstream chat endpoint req_12345 with key sk-secret1234567890",
        "customer_email": "ops@example.com",
        "reproducible": True,
        "suspected_defect": True,
    }
    base.update(overrides)
    return SupportTicket(**base)


def test_normal_case_triages_redacts_and_clusters_root_causes():
    tickets = [
        _ticket(ticket_id="t1", created_at_iso="2027-01-01T08:00:00+00:00"),
        _ticket(
            ticket_id="t2",
            region="EMEA",
            created_at_iso="2027-01-01T09:10:00+00:00",
            summary="Timeout calling upstream chat endpoint req_99999 with key sk-other9876543210",
            reproducible=False,
        ),
        _ticket(
            ticket_id="t3",
            region="AMER",
            severity="low",
            created_at_iso="2027-01-01T09:50:00+00:00",
            summary="How to set retry backoff header",
            suspected_defect=False,
            reproducible=False,
        ),
    ]
    report = triage_support_queue(
        tickets,
        regions=("EMEA", "APAC"),
        now_iso="2027-01-01T10:00:00+00:00",
    )
    assert report.tickets_in == 2
    assert report.tickets_triaged == 2
    assert report.tickets_rejected == 0
    assert report.sla_breached_count == 1
    first = report.items[0]
    assert first.ticket_id == "t1"
    assert first.action == "BUGFIX_PR"
    assert first.sla_breached is True
    assert "sk-secret" not in first.redacted_summary
    assert "[REDACTED_SECRET]" in first.redacted_summary
    assert "ops@example.com" not in first.redacted_summary
    assert first.root_cause_cluster == report.items[1].root_cause_cluster
    assert report.items[1].duplicate_of == "t1"


def test_empty_queue_returns_zero_report():
    report = triage_support_queue([], regions=("EMEA", "APAC"), now_iso="2027-01-01T10:00:00+00:00")
    assert report.tickets_in == 0
    assert report.tickets_triaged == 0
    assert report.tickets_rejected == 0
    assert report.items == ()
    assert report.sla_breached_count == 0


def test_malformed_tickets_and_invalid_inputs_fail_explicitly():
    with pytest.raises(SupportTriageError, match="Unsupported region"):
        triage_support_queue([], regions=("MARS",), now_iso="2027-01-01T10:00:00+00:00")

    with pytest.raises(SupportTriageError, match="timezone-aware"):
        triage_support_queue([], regions=("APAC",), now_iso="2027-01-01T10:00:00")

    bad = [
        _ticket(ticket_id="  "),
        _ticket(ticket_id="b2", sla_minutes=0),
        _ticket(ticket_id="b3", created_at_iso="2027-01-01T08:00:00"),  # naive
        _ticket(ticket_id="b4", severity="urgent"),
    ]
    report = triage_support_queue(bad, regions=("APAC",), now_iso="2027-01-01T10:00:00+00:00")
    assert report.tickets_in == 4
    assert report.tickets_triaged == 0
    assert report.tickets_rejected == 4
    assert len(report.rejected_reasons) == 4


def test_boundary_sla_exact_limit_and_one_minute_over():
    at_limit = _ticket(ticket_id="lim-ok", created_at_iso="2027-01-01T09:00:00+00:00", sla_minutes=60)
    over_limit = _ticket(ticket_id="lim-over", created_at_iso="2027-01-01T08:59:00+00:00", sla_minutes=60)
    report = triage_support_queue([at_limit, over_limit], regions=("APAC",), now_iso="2027-01-01T10:00:00+00:00")
    by_id = {item.ticket_id: item for item in report.items}
    assert by_id["lim-ok"].age_minutes == 60
    assert by_id["lim-ok"].sla_breached is False
    assert by_id["lim-over"].age_minutes == 61
    assert by_id["lim-over"].sla_breached is True


def test_failing_repro_runner_raises_clear_error():
    def broken_runner(_ticket: SupportTicket) -> dict:
        raise TimeoutError("repro sandbox timed out")

    with pytest.raises(SupportTriageError, match="repro_runner failed for tkt-101"):
        triage_support_queue(
            [_ticket()],
            regions=("APAC",),
            now_iso="2027-01-01T10:00:00+00:00",
            repro_runner=broken_runner,
        )

    with pytest.raises(SupportTriageError, match="repro_runner returned invalid"):
        triage_support_queue(
            [_ticket()],
            regions=("APAC",),
            now_iso="2027-01-01T10:00:00+00:00",
            repro_runner=lambda _t: "not-a-dict",  # type: ignore[return-value]
        )


def test_property_conservation_determinism_and_12_case_benchmark():
    tickets = [
        _ticket(ticket_id="p1", severity="low", created_at_iso="2027-01-01T09:30:00+00:00", summary="429 rate limit burst"),
        _ticket(ticket_id="p2", severity="critical", created_at_iso="2027-01-01T09:00:00+00:00", summary="500 auth header crash sk-abcdef123456"),
        _ticket(ticket_id="p3", sla_minutes=-5),
    ]
    r1 = triage_support_queue(tickets, regions=("APAC",), now_iso="2027-01-01T10:00:00+00:00")
    r2 = triage_support_queue(list(reversed(tickets)), regions=("APAC",), now_iso="2027-01-01T10:00:00+00:00")
    assert r1.tickets_in == r1.tickets_triaged + r1.tickets_rejected
    assert [x.ticket_id for x in r1.items] == [x.ticket_id for x in r2.items] == ["p2", "p1"]
    assert all("sk-abcdef" not in x.redacted_summary for x in r1.items)

    bench = run_support_triage_benchmark()
    assert bench.total_cases == 12
    assert bench.baseline_passed < bench.triaged_passed
    assert bench.triaged_passed == 12
