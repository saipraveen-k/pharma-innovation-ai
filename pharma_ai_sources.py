"""
PHARMA AI - Data Sources

Every function here either returns real data fetched from a public API, or
says plainly that the data is not available and why.

The rule this module exists to enforce: no invented numbers. A market size,
a patent count or a trial phase that was made up reads exactly like a real
one in a PDF report, and a reader has no way to tell them apart. So a source
that cannot be reached returns `available=False` with a reason, and the
report prints that reason where the figures would have gone.

Sources used:
  - ClinicalTrials.gov API v2  (public, no key required)
  - Europe PMC REST API        (public, no key required; indexes PubMed)

Sources deliberately not faked:
  - Patent landscape: needs a USPTO/PatentsView/EPO account.
  - Market size and competitors: needs a commercial licence (IQVIA and similar).
  Both report as unavailable until real credentials and a client are added.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)

CLINICAL_TRIALS_API = "https://clinicaltrials.gov/api/v2/studies"
EUROPE_PMC_API = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"

DEFAULT_TIMEOUT = 20


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def unavailable(source: str, reason: str) -> Dict[str, Any]:
    """Build the standard 'no data' result.

    Callers must check `available` before reading anything else.
    """
    return {
        "available": False,
        "source": source,
        "reason": reason,
        "retrieved_at": _now(),
    }


def available(source: str, data: Dict[str, Any], query_url: Optional[str] = None) -> Dict[str, Any]:
    """Build the standard 'real data' result."""
    return {
        "available": True,
        "source": source,
        "query_url": query_url,
        "retrieved_at": _now(),
        **data,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# CLINICAL TRIALS - ClinicalTrials.gov API v2
# ═══════════════════════════════════════════════════════════════════════════════


def _parse_study(study: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Pull the fields we report out of one ClinicalTrials.gov study record."""
    try:
        protocol = study.get("protocolSection", {})
        ident = protocol.get("identificationModule", {})
        status = protocol.get("statusModule", {})
        design = protocol.get("designModule", {})
        conditions = protocol.get("conditionsModule", {})

        nct_id = ident.get("nctId")
        if not nct_id:
            return None

        phases = design.get("phases") or []

        return {
            "trial_id": nct_id,
            "title": ident.get("briefTitle") or ident.get("officialTitle") or "",
            "phase": phases[0] if phases else "NA",
            "all_phases": phases,
            "status": status.get("overallStatus", "UNKNOWN"),
            "conditions": conditions.get("conditions", []),
            "start_date": (status.get("startDateStruct") or {}).get("date"),
            "completion_date": (status.get("completionDateStruct") or {}).get("date"),
            "enrollment": (design.get("enrollmentInfo") or {}).get("count"),
            "url": f"https://clinicaltrials.gov/study/{nct_id}",
        }
    except Exception as exc:  # one malformed record must not lose the rest
        logger.debug("Could not parse a study record: %s", exc)
        return None


def fetch_clinical_trials(
    molecule: str,
    indication: Optional[str] = None,
    page_size: int = 50,
) -> Dict[str, Any]:
    """Fetch real clinical trials for a molecule from ClinicalTrials.gov.

    Args:
        molecule: Drug or intervention name.
        indication: Optional condition to narrow the search.
        page_size: How many studies to request (API maximum is 1000).

    Returns:
        A result dict. On success it carries `trials`, `total_found` and
        `trials_by_phase`; on failure, `available=False` and a reason.
    """
    source = "ClinicalTrials.gov API v2"
    params = {
        "query.intr": molecule,
        "pageSize": min(page_size, 1000),
        "format": "json",
        "countTotal": "true",
    }
    if indication:
        params["query.cond"] = indication

    try:
        response = requests.get(CLINICAL_TRIALS_API, params=params, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        return unavailable(source, f"Could not reach ClinicalTrials.gov: {exc}")
    except ValueError as exc:
        return unavailable(source, f"ClinicalTrials.gov returned a response that is not JSON: {exc}")

    studies = payload.get("studies", []) or []
    trials: List[Dict[str, Any]] = []
    for study in studies:
        parsed = _parse_study(study)
        if parsed:
            trials.append(parsed)

    phase_counts: Dict[str, int] = {}
    for trial in trials:
        for phase in (trial["all_phases"] or ["NA"]):
            phase_counts[phase] = phase_counts.get(phase, 0) + 1

    status_counts: Dict[str, int] = {}
    for trial in trials:
        status_counts[trial["status"]] = status_counts.get(trial["status"], 0) + 1

    return available(
        source,
        {
            "molecule": molecule,
            "indication": indication,
            # total_count is every matching study on the registry; len(trials)
            # is how many this page actually returned.
            "total_matching_registry": payload.get("totalCount"),
            "total_returned": len(trials),
            "trials_by_phase": phase_counts,
            "trials_by_status": status_counts,
            "trials": trials,
        },
        query_url=response.url,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# SCIENTIFIC LITERATURE - Europe PMC
# ═══════════════════════════════════════════════════════════════════════════════


def fetch_literature(
    molecule: str,
    disease: Optional[str] = None,
    max_results: int = 25,
) -> Dict[str, Any]:
    """Fetch real publications from Europe PMC, which indexes PubMed.

    Args:
        molecule: Drug name to search for.
        disease: Optional condition to add to the query.
        max_results: How many records to return (API page maximum is 1000).

    Returns:
        A result dict carrying `papers` and `total_matching`, or
        `available=False` with a reason.
    """
    source = "Europe PMC REST API"
    query = f'"{molecule}"'
    if disease:
        query += f' AND "{disease}"'

    params = {
        "query": query,
        "format": "json",
        "pageSize": min(max_results, 1000),
        "resultType": "core",
        "sort": "P_PDATE_D desc",
    }

    try:
        response = requests.get(EUROPE_PMC_API, params=params, timeout=DEFAULT_TIMEOUT)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        return unavailable(source, f"Could not reach Europe PMC: {exc}")
    except ValueError as exc:
        return unavailable(source, f"Europe PMC returned a response that is not JSON: {exc}")

    records = (payload.get("resultList") or {}).get("result", []) or []
    papers = []
    for record in records:
        pmid = record.get("pmid")
        papers.append(
            {
                "id": record.get("id"),
                "pmid": pmid,
                "doi": record.get("doi"),
                "title": record.get("title", ""),
                "authors": record.get("authorString", ""),
                "journal": record.get("journalTitle", ""),
                "year": record.get("pubYear"),
                "citations": record.get("citedByCount"),
                "url": (
                    f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                    if pmid
                    else f"https://europepmc.org/article/{record.get('source', 'MED')}/{record.get('id', '')}"
                ),
            }
        )

    return available(
        source,
        {
            "molecule": molecule,
            "disease": disease,
            "search_query": query,
            "total_matching": payload.get("hitCount"),
            "total_returned": len(papers),
            "papers": papers,
        },
        query_url=response.url,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# SOURCES THAT NEED CREDENTIALS - reported as unavailable, never invented
# ═══════════════════════════════════════════════════════════════════════════════


def fetch_patents(molecule: str) -> Dict[str, Any]:
    """Patent landscape.

    No free patent API is wired up. Rather than publish invented patent
    numbers, expiry dates and a freedom-to-operate score, this reports as
    unavailable. To implement it, add a PatentsView, USPTO or EPO OPS client
    and return the same shape as `fetch_clinical_trials`.
    """
    return unavailable(
        "Patent data (not configured)",
        "No patent data source is configured. Patent counts, expiry dates and "
        "freedom-to-operate scores need a PatentsView, USPTO or EPO OPS client; "
        "none is wired up, so no patent figures are reported for "
        f"{molecule}.",
    )


def fetch_market_data(molecule: str, indication: Optional[str] = None) -> Dict[str, Any]:
    """Market size, growth and competitors.

    Commercial market data (IQVIA and similar) is licensed and not freely
    available, so no market figures are produced.
    """
    return unavailable(
        "Market data (not configured)",
        "No market data source is configured. Market size, growth rate and "
        "competitor share come from licensed databases such as IQVIA; without "
        "a licence and a client, no market figures are reported for "
        f"{molecule}.",
    )


__all__ = [
    "fetch_clinical_trials",
    "fetch_literature",
    "fetch_patents",
    "fetch_market_data",
    "available",
    "unavailable",
]


# ═══════════════════════════════════════════════════════════════════════════════
# REGULATORY - openFDA drug label API
# ═══════════════════════════════════════════════════════════════════════════════

OPENFDA_LABEL_API = "https://api.fda.gov/drug/label.json"


def fetch_regulatory(molecule: str, indication: Optional[str] = None) -> Dict[str, Any]:
    """Look up approved US labelling for a molecule via openFDA.

    This reports what the published label says. It does not predict approval
    timelines or eligibility for expedited pathways, because those are
    case-by-case regulatory judgements and no API returns them.

    Args:
        molecule: Drug name (generic or brand).
        indication: Optional condition, used only to note whether the label
            text mentions it.

    Returns:
        A result dict with `labels` and `approved_in_us`, or
        `available=False` with a reason.
    """
    source = "openFDA drug label API"
    params = {
        "search": f'openfda.generic_name:"{molecule}" OR openfda.brand_name:"{molecule}"',
        "limit": 5,
    }

    try:
        response = requests.get(OPENFDA_LABEL_API, params=params, timeout=DEFAULT_TIMEOUT)
        if response.status_code == 404:
            # openFDA answers 404 when nothing matches, which is an answer.
            return available(
                source,
                {
                    "molecule": molecule,
                    "approved_in_us": False,
                    "labels": [],
                    "note": "No US drug label on openFDA matches this name.",
                },
                query_url=response.url,
            )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        return unavailable(source, f"Could not reach openFDA: {exc}")
    except ValueError as exc:
        return unavailable(source, f"openFDA returned a response that is not JSON: {exc}")

    labels = []
    for record in payload.get("results", []) or []:
        openfda = record.get("openfda", {}) or {}
        indications_text = " ".join(record.get("indications_and_usage", []) or [])
        labels.append(
            {
                "brand_names": openfda.get("brand_name", []),
                "generic_names": openfda.get("generic_name", []),
                "manufacturer": (openfda.get("manufacturer_name", []) or [None])[0],
                "application_number": (openfda.get("application_number", []) or [None])[0],
                "route": openfda.get("route", []),
                "indications_excerpt": indications_text[:500],
                "mentions_indication": (
                    bool(indication) and indication.lower() in indications_text.lower()
                ),
            }
        )

    return available(
        source,
        {
            "molecule": molecule,
            "indication": indication,
            "approved_in_us": bool(labels),
            "total_labels": len(labels),
            "labels": labels,
            "note": (
                "Approval status comes from the published label. Regulatory "
                "pathway and timeline are not reported: no API provides them."
            ),
        },
        query_url=response.url,
    )


__all__.append("fetch_regulatory")
