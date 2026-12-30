"""The structured bilingual report: mapping report.json, inline screenshots, bidi isolation, and real PDF renders."""

import unittest

from aljahm import report

RESULT = {
    "target": "http://localhost:3000",
    "vulns_found": 1,
    "confirmed_with_poc": 1,
    "critical_count": 1,
    "high_count": 0,
    "medium_count": 0,
    "low_count": 0,
    "wstg_coverage": ["WSTG-INPV-05", "WSTG-ATHZ-04"],
    "owasp_categories": ["A03:2021 Injection"],
}

REPORT = {
    "target": "http://localhost:3000",
    "scope": {"en": "The Juice Shop web application.", "ar": "تطبيق Juice Shop على الويب."},
    "summary": {"en": "We tested the app and found a serious flaw.", "ar": "اختبرنا التطبيق ووجدنا خللاً خطيراً."},
    "findings": [
        {
            "id": "F1",
            "title": {"en": "SQL injection in search", "ar": "حقن SQL في البحث"},
            "severity": "critical",
            "status": "confirmed",
            "wstg": "WSTG-INPV-05",
            "owasp": "A03:2021 Injection",
            "cwe": "CWE-89",
            "component": "/search",
            "cvss": "9.8 (CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H)",
            "confidence": "high",
            "description": {"en": "The `q` parameter at `/search` is injectable.", "ar": "المعامل `q` في `/search` قابل للحقن."},
            "impact": {"en": "Full read of the database.", "ar": "قراءة كاملة لقاعدة البيانات."},
            "steps": {"en": "Send `' OR 1=1--` to `/search`.", "ar": "أرسل `' OR 1=1--` إلى `/search`."},
            "request": "GET /search?q=' OR 1=1-- HTTP/1.1\nHost: localhost:3000",
            "response": "HTTP/1.1 200 OK\n\n[{...}]",
            "poc": "pocs/sqli.sh",
            "screenshots": [{"path": "shots/sqli.png", "caption": {"en": "SQLi proof", "ar": "إثبات الحقن"}}],
            "remediation": {"en": "Use parameterized queries.", "ar": "استخدم استعلامات مُعاملة."},
            "references": ["https://owasp.org/Top10/A03_2021-Injection/"],
        }
    ],
    "attack_chains": [{"en": "SQLi -> admin token -> account takeover.", "ar": "حقن SQL ← رمز مشرف ← الاستيلاء على الحساب."}],
}

POCS = {"pocs/sqli.sh": "#!/bin/bash\ncurl \"http://localhost:3000/search?q=' OR 1=1--\""}
IMAGES = {"shots/sqli.png": "data:image/png;base64,AAAA", "shots/extra.png": "data:image/png;base64,BBBB"}


META = {"report_id": "20261229-193127-686b00", "version": "1.0", "classification": "Confidential"}


def sample() -> report.ReportData:
    return report.data_from_report_json(
        REPORT, RESULT, POCS, IMAGES, "2026-12-29", report.logo_data_uri(), report.cover_logo_data_uri(), **META
    )


def no_summary() -> report.ReportData:
    stripped = {key: value for key, value in REPORT.items() if key != "summary"}
    return report.data_from_report_json(stripped, RESULT, POCS, IMAGES, "2026-12-29", "", "", **META)


class DataMapping(unittest.TestCase):
    def test_counts_and_target(self) -> None:
        data = sample()
        self.assertTrue(data.valid)
        self.assertEqual(data.target, "http://localhost:3000")
        self.assertEqual(data.vulns_found, 1)
        self.assertEqual(data.counts, {"critical": 1, "high": 0, "medium": 0, "low": 0})
        self.assertEqual(data.wstg_coverage, ("WSTG-INPV-05", "WSTG-ATHZ-04"))

    def test_finding_is_bilingual_with_resolved_proof(self) -> None:
        finding = sample().findings[0]
        self.assertEqual(finding.fid, "F1")
        self.assertEqual(finding.severity, "critical")
        self.assertEqual(finding.status, "confirmed")
        self.assertEqual(finding.cwe, "CWE-89")
        self.assertEqual(finding.title.en, "SQL injection in search")
        self.assertIn("حقن", finding.title.ar)
        self.assertIn("curl", finding.poc_text)
        shot = finding.screenshots[0]
        self.assertEqual(shot.name, "shots/sqli.png")
        self.assertEqual(shot.uri, "data:image/png;base64,AAAA")
        self.assertEqual(shot.figno, 1)
        self.assertEqual(shot.caption.en, "SQLi proof")
        self.assertEqual(finding.references, ("https://owasp.org/Top10/A03_2021-Injection/",))

    def test_unreferenced_image_becomes_other_evidence(self) -> None:
        data = sample()
        self.assertEqual(len(data.other_evidence), 1)
        extra = data.other_evidence[0]
        self.assertEqual(extra.name, "shots/extra.png")
        self.assertEqual(extra.uri, "data:image/png;base64,BBBB")
        # Figure numbering continues past the findings' screenshots.
        self.assertEqual(extra.figno, 2)

    def test_attack_chain_is_bilingual(self) -> None:
        chain = sample().attack_chains[0]
        self.assertIn("takeover", chain.en)
        self.assertIn("الاستيلاء", chain.ar)

    def test_missing_report_is_invalid_and_safe(self) -> None:
        data = report.data_from_report_json(None, {}, {}, {}, "2026-12-29", "", "", **META)
        self.assertFalse(data.valid)
        self.assertEqual(data.target, "the target")
        self.assertEqual(data.findings, ())


class ExecutiveSummary(unittest.TestCase):
    def test_uses_the_agents_own_summary(self) -> None:
        self.assertIn("serious flaw", report.executive_summary(sample(), "en"))

    def test_templated_english_mentions_target_and_counts(self) -> None:
        text = report.executive_summary(no_summary(), "en")
        self.assertIn("localhost:3000", text)
        self.assertIn("1 issue", text)

    def test_templated_arabic_is_arabic(self) -> None:
        self.assertIn("تقييم", report.executive_summary(no_summary(), "ar"))

    def test_clean_bill_of_health(self) -> None:
        data = report.data_from_report_json({"target": "x"}, {"vulns_found": 0}, {}, {}, "2026-12-29", "", "", **META)
        self.assertIn("No confirmed vulnerabilities", report.executive_summary(data, "en"))


class BuildHtml(unittest.TestCase):
    def test_english_body_has_findings_not_arabic(self) -> None:
        body = report._body_html(sample(), "en")
        self.assertIn("Detailed findings", body)
        self.assertIn("SQL injection in search", body)
        self.assertNotIn("الملخّص التنفيذي", body)

    def test_screenshot_is_inline_inside_the_findings_section(self) -> None:
        body = report._body_html(sample(), "en")
        findings_at = body.index('id="findings"')
        image_at = body.index("data:image/png;base64,AAAA")
        chains_at = body.index('id="chains"')
        # The screenshot renders inside the findings section (before the attack-chains section) — inline, not a gallery.
        self.assertLess(findings_at, image_at)
        self.assertLess(image_at, chains_at)

    def test_arabic_body_is_rtl_with_isolated_latin(self) -> None:
        body = report._body_html(sample(), "ar")
        self.assertIn('dir="rtl"', body)
        self.assertIn("الملخّص التنفيذي", body)
        # Latin tokens (WSTG ids, the target, code) are isolated LTR so they do not overlap the Arabic flow.
        self.assertIn('class="ltr"', body)
        self.assertIn("WSTG-INPV-05", body)

    def test_remediation_comes_before_the_raw_evidence(self) -> None:
        body = report._body_html(sample(), "en")
        remediation_at = body.index("Remediation")
        evidence_at = body.index("Supporting evidence")
        self.assertLess(remediation_at, evidence_at)

    def test_findings_summary_table_links_to_each_finding(self) -> None:
        body = report._body_html(sample(), "en")
        self.assertIn("Findings summary", body)
        self.assertIn('href="#F1"', body)
        self.assertIn('id="F1"', body)

    def test_document_control_and_scope_sections_present(self) -> None:
        body = report._body_html(sample(), "en")
        self.assertIn("Document control", body)
        self.assertIn("20261229-193127-686b00", body)
        self.assertIn("Scope and methodology", body)
        self.assertIn("Risk distribution", body)

    def test_screenshot_is_numbered_as_a_figure_with_its_caption(self) -> None:
        body = report._body_html(sample(), "en")
        self.assertIn("Figure 1", body)
        self.assertIn("SQLi proof", body)

    def test_truncated_proof_is_labelled_an_excerpt(self) -> None:
        big = {key: value for key, value in REPORT.items()}
        big_findings = [dict(REPORT["findings"][0])]
        big_findings[0]["response"] = "A" * (report.MAX_PROOF_CHARS + 500)
        big["findings"] = big_findings
        data = report.data_from_report_json(big, RESULT, POCS, IMAGES, "2026-12-29", "", "", **META)
        body = report._body_html(data, "en")
        self.assertIn("(excerpt)", body)
        self.assertIn("truncated", body)

    def test_cover_carries_the_logo_and_title(self) -> None:
        cover_en = report._cover_html(sample(), "en")
        self.assertIn("data:image/svg+xml;base64", cover_en)
        self.assertIn("Penetration Test Report", cover_en)
        cover_ar = report._cover_html(sample(), "ar")
        self.assertIn('dir="rtl"', cover_ar)
        self.assertIn("تقرير اختبار الاختراق", cover_ar)


class RenderPdf(unittest.TestCase):
    def test_each_language_renders(self) -> None:
        for lang in ("en", "ar"):
            pdf = report.generate(sample(), lang)
            self.assertTrue(pdf.startswith(b"%PDF-"), lang)
            self.assertGreater(len(pdf), 5000)

    def test_invalid_report_still_renders_a_notice(self) -> None:
        data = report.data_from_report_json(
            None, RESULT, {}, {}, "2026-12-29", report.logo_data_uri(), report.cover_logo_data_uri(), **META
        )
        pdf = report.generate(data, "en")
        self.assertTrue(pdf.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
