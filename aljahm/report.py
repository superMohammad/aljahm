"""Render a run's structured report (/work/report.json, which the agent fills) into two official PDF reports — one
fully English, one fully Arabic.

The agent fills a fixed template; this module only renders it. Each language is built as a styled HTML document and
turned into PDF by the Chromium that Playwright already ships. The header-less cover and the headed body are rendered
separately and joined with `pdfunite`, so the cover carries no running header and stays unnumbered. Arabic is laid out
right-to-left with every command, URL and code span isolated left-to-right, so non-Arabic tokens never overlap the
Arabic flow. Screenshots are shown inline under the finding they prove, numbered as figures and height-capped so one
oversized capture can never flow across several pages. The design is strictly monochrome: severity reads through weight,
fill and labels, never colour.

Page numbers in the table of contents and the findings-summary table are not emitted: the stdlib + Chromium print path
has no cross-reference paginator, and a JavaScript paginator (Paged.js) would break the project's no-build rule. Those
entries are clickable anchors instead.
"""

import base64
import html
import re
import shutil
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from aljahm.jsontypes import JsonObject

STATIC = Path(__file__).resolve().parent / "web" / "static"
SCREENSHOT_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
SEVERITIES = ("critical", "high", "medium", "low")
LANGS = ("en", "ar")
MAX_PROOF_CHARS = 8000
MAX_PROOF_LINES = 60
POC_MAX_CHARS = 4000
POC_MAX_LINES = 45
STATUSES = ("confirmed", "partially_verified", "potential", "inconclusive")

TEXT = {
    "en": {
        "dir": "ltr",
        "report_title": "Penetration Test Report",
        "subtitle": "Security assessment — findings and proof",
        "prepared": "Prepared on",
        "target": "Target",
        "report_id": "Report ID",
        "version": "Version",
        "classification": "Classification",
        "confidential": "Confidential",
        "contents": "Contents",
        "control_h": "Document control",
        "confidentiality_note": "This report contains confidential security findings. Handle, store and share it only "
        "with people authorised to receive it.",
        "summary_h": "Executive summary",
        "scope_h": "Scope and methodology",
        "scope_label": "Scope",
        "methodology_label": "Methodology",
        "methodology_body": "The assessment followed the OWASP Web Security Testing Guide (WSTG) and is mapped to the "
        "OWASP Top 10. Each confirmed finding is reproduced with a working proof — a script, or the raw request and "
        "response. The areas and categories exercised are listed below.",
        "limitations_label": "Limitations",
        "overview_h": "Findings at a glance",
        "risk_dist": "Risk distribution",
        "col_severity": "Severity",
        "col_findings": "Findings",
        "col_percent": "Share",
        "priorities": "Remediation priority",
        "priorities_none": "No critical or high-severity findings were confirmed.",
        "summary_table_h": "Findings summary",
        "col_id": "ID",
        "col_finding": "Finding",
        "col_status": "Status",
        "findings_h": "Detailed findings",
        "chains_h": "Attack chains",
        "evidence_h": "Additional evidence",
        "coverage": "Areas tested (OWASP WSTG)",
        "owasp": "OWASP Top 10",
        "total": "Confirmed findings",
        "with_poc": "Proven with a PoC",
        "f_desc": "Description",
        "f_impact": "Impact",
        "f_steps": "Steps to reproduce",
        "f_proof": "Supporting evidence",
        "f_request": "Request",
        "f_response": "Response",
        "f_poc": "Proof of concept",
        "f_remediation": "Remediation",
        "f_verification": "Verification",
        "f_screens": "Screenshots",
        "f_references": "References",
        "f_cwe": "CWE",
        "f_component": "Affected component",
        "f_cvss": "CVSS",
        "f_confidence": "Confidence",
        "figure": "Figure",
        "excerpt": "(excerpt)",
        "truncated": "… [truncated for length]",
        "status_confirmed": "Confirmed — directly supported by the recorded evidence.",
        "status_partially_verified": "Partially verified — only part of the stated outcome was demonstrated.",
        "status_potential": "Potential impact — a possible consequence that remains unverified.",
        "status_inconclusive": "Inconclusive — the evidence gathered is insufficient.",
        "status_short_confirmed": "Confirmed",
        "status_short_partially_verified": "Partially verified",
        "status_short_potential": "Potential",
        "status_short_inconclusive": "Inconclusive",
        "none_findings": "No confirmed findings were recorded for this assessment.",
        "not_produced_title": "Structured report not available",
        "not_produced_body": "This run did not produce a valid structured report at /work/report.json, so there is "
        "nothing to render here. The in-run report validator returns the exact problems to the agent so they can be "
        "fixed and the report regenerated.",
        "footer": "Generated by ALJAHM workspace",
    },
    "ar": {
        "dir": "rtl",
        "report_title": "تقرير اختبار الاختراق",
        "subtitle": "تقييم أمني — النتائج والإثبات",
        "prepared": "أُعدّ بتاريخ",
        "target": "الهدف",
        "report_id": "معرّف التقرير",
        "version": "الإصدار",
        "classification": "التصنيف",
        "confidential": "سرّي",
        "contents": "المحتويات",
        "control_h": "ضبط الوثيقة",
        "confidentiality_note": "يحتوي هذا التقرير على نتائج أمنية سرّية. تعامل معه وخزّنه وشاركه فقط مع الأشخاص المصرّح "
        "لهم باستلامه.",
        "summary_h": "الملخّص التنفيذي",
        "scope_h": "النطاق والمنهجية",
        "scope_label": "النطاق",
        "methodology_label": "المنهجية",
        "methodology_body": "اتّبع التقييم دليل OWASP لاختبار أمن الويب (WSTG) وجرى ربطه بقائمة OWASP Top 10. كل نتيجة "
        "مؤكَّدة مُثبتة بإثبات عملي — سكربت، أو الطلب والاستجابة الخام. المجالات والفئات التي جرى اختبارها مذكورة أدناه.",
        "limitations_label": "القيود",
        "overview_h": "النتائج باختصار",
        "risk_dist": "توزيع المخاطر",
        "col_severity": "الخطورة",
        "col_findings": "النتائج",
        "col_percent": "النسبة",
        "priorities": "أولوية المعالجة",
        "priorities_none": "لم تُؤكَّد أي نتائج حرجة أو عالية الخطورة.",
        "summary_table_h": "ملخّص النتائج",
        "col_id": "المعرّف",
        "col_finding": "النتيجة",
        "col_status": "الحالة",
        "findings_h": "النتائج التفصيلية",
        "chains_h": "سلاسل الهجوم",
        "evidence_h": "أدلة إضافية",
        "coverage": "المجالات المختبَرة (OWASP WSTG)",
        "owasp": "OWASP Top 10",
        "total": "النتائج المؤكَّدة",
        "with_poc": "مثبتة بنموذج استغلال",
        "f_desc": "الوصف",
        "f_impact": "الأثر",
        "f_steps": "خطوات إعادة الإنتاج",
        "f_proof": "الأدلة الداعمة",
        "f_request": "الطلب",
        "f_response": "الاستجابة",
        "f_poc": "نموذج الاستغلال",
        "f_remediation": "المعالجة",
        "f_verification": "التحقّق",
        "f_screens": "لقطات الشاشة",
        "f_references": "المراجع",
        "f_cwe": "CWE",
        "f_component": "المكوّن المتأثّر",
        "f_cvss": "CVSS",
        "f_confidence": "الثقة",
        "figure": "شكل",
        "excerpt": "(مقتطف)",
        "truncated": "… [اختُصر للطول]",
        "status_confirmed": "مؤكَّد — مدعوم مباشرةً بالأدلة المسجَّلة.",
        "status_partially_verified": "مؤكَّد جزئياً — أُثبت جزء فقط من النتيجة المذكورة.",
        "status_potential": "أثر محتمل — نتيجة ممكنة لم تُتحقَّق بعد.",
        "status_inconclusive": "غير حاسم — الأدلة المجموعة غير كافية.",
        "status_short_confirmed": "مؤكَّد",
        "status_short_partially_verified": "مؤكَّد جزئياً",
        "status_short_potential": "محتمل",
        "status_short_inconclusive": "غير حاسم",
        "none_findings": "لم تُسجَّل أي نتائج مؤكَّدة في هذا التقييم.",
        "not_produced_title": "التقرير المنظَّم غير متوفّر",
        "not_produced_body": "لم يُنتج هذا التشغيل تقريراً منظَّماً صالحاً في /work/report.json، لذا لا يوجد ما يُعرَض "
        "هنا. يُعيد مدقّق التقرير أثناء التشغيل المشكلات المحددة إلى الوكيل لإصلاحها وإعادة توليد التقرير.",
        "footer": "أُنشئ بواسطة ALJAHM workspace",
    },
}

SEVERITY_LABEL = {
    "en": {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low"},
    "ar": {"critical": "حرجة", "high": "عالية", "medium": "متوسطة", "low": "منخفضة"},
}


@dataclass(frozen=True)
class Bilingual:
    en: str
    ar: str

    def text(self, lang: str) -> str:
        return self.ar if lang == "ar" else self.en


@dataclass(frozen=True)
class Shot:
    """One inline screenshot: its figure number, its path under /work, an optional caption, and its data URI."""

    figno: int
    name: str
    caption: Bilingual
    uri: str


@dataclass(frozen=True)
class Finding:
    fid: str
    title: Bilingual
    severity: str
    status: str
    wstg: str
    owasp: str
    cwe: str
    component: str
    cvss: str
    confidence: str
    description: Bilingual
    impact: Bilingual
    steps: Bilingual
    request: str
    response: str
    poc_name: str
    poc_text: str
    screenshots: tuple[Shot, ...]
    remediation: Bilingual
    references: tuple[str, ...]


@dataclass(frozen=True)
class ReportData:
    valid: bool
    target: str
    date: str
    report_id: str
    version: str
    classification: str
    scope: Bilingual
    limitations: Bilingual
    summary: Bilingual
    counts: dict[str, int]
    vulns_found: int
    confirmed_with_poc: int
    findings: tuple[Finding, ...]
    attack_chains: tuple[Bilingual, ...]
    wstg_coverage: tuple[str, ...]
    owasp_categories: tuple[str, ...]
    other_evidence: tuple[Shot, ...]
    logo_uri: str
    cover_logo_uri: str


def file_data_uri(path: Path) -> str:
    kind = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".gif": "image/gif", ".woff2": "font/woff2",
        ".svg": "image/svg+xml",
    }.get(path.suffix.lower(), "application/octet-stream")
    return f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def logo_data_uri() -> str:
    mark = STATIC / "img" / "logo-mark.png"
    return file_data_uri(mark) if mark.is_file() else ""


def cover_logo_data_uri() -> str:
    """The full brand logo shown on the report cover only; the running header keeps the small mark."""
    mark = STATIC / "img" / "Logo.svg"
    return file_data_uri(mark) if mark.is_file() else ""


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _str(container: object, key: str) -> str:
    return str(container.get(key, "")).strip() if isinstance(container, Mapping) else ""


def _bi(container: object, key: str) -> Bilingual:
    value = container.get(key) if isinstance(container, Mapping) else None
    if isinstance(value, Mapping):
        return Bilingual(str(value.get("en", "")).strip(), str(value.get("ar", "")).strip())
    if isinstance(value, str):
        return Bilingual(value.strip(), value.strip())
    return Bilingual("", "")


def _strings(container: object, key: str) -> tuple[str, ...]:
    value = container.get(key) if isinstance(container, Mapping) else None
    return tuple(str(item).strip() for item in value if str(item).strip()) if isinstance(value, list) else ()


def _shot_refs(item: Mapping[str, object]) -> tuple[tuple[str, Bilingual], ...]:
    """Read a finding's screenshots, accepting both a bare path string and a {path, caption} object."""
    refs = item.get("screenshots")
    pairs: list[tuple[str, Bilingual]] = []
    for ref in refs if isinstance(refs, list) else []:
        if isinstance(ref, str):
            pairs.append((ref.strip(), Bilingual("", "")))
        elif isinstance(ref, Mapping):
            pairs.append((str(ref.get("path", "")).strip(), _bi(ref, "caption")))
    return tuple(pairs)


def data_from_report_json(
    report: object, result: JsonObject, pocs: Mapping[str, str], images: Mapping[str, str],
    date: str, logo_uri: str, cover_logo_uri: str, report_id: str, version: str, classification: str,
) -> ReportData:
    """Build the render model from the agent-filled /work/report.json, keyed to the submitted result for the counts."""
    counts = {level: _int(result.get(f"{level}_count")) for level in SEVERITIES}
    vulns_found = _int(result.get("vulns_found"))
    confirmed_with_poc = _int(result.get("confirmed_with_poc"))
    wstg_coverage = _strings(result, "wstg_coverage")
    owasp_categories = _strings(result, "owasp_categories")
    if not isinstance(report, Mapping):
        return ReportData(
            valid=False, target=str(result.get("target") or "the target"), date=date, report_id=report_id,
            version=version, classification=classification, scope=Bilingual("", ""), limitations=Bilingual("", ""),
            summary=Bilingual("", ""), counts=counts, vulns_found=vulns_found, confirmed_with_poc=confirmed_with_poc,
            findings=(), attack_chains=(), wstg_coverage=wstg_coverage, owasp_categories=owasp_categories,
            other_evidence=(), logo_uri=logo_uri, cover_logo_uri=cover_logo_uri,
        )
    findings: list[Finding] = []
    referenced: set[str] = set()
    figno = 0
    raw_findings = report.get("findings")
    for item in raw_findings if isinstance(raw_findings, list) else []:
        if not isinstance(item, Mapping):
            continue
        shots: list[Shot] = []
        for name, caption in _shot_refs(item):
            if name in images:
                figno += 1
                shots.append(Shot(figno=figno, name=name, caption=caption, uri=images[name]))
                referenced.add(name)
        poc_ref = _str(item, "poc")
        findings.append(Finding(
            fid=_str(item, "id"), title=_bi(item, "title"), severity=_str(item, "severity").lower(),
            status=_str(item, "status").lower(), wstg=_str(item, "wstg"), owasp=_str(item, "owasp"),
            cwe=_str(item, "cwe"), component=_str(item, "component"), cvss=_str(item, "cvss"),
            confidence=_str(item, "confidence"), description=_bi(item, "description"), impact=_bi(item, "impact"),
            steps=_bi(item, "steps"), request=str(item.get("request", "")), response=str(item.get("response", "")),
            poc_name=poc_ref, poc_text=pocs.get(poc_ref, ""), screenshots=tuple(shots),
            remediation=_bi(item, "remediation"), references=_strings(item, "references"),
        ))
    chains: list[Bilingual] = []
    raw_chains = report.get("attack_chains")
    for chain in raw_chains if isinstance(raw_chains, list) else []:
        if isinstance(chain, Mapping):
            chains.append(Bilingual(str(chain.get("en", "")).strip(), str(chain.get("ar", "")).strip()))
        elif isinstance(chain, str):
            chains.append(Bilingual(chain.strip(), chain.strip()))
    other: list[Shot] = []
    for name, uri in images.items():
        if name not in referenced:
            figno += 1
            other.append(Shot(figno=figno, name=name, caption=Bilingual("", ""), uri=uri))
    return ReportData(
        valid=True, target=str(report.get("target") or result.get("target") or "the target"), date=date,
        report_id=report_id, version=version, classification=classification, scope=_bi(report, "scope"),
        limitations=_bi(report, "limitations"), summary=_bi(report, "summary"), counts=counts,
        vulns_found=vulns_found, confirmed_with_poc=confirmed_with_poc, findings=tuple(findings),
        attack_chains=tuple(chains), wstg_coverage=wstg_coverage, owasp_categories=owasp_categories,
        other_evidence=tuple(other), logo_uri=logo_uri, cover_logo_uri=cover_logo_uri,
    )


def executive_summary(data: ReportData, lang: str) -> str:
    """The agent's own plain-language summary when present, else a templated one built from the counts."""
    written = data.summary.text(lang)
    if written:
        return _prose(written, lang)
    counts, total = data.counts, data.vulns_found
    crit, high, medium, low = (counts[level] for level in SEVERITIES)
    if lang == "ar":
        if total == 0:
            lead = "لم تُؤكَّد أي ثغرة في المجالات المختبَرة، وهذه إشارة جيدة، لكن لا يوجد اختبار شامل تماماً."
        elif crit:
            lead = "أخطرها قد يسمح لمهاجم بالسيطرة أو الوصول إلى بيانات لا يجب أن يراها، لذا يجب إصلاحه أولاً."
        elif high:
            lead = "عدد منها خطير ويجب معالجته بسرعة."
        else:
            lead = "لا شيء منها حرج، لكنها مجتمعةً تُضعف النظام ويُستحسن معالجتها."
        body = (
            f"يغطّي هذا التقرير تقييماً أمنياً للهدف {{t}}، أُجري بتاريخ {html.escape(data.date)}. "
            f"تأكّد إجمالاً وجود {total} نتيجة: {crit} حرجة، و{high} عالية، و{medium} متوسطة، و{low} منخفضة. {lead} "
            "تشرح الأقسام التالية كل ثغرة بلغة بسيطة، وتبيّن كيف أُثبتت، وتقدّم خطوة واضحة لإصلاحها."
        )
        return f'<p>{body.format(t=_ltr(data.target))}</p>'
    if total == 0:
        lead = "No confirmed vulnerabilities were found in the areas tested — a good sign, though no test is exhaustive."
    elif crit:
        lead = "The most serious would let an attacker take control or reach data they should never see, so fix it first."
    elif high:
        lead = "Several of these are serious and should be addressed quickly."
    else:
        lead = "None are critical, but together they weaken the system and are worth tidying up."
    body = (
        f"This report covers a security assessment of {html.escape(data.target)}, carried out on "
        f"{html.escape(data.date)}. In total, {total} issue(s) were confirmed: {crit} critical, {high} high, "
        f"{medium} medium and {low} low. {lead} The sections below explain each weakness in plain terms, show how it "
        "was proven, and give a clear fix."
    )
    return f"<p>{body}</p>"


_CODE_SPAN = re.compile(r"`([^`]+)`")
_URLISH = re.compile(r"(https?://[^\s<]+|/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{2,})")


def _ltr(text: str) -> str:
    """Isolate a Latin / code / URL token so it reads left-to-right inside right-to-left Arabic, with no overlap."""
    return f'<bdi class="ltr">{html.escape(text)}</bdi>'


def _prose(text: str, lang: str) -> str:
    """Escape prose, wrap `code` spans and bare URLs/paths as isolated LTR runs, and split into paragraphs."""
    rendered: list[str] = []
    for index, part in enumerate(_CODE_SPAN.split(text)):
        if index % 2 == 1:
            rendered.append(f"<code>{html.escape(part)}</code>")
        else:
            rendered.append(_URLISH.sub(lambda match: f'<bdi class="ltr">{match.group(0)}</bdi>', html.escape(part)))
    joined = "".join(rendered)
    paragraphs = [block.strip() for block in re.split(r"\n\s*\n", joined) if block.strip()]
    return "".join(f'<p>{block.replace(chr(10), "<br>")}</p>' for block in paragraphs) or "<p></p>"


def _clip(text: str, char_limit: int, line_limit: int) -> tuple[str, bool]:
    """Trim a proof block to a readable excerpt — at most one page — and report whether it was cut, so the label and a
    pointer to the full artifact can say so honestly. Caps on both characters and lines, whichever bites first."""
    lines = text.splitlines()
    clipped = text
    truncated = False
    if len(lines) > line_limit:
        clipped = "\n".join(lines[:line_limit])
        truncated = True
    if len(clipped) > char_limit:
        clipped = clipped[:char_limit].rstrip()
        truncated = True
    return clipped, truncated


def _font_face() -> str:
    faces = []
    for name, file in (("Geist", "geist.woff2"), ("Geist Mono", "geist-mono.woff2")):
        path = STATIC / "fonts" / file
        if path.is_file():
            faces.append(
                f"@font-face{{font-family:'{name}';src:url('{file_data_uri(path)}') format('woff2');font-display:swap}}"
            )
    return "".join(faces)


def _chips(items: Sequence[str]) -> str:
    return "".join(f'<span class="chip">{_ltr(item)}</span>' for item in items)


def _pct(part: int, total: int) -> str:
    return f"{round(part / total * 100, 1)}%" if total else "0%"


def _risk_table(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    total = data.vulns_found
    rows = "".join(
        f'<tr><td>{SEVERITY_LABEL[lang][level]}</td><td class="num">{data.counts[level]}</td>'
        f'<td class="num">{_pct(data.counts[level], total)}</td></tr>'
        for level in SEVERITIES
    )
    totals = (f'<tr class="trow"><td>{label["total"]}</td><td class="num">{total}</td>'
              f'<td class="num">{_pct(total, total)}</td></tr>')
    return (
        f'<h3>{label["risk_dist"]}</h3>'
        f'<table class="grid"><thead><tr><th>{label["col_severity"]}</th>'
        f'<th class="num">{label["col_findings"]}</th><th class="num">{label["col_percent"]}</th></tr></thead>'
        f'<tbody>{rows}{totals}</tbody></table>'
    )


def _priorities(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    top = [f for f in data.findings if f.severity in ("critical", "high")]
    if not top:
        return f'<h3>{label["priorities"]}</h3><p>{label["priorities_none"]}</p>'
    items = "".join(
        f'<li><a href="#{html.escape(f.fid)}">{_ltr(f.fid)} · {html.escape(f.title.text(lang))}</a> '
        f'<span class="sevtag sev-{f.severity}">{SEVERITY_LABEL[lang].get(f.severity, f.severity)}</span></li>'
        for f in top
    )
    return f'<h3>{label["priorities"]}</h3><ul class="plain">{items}</ul>'


def _overview(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    tiles = "".join(
        f'<div class="tile sev-{level}"><div class="num">{data.counts[level]}</div>'
        f'<div class="lbl">{SEVERITY_LABEL[lang][level]}</div></div>'
        for level in SEVERITIES
    )
    cards = (
        f'<div class="tiles"><div class="tile total"><div class="num">{data.vulns_found}</div>'
        f'<div class="lbl">{label["total"]}</div></div>{tiles}'
        f'<div class="tile"><div class="num">{data.confirmed_with_poc}</div>'
        f'<div class="lbl">{label["with_poc"]}</div></div></div>'
    )
    return cards + _risk_table(data, lang) + _priorities(data, lang)


def _scope_method(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    parts: list[str] = []
    scope = data.scope.text(lang)
    if scope:
        parts.append(f'<h3>{label["scope_label"]}</h3><div class="prose">{_prose(scope, lang)}</div>')
    parts.append(f'<h3>{label["methodology_label"]}</h3><p>{label["methodology_body"]}</p>')
    if data.wstg_coverage:
        parts.append(f'<h4>{label["coverage"]}</h4><div class="chips">{_chips(data.wstg_coverage)}</div>')
    if data.owasp_categories:
        parts.append(f'<h4>{label["owasp"]}</h4><div class="chips">{_chips(data.owasp_categories)}</div>')
    limitations = data.limitations.text(lang)
    body = _prose(limitations, lang) if limitations else _default_limitations(data, lang)
    parts.append(f'<h3>{label["limitations_label"]}</h3><div class="prose">{body}</div>')
    return "".join(parts)


def _default_limitations(data: ReportData, lang: str) -> str:
    target = _ltr(data.target)
    date = html.escape(data.date)
    if lang == "ar":
        return (f'<p>أُجري هذا التقييم على {target} بتاريخ {date}. وهو تقييم آلي بمساعدة وكيل، '
                "ويغطّي المجالات المذكورة أعلاه فقط؛ قد توجد مشكلات خارج هذا النطاق لم تُختبر.</p>")
    return (f'<p>This assessment was carried out against {target} on {date}. It is an automated, assistant-driven '
            "assessment covering only the areas listed above; issues outside that scope were not tested.</p>")


def _doc_control(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    classification = label["confidential"] if data.classification.strip().lower() == "confidential" \
        else html.escape(data.classification)
    rows = [
        (label["report_id"], _ltr(data.report_id)),
        (label["version"], _ltr(data.version)),
        (label["prepared"], html.escape(data.date)),
        (label["target"], _ltr(data.target)),
        (label["classification"], classification),
    ]
    body = "".join(f'<tr><th>{key}</th><td>{value}</td></tr>' for key, value in rows if value)
    return (
        f'<table class="meta"><tbody>{body}</tbody></table>'
        f'<p class="muted">{label["confidentiality_note"]}</p>'
    )


def _figure(shot: Shot, fid: str, fallback: str, lang: str) -> str:
    cap = shot.caption.text(lang) or fallback
    prefix = f'{TEXT[lang]["figure"]} {shot.figno}'
    head = f"{prefix} — {_ltr(fid)}: {html.escape(cap)}" if fid else f"{prefix}: {html.escape(cap)}"
    path = f'<span class="fpath">{_ltr(shot.name)}</span>' if shot.name else ""
    return f'<figure><img src="{shot.uri}" alt=""><figcaption>{head}{path}</figcaption></figure>'


def _proof_block(label: str, truncated: bool, excerpt: str, body: str, css: str) -> str:
    title = f"{label} {excerpt}" if truncated else label
    return f'<div class="plabel">{title}</div><pre class="ltr-block{css}">{body}</pre>'


def _finding(finding: Finding, lang: str) -> str:
    label = TEXT[lang]
    severity = SEVERITY_LABEL[lang].get(finding.severity, finding.severity)
    title = html.escape(finding.title.text(lang)) or _ltr(finding.fid)
    head = (
        f'<div class="finding-top">'
        f'<div class="finding-head"><h3>{_ltr(finding.fid)} · {title}</h3>'
        f'<span class="sevtag sev-{finding.severity}">{severity}</span></div>'
    )
    meta_bits = [_ltr(bit) for bit in (finding.wstg, finding.owasp, finding.cwe, finding.component, finding.cvss) if bit]
    if meta_bits:
        head += f'<div class="fmeta">{" · ".join(meta_bits)}</div>'
    parts = [head]
    desc = finding.description.text(lang)
    if desc:
        parts.append(f'<h4>{label["f_desc"]}</h4><div class="prose">{_prose(desc, lang)}</div>')
    parts.append("</div>")  # close .finding-top (head + meta + first description kept together)
    impact = finding.impact.text(lang)
    if impact:
        parts.append(f'<h4>{label["f_impact"]}</h4><div class="prose">{_prose(impact, lang)}</div>')
    remediation = finding.remediation.text(lang)
    if remediation:
        parts.append(f'<h4>{label["f_remediation"]}</h4><div class="prose">{_prose(remediation, lang)}</div>')
    verification = _verification(finding, lang)
    if verification:
        parts.append(f'<h4>{label["f_verification"]}</h4><div class="prose">{verification}</div>')
    parts.append(_evidence(finding, lang))
    if finding.references:
        refs = "".join(f"<li>{_ltr(ref)}</li>" for ref in finding.references)
        parts.append(f'<h4>{label["f_references"]}</h4><ul class="refs">{refs}</ul>')
    return f'<div class="finding" id="{html.escape(finding.fid)}">{"".join(parts)}</div>'


def _verification(finding: Finding, lang: str) -> str:
    label = TEXT[lang]
    status = finding.status if finding.status in STATUSES else ""
    line = label[f"status_{status}"] if status else ""
    if finding.confidence:
        conf = f'{label["f_confidence"]}: {_ltr(finding.confidence)}'
        line = f"{line} · {conf}" if line else conf
    return f"<p>{line}</p>" if line else ""


def _evidence(finding: Finding, lang: str) -> str:
    label = TEXT[lang]
    parts: list[str] = []
    steps = finding.steps.text(lang)
    if steps:
        parts.append(f'<h4>{label["f_steps"]}</h4><div class="prose">{_prose(steps, lang)}</div>')
    proof: list[str] = []
    if finding.request.strip():
        body, cut = _clip(finding.request, MAX_PROOF_CHARS, MAX_PROOF_LINES)
        proof.append(_proof_block(label["f_request"], cut, label["excerpt"], _proof_text(body, cut, lang), ""))
    if finding.response.strip():
        body, cut = _clip(finding.response, MAX_PROOF_CHARS, MAX_PROOF_LINES)
        proof.append(_proof_block(label["f_response"], cut, label["excerpt"], _proof_text(body, cut, lang), ""))
    if finding.poc_text.strip():
        body, cut = _clip(finding.poc_text, POC_MAX_CHARS, POC_MAX_LINES)
        poc_label = f'{label["f_poc"]}: {_ltr(finding.poc_name)}'
        proof.append(_proof_block(poc_label, cut, label["excerpt"], _proof_text(body, cut, lang), " poc"))
    if proof:
        parts.append("".join(proof))
    if finding.screenshots:
        figures = "".join(_figure(shot, finding.fid, finding.title.text(lang), lang) for shot in finding.screenshots)
        parts.append(f'<h4>{label["f_screens"]}</h4><div class="shots">{figures}</div>')
    if not parts:
        return ""
    return f'<h4 class="evidence-h">{label["f_proof"]}</h4>{"".join(parts)}'


def _proof_text(body: str, truncated: bool, lang: str) -> str:
    text = html.escape(body)
    return f'{text}\n{html.escape(TEXT[lang]["truncated"])}' if truncated else text


def _section(section_id: str, heading: str, body: str) -> str:
    return f'<section id="{section_id}"><h2>{heading}</h2>{body}</section>'


def _findings_summary(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    rows = "".join(
        f'<tr><td>{_ltr(f.fid)}</td>'
        f'<td><a href="#{html.escape(f.fid)}">{html.escape(f.title.text(lang))}</a></td>'
        f'<td><span class="sevtag sev-{f.severity}">{SEVERITY_LABEL[lang].get(f.severity, f.severity)}</span></td>'
        f'<td>{_status_short(f, lang)}</td></tr>'
        for f in data.findings
    )
    return (
        f'<table class="grid summary"><thead><tr><th>{label["col_id"]}</th><th>{label["col_finding"]}</th>'
        f'<th>{label["col_severity"]}</th><th>{label["col_status"]}</th></tr></thead><tbody>{rows}</tbody></table>'
    )


def _status_short(finding: Finding, lang: str) -> str:
    status = finding.status if finding.status in STATUSES else ""
    return TEXT[lang][f"status_short_{status}"] if status else "—"


def _contents(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    rows = [
        ("control", label["control_h"]), ("summary", label["summary_h"]), ("scope", label["scope_h"]),
        ("overview", label["overview_h"]), ("summary_table", label["summary_table_h"]),
        ("findings", label["findings_h"]),
    ]
    if data.attack_chains:
        rows.append(("chains", label["chains_h"]))
    if data.other_evidence:
        rows.append(("evidence", label["evidence_h"]))
    items = "".join(f'<li><a href="#{anchor}">{heading}</a></li>' for anchor, heading in rows)
    return f'<section class="toc"><h2>{label["contents"]}</h2><ol>{items}</ol></section>'


def _sections(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    if data.findings:
        findings_body = "".join(_finding(finding, lang) for finding in data.findings)
        summary_table = _findings_summary(data, lang)
    else:
        findings_body = f'<p class="muted">{label["none_findings"]}</p>'
        summary_table = f'<p class="muted">{label["none_findings"]}</p>'
    parts = [
        _contents(data, lang),
        _section("control", label["control_h"], _doc_control(data, lang)),
        _section("summary", label["summary_h"], f'<div class="lede">{executive_summary(data, lang)}</div>'),
        _section("scope", label["scope_h"], _scope_method(data, lang)),
        _section("overview", label["overview_h"], _overview(data, lang)),
        _section("summary_table", label["summary_table_h"], summary_table),
        _section("findings", label["findings_h"], findings_body),
    ]
    if data.attack_chains:
        chains = "".join(f'<li>{_prose(chain.text(lang), lang)}</li>' for chain in data.attack_chains)
        parts.append(_section("chains", label["chains_h"], f'<ol class="chains">{chains}</ol>'))
    if data.other_evidence:
        figures = "".join(_figure(shot, "", shot.name, lang) for shot in data.other_evidence)
        parts.append(_section("evidence", label["evidence_h"], f'<div class="shots">{figures}</div>'))
    return "".join(parts)


def _not_produced(lang: str) -> str:
    label = TEXT[lang]
    return _section("notice", label["not_produced_title"], f'<p class="muted">{label["not_produced_body"]}</p>')


def _cover_html(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    logo = f'<img class="cover-logo" src="{data.cover_logo_uri}" alt="">' if data.cover_logo_uri else ""
    target = _ltr(data.target) if lang == "ar" else html.escape(data.target)
    classification = label["confidential"] if data.classification.strip().lower() == "confidential" \
        else html.escape(data.classification)
    meta = [
        (label["target"], target),
        (label["report_id"], _ltr(data.report_id)),
        (label["version"], _ltr(data.version)),
        (label["prepared"], html.escape(data.date)),
        (label["classification"], classification),
    ]
    rows = "".join(f"<dt>{key}</dt><dd>{value}</dd>" for key, value in meta if value)
    return (
        f'<!doctype html><html lang="{lang}" dir="{label["dir"]}"><head><meta charset="utf-8">'
        f'<title>{label["report_title"]}</title><style>{_font_face()}{_COVER_STYLE}</style></head><body>'
        f'<div class="cover">{logo}<h1>{label["report_title"]}</h1>'
        f'<p class="cover-sub">{label["subtitle"]}</p>'
        f'<dl class="cover-meta">{rows}</dl></div></body></html>'
    )


def _body_html(data: ReportData, lang: str) -> str:
    label = TEXT[lang]
    body = _sections(data, lang) if data.valid else _not_produced(lang)
    return (
        f'<!doctype html><html lang="{lang}" dir="{label["dir"]}"><head><meta charset="utf-8">'
        f'<title>{label["report_title"]}</title><style>{_font_face()}{_STYLE}</style></head><body>{body}</body></html>'
    )


def _running_header(data: ReportData, lang: str) -> str:
    """A repeating letterhead for every body page (never the cover): the logo and the report title. Inline styles only."""
    label = TEXT[lang]
    logo = (
        f'<img src="{data.logo_uri}" style="height:12px;width:12px;object-fit:contain;margin:0 6px;">'
        if data.logo_uri else ""
    )
    return (
        f'<div dir="{label["dir"]}" style="width:100%;margin:0;padding:0 14mm;font-family:sans-serif;'
        f'font-size:8px;color:#555;display:flex;align-items:center;justify-content:space-between;">'
        f'<span style="display:flex;align-items:center;">{logo}'
        f'<span style="font-weight:600;color:#111;">{html.escape(label["report_title"])}</span></span>'
        f'<span style="color:#888;" dir="ltr">{html.escape(data.target)}</span></div>'
    )


def _running_footer(lang: str) -> str:
    foot = html.escape(TEXT[lang]["footer"])
    return (
        '<div style="width:100%;margin:0;padding:0 14mm;font-family:sans-serif;font-size:8px;'
        'color:#888;display:flex;align-items:center;justify-content:space-between;">'
        f'<span>{foot}</span>'
        '<span dir="ltr"><span class="pageNumber"></span> / <span class="totalPages"></span></span></div>'
    )


def _assemble(cover_pdf: bytes, body_pdf: bytes) -> bytes:
    """Join the header-less cover and the headed body into one PDF with pdfunite (or Ghostscript as a fallback)."""
    pdfunite = shutil.which("pdfunite")
    ghostscript = shutil.which("gs")
    if not pdfunite and not ghostscript:
        raise RuntimeError("the report needs pdfunite (poppler-utils) or gs (ghostscript) to assemble its pages")
    with tempfile.TemporaryDirectory() as folder:
        cover = Path(folder) / "cover.pdf"
        body = Path(folder) / "body.pdf"
        out = Path(folder) / "report.pdf"
        cover.write_bytes(cover_pdf)
        body.write_bytes(body_pdf)
        if pdfunite:
            command = [pdfunite, str(cover), str(body), str(out)]
        else:
            command = [str(ghostscript), "-q", "-dNOPAUSE", "-dBATCH", "-sDEVICE=pdfwrite",
                       f"-sOutputFile={out}", str(cover), str(body)]
        subprocess.run(command, check=True, capture_output=True)
        return out.read_bytes()


def render_pdf(cover_html: str, body_html: str, header_html: str, footer_html: str) -> bytes:
    """Render the cover (no header/footer) and the body (running header + footer) and join them with pdfunite."""
    from playwright.sync_api import sync_playwright

    playwright = sync_playwright().start()
    try:
        browser = playwright.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            context = browser.new_context()
            cover_page = context.new_page()
            cover_page.set_content(cover_html, wait_until="networkidle")
            cover_pdf = cover_page.pdf(
                format="A4", print_background=True,
                margin={"top": "0", "bottom": "0", "left": "0", "right": "0"},
            )
            body_page = context.new_page()
            body_page.set_content(body_html, wait_until="networkidle")
            body_pdf = body_page.pdf(
                format="A4", print_background=True,
                display_header_footer=True, header_template=header_html, footer_template=footer_html,
                margin={"top": "18mm", "bottom": "16mm", "left": "14mm", "right": "14mm"},
            )
        finally:
            browser.close()
    finally:
        playwright.stop()
    return _assemble(cover_pdf, body_pdf)


def generate(data: ReportData, lang: str) -> bytes:
    return render_pdf(_cover_html(data, lang), _body_html(data, lang), _running_header(data, lang), _running_footer(lang))


_COVER_STYLE = """
@page{margin:0}
*{box-sizing:border-box}
html{-webkit-print-color-adjust:exact}
body{margin:0;font-family:'Geist',system-ui,sans-serif;color:#111}
[dir=rtl] body,[dir=rtl]{font-family:'Noto Naskh Arabic','Noto Sans Arabic',sans-serif}
.cover{height:296mm;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center;padding:0 20mm}
.cover-logo{width:100mm;height:100mm;object-fit:contain;margin-bottom:10mm}
.cover h1{font-size:15pt;font-weight:650;letter-spacing:-.01em;margin:0}
.cover-sub{color:#555;margin:2mm 0 10mm;font-size:12pt}
.cover-meta{display:grid;grid-template-columns:auto auto;gap:2.5mm 8mm;justify-content:center;border-top:2px solid #000;border-bottom:2px solid #000;padding:5mm 0;text-align:start}
.cover-meta dt{color:#555;font-size:9.5pt;text-transform:uppercase;letter-spacing:.08em}
.cover-meta dd{margin:0;font-weight:600;font-size:10.5pt}
.ltr{unicode-bidi:isolate;direction:ltr}
"""

_STYLE = """
:root{--void:#000;--ink:#111;--soft:#555;--line:#d9d9d9;--raised:#f4f4f4;--sans:'Geist',system-ui,sans-serif;--mono:'Geist Mono',ui-monospace,monospace;--ar:'Noto Naskh Arabic','Noto Sans Arabic',sans-serif}
*{box-sizing:border-box}
html{-webkit-print-color-adjust:exact}
body{font-family:var(--sans);color:var(--ink);margin:0;font-size:11pt;line-height:1.55}
[dir=rtl] body,html[dir=rtl]{font-family:var(--ar)}
h1,h2,h3,h4{font-weight:650;letter-spacing:-.01em;line-height:1.2}
section{padding:0 2mm;margin:0 0 9mm}
section+section{border-top:1px solid var(--line);padding-top:7mm}
h2{font-size:17pt;margin:0 0 4mm;padding-bottom:2mm;border-bottom:2px solid var(--void)}
h3{font-size:12.5pt;margin:5mm 0 2mm}
h4{font-size:10.5pt;margin:4mm 0 1.5mm;color:var(--soft);text-transform:uppercase;letter-spacing:.05em}
p{margin:0 0 2.5mm}
.lede p{font-size:12pt;line-height:1.7}
.muted{color:var(--soft);font-style:italic}
a{color:var(--void);text-decoration:underline}
code{font-family:var(--mono);font-size:.9em;background:var(--raised);padding:.3mm 1mm;border-radius:2px;unicode-bidi:isolate;direction:ltr}
.ltr{unicode-bidi:isolate;direction:ltr}
pre.ltr-block{direction:ltr;text-align:left;unicode-bidi:isolate;background:var(--raised);border:1px solid var(--line);border-radius:4px;padding:3mm;white-space:pre-wrap;word-break:break-word;font-family:var(--mono);font-size:8.5pt;line-height:1.4;margin:0 0 2mm;break-inside:auto}
pre.ltr-block.poc{background:#0b0b0b;border-color:#0b0b0b;color:#eaeaea}
.plabel{font-family:var(--mono);font-size:8pt;color:var(--soft);margin:2mm 0 1mm;unicode-bidi:isolate;direction:ltr;text-align:start}
.toc ol{font-size:12pt;line-height:2.1;list-style:decimal;padding-inline-start:7mm}
table.meta{border-collapse:collapse;width:100%;max-width:120mm;font-size:10.5pt;margin:0 0 4mm}
table.meta th{text-align:start;color:var(--soft);font-weight:500;padding:1.5mm 6mm 1.5mm 0;white-space:nowrap;vertical-align:top;width:40mm}
table.meta td{padding:1.5mm 0;font-weight:600}
table.grid{border-collapse:collapse;width:100%;font-size:10pt;margin:2mm 0 3mm}
table.grid th,table.grid td{border:1px solid var(--line);padding:1.8mm 3mm;text-align:start}
table.grid thead th{background:var(--raised);font-size:8.5pt;text-transform:uppercase;letter-spacing:.05em;color:var(--soft)}
table.grid td.num,table.grid th.num{text-align:end;font-variant-numeric:tabular-nums}
table.grid .trow td{font-weight:700;border-top:2px solid var(--void)}
table.grid.summary a{text-decoration:none}
thead{display:table-header-group}
tr{break-inside:avoid}
ul.plain{list-style:none;padding:0;margin:2mm 0}
ul.plain li{margin:0 0 1.5mm;display:flex;align-items:baseline;gap:2mm;flex-wrap:wrap}
ul.refs{padding-inline-start:6mm;margin:1mm 0}
ul.refs li{font-family:var(--mono);font-size:8.5pt;margin:0 0 1mm}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:3mm;margin:3mm 0}
.tile{border:1px solid var(--line);border-radius:5px;padding:4mm 3mm;text-align:center;background:var(--raised)}
.tile .num{font-size:22pt;font-weight:700;line-height:1}
.tile .lbl{color:var(--soft);font-size:9pt;margin-top:2mm;text-transform:uppercase;letter-spacing:.06em}
.tile.total{background:var(--void);color:#fff}
.tile.total .lbl{color:#bbb}
.tile.sev-critical{border-color:var(--void);border-width:2px}
.chips{display:flex;flex-wrap:wrap;gap:2mm;margin:1mm 0 2mm}
.chip{border:1px solid var(--void);border-radius:999px;padding:1mm 3mm;font-size:9pt;font-family:var(--mono);unicode-bidi:isolate;direction:ltr}
.chains{padding-inline-start:6mm;line-height:1.7}
.finding{border:0;border-top:2px solid var(--void);padding:3mm 0 2mm;margin:0 0 6mm;break-inside:auto}
.finding-top{break-inside:avoid}
.finding-head{display:flex;align-items:baseline;justify-content:space-between;gap:3mm}
.finding-head h3{margin:0}
.sevtag{font-family:var(--mono);font-size:8.5pt;border:1px solid var(--void);border-radius:3px;padding:.5mm 2mm;white-space:nowrap}
.sevtag.sev-critical,.sevtag.sev-high{background:var(--void);color:#fff}
.fmeta{font-family:var(--mono);font-size:8.5pt;color:var(--soft);margin-top:1mm;unicode-bidi:isolate;direction:ltr;text-align:start}
.evidence-h{margin-top:5mm}
.prose{line-height:1.6}
.shots{display:flex;flex-direction:column;gap:4mm;margin-top:2mm}
figure{margin:0;break-inside:avoid}
figure img{display:block;max-width:100%;width:auto;max-height:120mm;object-fit:contain;margin:0 auto;border:1px solid var(--line);border-radius:4px}
figcaption{color:var(--soft);font-size:9pt;margin-top:1.5mm;text-align:start}
figcaption .fpath{display:block;font-family:var(--mono);font-size:8pt;color:var(--soft);margin-top:.5mm;unicode-bidi:isolate;direction:ltr}
section{break-inside:auto}
h2,h3,h4{break-after:avoid}
"""
