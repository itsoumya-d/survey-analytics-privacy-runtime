"""Regional support-queue triage, secret redaction, SLA checks, and root-cause clustering."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
from typing import Callable, Iterable, Sequence

ALLOWED_REGIONS = frozenset({"EMEA", "APAC", "AMER"})
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}

_SECRET_RE = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{8,}|Bearer\s+[A-Za-z0-9._-]{8,}|ghp_[A-Za-z0-9]{12,})\b")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_DYNAMIC_ID_RE = re.compile(r"\b(?:req|trace|run)_[A-Za-z0-9_-]+\b|\b\d{4,}\b")
_WS_RE = re.compile(r"\s+")


class SupportTriageError(ValueError):
    """Raised on invalid triage inputs or failing reproduction runners."""


@dataclass(frozen=True)
class SupportTicket:
    ticket_id: str
    region: str
    severity: str
    created_at_iso: str
    sla_minutes: int
    summary: str
    customer_email: str = ""
    reproducible: bool = False
    suspected_defect: bool = False


@dataclass(frozen=True)
class TriagedTicket:
    ticket_id: str
    region: str
    severity: str
    age_minutes: int
    sla_breached: bool
    redacted_summary: str
    root_cause_cluster: str
    duplicate_of: str | None
    action: str
    repro_status: str


@dataclass(frozen=True)
class SupportQueueReport:
    tickets_in: int
    tickets_triaged: int
    tickets_rejected: int
    sla_breached_count: int
    items: tuple[TriagedTicket, ...]
    rejected_reasons: tuple[str, ...]


@dataclass(frozen=True)
class SupportQueueBenchmark:
    total_cases: int
    baseline_passed: int
    triaged_passed: int
    baseline_accuracy: float
    triaged_accuracy: float


def _parse_aware_iso(raw: str, label: str) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise SupportTriageError(f"{label} must be a non-empty ISO-8601 timestamp")
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise SupportTriageError(f"Invalid {label}: {raw}") from exc
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise SupportTriageError(f"{label} must be timezone-aware: {raw}")
    return dt.astimezone(timezone.utc)


def redact_diagnostic_text(text: str) -> str:
    return _EMAIL_RE.sub("[REDACTED_EMAIL]", _SECRET_RE.sub("[REDACTED_SECRET]", text))


def _cluster_signature(redacted_summary: str) -> str:
    norm = _DYNAMIC_ID_RE.sub("<id>", redacted_summary.lower())
    norm = _WS_RE.sub(" ", norm.replace("[redacted_secret]", "<secret>").replace("[redacted_email]", "<email>")).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]


def _choose_action(ticket: SupportTicket, repro_status: str, sla_breached: bool) -> str:
    if ticket.suspected_defect and (ticket.reproducible or repro_status == "reproduced"):
        return "BUGFIX_PR"
    if ticket.suspected_defect or sla_breached or ticket.severity == "critical":
        return "ESCALATE_ENG"
    return "CUSTOMER_UNBLOCK"


def _validate_ticket(ticket: SupportTicket, now: datetime) -> tuple[datetime, str, str]:
    if not isinstance(ticket.ticket_id, str) or not ticket.ticket_id.strip():
        raise SupportTriageError("ticket_id must be non-blank")
    region = str(ticket.region).strip().upper()
    if region not in ALLOWED_REGIONS:
        raise SupportTriageError(f"Unsupported region: {ticket.region}")
    severity = str(ticket.severity).strip().lower()
    if severity not in SEVERITY_RANK:
        raise SupportTriageError(f"Unsupported severity: {ticket.severity}")
    if not isinstance(ticket.sla_minutes, int) or isinstance(ticket.sla_minutes, bool) or ticket.sla_minutes <= 0:
        raise SupportTriageError("sla_minutes must be a positive integer")
    if not isinstance(ticket.summary, str) or not ticket.summary.strip():
        raise SupportTriageError("summary must be non-blank")
    created_at = _parse_aware_iso(ticket.created_at_iso, "created_at_iso")
    if created_at > now:
        raise SupportTriageError("created_at_iso cannot be in the future")
    return created_at, region, severity


def triage_support_queue(
    tickets: Iterable[SupportTicket],
    *,
    regions: Sequence[str] | None = None,
    now_iso: str,
    repro_runner: Callable[[SupportTicket], dict] | None = None,
) -> SupportQueueReport:
    now = _parse_aware_iso(now_iso, "now_iso")
    allowed: set[str] | None = None
    if regions is not None:
        allowed = {str(r).strip().upper() for r in regions}
        if bad := allowed - ALLOWED_REGIONS:
            raise SupportTriageError(f"Unsupported region(s): {sorted(bad)}")

    in_scope = [t for t in tickets if allowed is None or str(t.region).strip().upper() not in ALLOWED_REGIONS or str(t.region).strip().upper() in allowed]
    accepted_raw: list[tuple[SupportTicket, str, str, int, bool, str, str, str, str]] = []
    rejected_reasons: list[str] = []
    for ticket in in_scope:
        try:
            created_at, region, severity = _validate_ticket(ticket, now)
        except SupportTriageError as exc:
            tid = ticket.ticket_id.strip() if isinstance(ticket.ticket_id, str) and ticket.ticket_id.strip() else "<blank>"
            rejected_reasons.append(f"{tid}: {exc}")
            continue
        repro_status = "not_run"
        if repro_runner is not None and ticket.suspected_defect:
            try:
                repro_out = repro_runner(ticket)
            except Exception as exc:
                raise SupportTriageError(f"repro_runner failed for {ticket.ticket_id}: {exc}") from exc
            if not isinstance(repro_out, dict) or not isinstance(repro_out.get("reproduced"), bool):
                raise SupportTriageError(f"repro_runner returned invalid payload for {ticket.ticket_id}")
            repro_status = "reproduced" if repro_out["reproduced"] else "not_reproduced"
        age_minutes = int((now - created_at).total_seconds() // 60)
        sla_breached = age_minutes > ticket.sla_minutes
        redacted = redact_diagnostic_text(ticket.summary.strip())
        if ticket.customer_email:
            redacted = redacted.replace(ticket.customer_email, "[REDACTED_EMAIL]")
        accepted_raw.append((ticket, region, severity, age_minutes, sla_breached, redacted, _cluster_signature(redacted), _choose_action(ticket, repro_status, sla_breached), repro_status))

    accepted_raw.sort(key=lambda r: (not r[4], SEVERITY_RANK[r[2]], -r[3], r[0].ticket_id))
    cluster_owner: dict[str, str] = {}
    items: list[TriagedTicket] = []
    for ticket, region, severity, age_minutes, sla_breached, redacted, cluster, action, repro_status in accepted_raw:
        dup_of = cluster_owner.get(cluster)
        cluster_owner.setdefault(cluster, ticket.ticket_id)
        items.append(TriagedTicket(ticket.ticket_id, region, severity, age_minutes, sla_breached, redacted, cluster, dup_of, action, repro_status))
    return SupportQueueReport(len(in_scope), len(items), len(rejected_reasons), sum(1 for i in items if i.sla_breached), tuple(items), tuple(rejected_reasons))


def run_support_triage_benchmark() -> SupportQueueBenchmark:
    now_iso = "2027-01-01T10:00:00+00:00"
    cases = [
        (SupportTicket("c1", "APAC", "high", "2027-01-01T08:00:00+00:00", 60, "500 error req_1", reproducible=True, suspected_defect=True), "BUGFIX_PR", True),
        (SupportTicket("c2", "EMEA", "high", "2027-01-01T09:30:00+00:00", 60, "500 error req_2", reproducible=True, suspected_defect=True), "BUGFIX_PR", False),
        (SupportTicket("c3", "APAC", "critical", "2027-01-01T09:50:00+00:00", 30, "Gateway down sk-secret12345678"), "ESCALATE_ENG", False),
        (SupportTicket("c4", "EMEA", "low", "2027-01-01T07:00:00+00:00", 60, "Billing invoice question"), "ESCALATE_ENG", True),
        (SupportTicket("c5", "APAC", "medium", "2027-01-01T09:40:00+00:00", 60, "How to configure retries"), "CUSTOMER_UNBLOCK", False),
        (SupportTicket("c6", "EMEA", "low", "2027-01-01T09:00:00+00:00", 60, "Exact boundary SLA check"), "CUSTOMER_UNBLOCK", False),
        (SupportTicket("c7", "APAC", "low", "2027-01-01T08:59:00+00:00", 60, "One minute past SLA"), "ESCALATE_ENG", True),
        (SupportTicket("c8", "EMEA", "medium", "2027-01-01T09:20:00+00:00", 60, "Suspected parser bug", reproducible=False, suspected_defect=True), "ESCALATE_ENG", False),
        (SupportTicket("c9", "APAC", "high", "2027-01-01T08:30:00+00:00", 60, "Rate limit bug req_999", reproducible=True, suspected_defect=True), "BUGFIX_PR", True),
        (SupportTicket("c10", "EMEA", "medium", "2027-01-01T09:45:00+00:00", 60, "SDK install question"), "CUSTOMER_UNBLOCK", False),
        (SupportTicket("c11", "APAC", "critical", "2027-01-01T09:00:00+00:00", 30, "Timeout with Bearer tokentoken1234", suspected_defect=True, reproducible=False), "ESCALATE_ENG", True),
        (SupportTicket("c12", "EMEA", "low", "2027-01-01T09:55:00+00:00", 120, "Header mapping docs help"), "CUSTOMER_UNBLOCK", False),
    ]
    by_id = {x.ticket_id: x for x in triage_support_queue([t for t, _, _ in cases], regions=("EMEA", "APAC"), now_iso=now_iso).items}
    baseline = sum(1 for t, a, b in cases if ("BUGFIX_PR" if "bug" in t.summary.lower() else "CUSTOMER_UNBLOCK") == a and not b)
    triaged = sum(1 for t, a, b in cases if by_id[t.ticket_id].action == a and by_id[t.ticket_id].sla_breached == b)
    n = len(cases)
    return SupportQueueBenchmark(n, baseline, triaged, round(baseline / n, 4), round(triaged / n, 4))


if __name__ == "__main__":
    s = run_support_triage_benchmark()
    print(f"support_queue_triage baseline={s.baseline_passed}/{s.total_cases} ({s.baseline_accuracy}) -> triaged={s.triaged_passed}/{s.total_cases} ({s.triaged_accuracy})")
