"""
Tests for the data-source parsers.

These use recorded API responses, so they check the parsing and the
unavailable-path behaviour without hitting the network. They do not prove the
live endpoints still return this shape: run `python pharma_ai_sources.py`
style calls against the real APIs for that.
"""

import os
import unittest
from unittest.mock import patch

import requests

import pharma_ai_sources as sources

# Shape of a ClinicalTrials.gov API v2 study record.
TRIAL_RESPONSE = {
    "totalCount": 1234,
    "studies": [
        {
            "protocolSection": {
                "identificationModule": {"nctId": "NCT01234567", "briefTitle": "Metformin in X"},
                "statusModule": {
                    "overallStatus": "RECRUITING",
                    "startDateStruct": {"date": "2024-01-15"},
                    "completionDateStruct": {"date": "2026-01-15"},
                },
                "designModule": {"phases": ["PHASE2"], "enrollmentInfo": {"count": 240}},
                "conditionsModule": {"conditions": ["Type 2 Diabetes", "Obesity"]},
            }
        },
        {"protocolSection": {"identificationModule": {}}},  # no NCT id: must be skipped
    ],
}

LITERATURE_RESPONSE = {
    "hitCount": 4321,
    "resultList": {
        "result": [
            {
                "id": "12345678",
                "source": "MED",
                "pmid": "12345678",
                "doi": "10.1000/example",
                "title": "A study",
                "authorString": "Smith J, Patel R.",
                "journalTitle": "Nature Medicine",
                "pubYear": "2025",
                "citedByCount": 12,
            }
        ]
    },
}

LABEL_RESPONSE = {
    "results": [
        {
            "openfda": {
                "brand_name": ["GLUCOPHAGE"],
                "generic_name": ["METFORMIN HYDROCHLORIDE"],
                "manufacturer_name": ["Example Pharma"],
                "application_number": ["NDA020357"],
                "route": ["ORAL"],
            },
            "indications_and_usage": ["Indicated as an adjunct to diet in type 2 diabetes mellitus."],
        }
    ]
}


class FakeResponse:
    def __init__(self, payload, status_code=200, url="https://example.test/query"):
        self._payload = payload
        self.status_code = status_code
        self.url = url

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return self._payload


class ClinicalTrialsTests(unittest.TestCase):
    def test_parses_phase_and_enrollment_from_design_module(self):
        with patch.object(sources.requests, "get", return_value=FakeResponse(TRIAL_RESPONSE)):
            result = sources.fetch_clinical_trials("metformin")

        self.assertTrue(result["available"])
        self.assertEqual(result["total_matching_registry"], 1234)
        self.assertEqual(result["total_returned"], 1)  # the id-less record is dropped

        trial = result["trials"][0]
        self.assertEqual(trial["trial_id"], "NCT01234567")
        self.assertEqual(trial["phase"], "PHASE2")
        self.assertEqual(trial["enrollment"], 240)
        self.assertEqual(trial["status"], "RECRUITING")
        self.assertIn("Type 2 Diabetes", trial["conditions"])
        self.assertEqual(result["trials_by_phase"], {"PHASE2": 1})

    def test_network_failure_reports_unavailable(self):
        with patch.object(sources.requests, "get", side_effect=requests.ConnectionError("no route")):
            result = sources.fetch_clinical_trials("metformin")

        self.assertFalse(result["available"])
        self.assertIn("no route", result["reason"])
        self.assertNotIn("trials", result)  # nothing that could read as data


class LiteratureTests(unittest.TestCase):
    def test_parses_papers(self):
        with patch.object(sources.requests, "get", return_value=FakeResponse(LITERATURE_RESPONSE)):
            result = sources.fetch_literature("metformin", "alzheimer", max_results=5)

        self.assertTrue(result["available"])
        self.assertEqual(result["total_matching"], 4321)
        paper = result["papers"][0]
        self.assertEqual(paper["pmid"], "12345678")
        self.assertEqual(paper["journal"], "Nature Medicine")
        self.assertTrue(paper["url"].endswith("/12345678/"))

    def test_http_error_reports_unavailable(self):
        with patch.object(sources.requests, "get", return_value=FakeResponse({}, status_code=503)):
            result = sources.fetch_literature("metformin")

        self.assertFalse(result["available"])


class RegulatoryTests(unittest.TestCase):
    def test_parses_label(self):
        with patch.object(sources.requests, "get", return_value=FakeResponse(LABEL_RESPONSE)):
            result = sources.fetch_regulatory("metformin", "type 2 diabetes")

        self.assertTrue(result["available"])
        self.assertTrue(result["approved_in_us"])
        self.assertTrue(result["labels"][0]["mentions_indication"])

    def test_no_match_is_an_answer_not_a_failure(self):
        with patch.object(sources.requests, "get", return_value=FakeResponse({}, status_code=404)):
            result = sources.fetch_regulatory("notadrug")

        self.assertTrue(result["available"])
        self.assertFalse(result["approved_in_us"])
        self.assertEqual(result["labels"], [])


class UnconfiguredSourceTests(unittest.TestCase):
    def test_patents_and_market_never_return_figures(self):
        for result in (sources.fetch_patents("metformin"), sources.fetch_market_data("metformin")):
            self.assertFalse(result["available"])
            self.assertIn("configured", result["reason"])
            # No numeric payload of any kind.
            self.assertEqual(set(result) & {"data", "patents", "market_size"}, set())


class TestReportDownload(unittest.TestCase):
    def test_the_pdf_itself_is_sent(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "not-a-real-key"}):
            import pharma_ai_main as main
        from fastapi.testclient import TestClient

        pdf = main.settings.reports_dir / "test_report_download.pdf"
        pdf.parent.mkdir(parents=True, exist_ok=True)
        pdf.write_bytes(b"%PDF-1.4 test")
        self.addCleanup(pdf.unlink)
        answer = TestClient(main.app).get(f"/reports/{pdf.name}")
        self.assertEqual(answer.content, b"%PDF-1.4 test")


if __name__ == "__main__":
    unittest.main(verbosity=2)
