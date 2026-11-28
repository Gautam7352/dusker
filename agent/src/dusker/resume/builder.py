"""Tailored ATS-friendly Resume Builder & Multi-Format Exporter (PDF, DOCX, MD, HTML)."""

from __future__ import annotations

import html
import io
import json
import re
import zipfile
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from dusker.config import DuskerConfig
from dusker.llm.client import LLMModelError, LLMOfflineError, LocalLLMClient
from dusker.vault.db import VaultDB


STOPWORDS = {
    "about", "above", "across", "after", "against", "along", "already", "also", "always",
    "among", "another", "apply", "applying", "around", "because", "before", "being", "below",
    "between", "both", "build", "building", "candidate", "company", "could", "create",
    "description", "design", "develop", "developing", "experience", "from", "good", "great",
    "have", "having", "help", "ideal", "including", "into", "join", "knowledge", "looking",
    "make", "more", "most", "must", "need", "other", "our", "over", "position", "preferred",
    "required", "requirements", "responsibilities", "role", "should", "skills", "some",
    "strong", "such", "team", "that", "their", "them", "then", "there", "these", "they",
    "this", "those", "through", "under", "understanding", "using", "very", "want", "well",
    "were", "what", "when", "where", "which", "while", "will", "with", "within", "work",
    "working", "would", "years", "your",
}


class CandidateProfile(BaseModel):
    full_name: str = "Your Name"
    headline: str = "Software & AI Systems Engineer"
    email: str = ""
    phone: str = ""
    location: str = ""
    links: str = ""
    education: str = ""
    extra_skills: str = ""


def load_resume_profile(db: VaultDB) -> CandidateProfile:
    raw = db.get_state("resume_profile")
    if not raw:
        return CandidateProfile()
    try:
        return CandidateProfile.model_validate_json(raw)
    except Exception:
        return CandidateProfile()


def save_resume_profile(db: VaultDB, profile: CandidateProfile) -> CandidateProfile:
    db.set_state("resume_profile", profile.model_dump_json())
    return profile


def extract_jd_keywords(jd_text: str, limit: int = 24) -> list[str]:
    """Extract distinctive technical & domain keywords from a job description."""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9_+.#/-]{1,28}", jd_text)
    freq: dict[str, int] = defaultdict(int)
    canonical: dict[str, str] = {}
    for tok in tokens:
        cleaned = tok.strip(".,;:()[]{}")
        low = cleaned.lower()
        if len(low) < 3 or low in STOPWORDS:
            continue
        freq[low] += 1
        canonical.setdefault(low, cleaned)
    ordered = sorted(freq.items(), key=lambda item: (-item[1], -len(item[0])))
    return [canonical[low] for low, _ in ordered[:limit]]


def gather_resume_evidence(
    cfg: DuskerConfig,
    db: VaultDB,
    jd_text: str,
    persona: str,
) -> dict[str, Any]:
    """Collect matching vault files, facts, daily Done items, and Git/AW work sessions."""
    keywords = extract_jd_keywords(jd_text)
    search_query = " ".join(keywords[:10])

    matched_files = db.search_files(query=search_query, persona=persona, limit=12)
    if len(matched_files) < 5:
        recent_files = db.search_files(query="", persona=persona, limit=12)
        seen_paths = {f["path"] for f in matched_files}
        for rf in recent_files:
            if rf["path"] not in seen_paths:
                matched_files.append(rf)
                seen_paths.add(rf["path"])

    facts = db.search_facts(query="", persona=persona, active_only=True, limit=25)
    sessions = db.get_recent_work_sessions(persona=persona, limit=120)

    # Parse Done items from recent daily logs
    done_items: list[str] = []
    if cfg.vault.daily_logs_dir.is_dir():
        from dusker.vault.markdown import parse_daily_log

        for md_file in sorted(cfg.vault.daily_logs_dir.glob("*.md"), reverse=True)[:14]:
            parsed = parse_daily_log(md_file.read_text(encoding="utf-8", errors="replace"))
            for ln in parsed.get("Done", []):
                clean = ln.lstrip("-* ").strip()
                if clean and clean != "(none yet)":
                    done_items.append(f"[{md_file.stem}] {clean}")

    # Group Git & ActivityWatch sessions by repo/app
    repo_commits: dict[str, list[str]] = defaultdict(list)
    app_minutes: dict[str, float] = defaultdict(float)
    for s in sessions:
        if s["source"] == "git":
            summary = s["window_or_commit_summary"]
            if summary not in repo_commits[s["app_or_repo"]]:
                repo_commits[s["app_or_repo"]].append(summary)
        elif s["source"] == "activitywatch":
            app_minutes[s["app_or_repo"]] += float(s.get("duration_mins", 0.0))

    corpus_parts = [
        " ".join(f["summary"] for f in matched_files),
        " ".join(fa["fact_text"] for fa in facts),
        " ".join(done_items),
        " ".join(" ".join(v) for v in repo_commits.values()),
    ]
    corpus_lower = " ".join(corpus_parts).lower()

    matched_kw = [kw for kw in keywords if kw.lower() in corpus_lower]
    missing_kw = [kw for kw in keywords if kw.lower() not in corpus_lower]
    match_pct = int(round((len(matched_kw) / len(keywords)) * 100)) if keywords else 0

    return {
        "keywords": keywords,
        "matched_keywords": matched_kw,
        "missing_keywords": missing_kw,
        "match_percent": match_pct,
        "files": matched_files,
        "facts": facts,
        "done_items": done_items[:25],
        "repo_commits": dict(repo_commits),
        "app_minutes": dict(app_minutes),
    }


def _fallback_structured_resume(
    profile: CandidateProfile,
    target_role: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    skills = list(
        dict.fromkeys(
            [s.strip() for s in profile.extra_skills.split(",") if s.strip()]
            + evidence.get("matched_keywords", [])[:14]
        )
    )
    experience_items: list[dict[str, Any]] = []

    for repo, commits in evidence.get("repo_commits", {}).items():
        experience_items.append(
            {
                "title": f"Project / Repository: {repo}",
                "context": "Verified local Git activity",
                "bullets": [c for c in commits[:6]],
            }
        )

    if evidence.get("done_items"):
        experience_items.append(
            {
                "title": "Completed Worklog Deliverables",
                "context": "Confirmed daily standup logs",
                "bullets": evidence["done_items"][:8],
            }
        )

    inbox_highlights = [
        f"{Path(f['path']).name} ({f.get('doc_date') or 'undated'}): {f['summary']}"
        for f in evidence.get("files", [])
        if "inbox" in str(f.get("tags", "")) or f.get("file_type") in ("pdf", "doc", "image")
    ]
    fact_highlights = [fa["fact_text"] for fa in evidence.get("facts", [])[:6]]

    matched_str = ", ".join(evidence.get("matched_keywords", [])[:6]) or "software systems engineering"
    role_label = target_role.strip() or profile.headline
    summary = (
        f"{role_label} with verified hands-on delivery across {matched_str}. "
        "Track record documented through production commits, daily engineering deliverables, "
        "and verified proof-of-work artifacts."
    )

    return {
        "summary": summary,
        "skills": skills,
        "experience_items": experience_items,
        "proof_highlights": (inbox_highlights + fact_highlights)[:8],
    }


def _extract_json_block(text: str) -> dict[str, Any] | None:
    cleaned = text.strip()
    m = re.search(r"\{[\s\S]*\}", cleaned)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _resolve_resume_model(cfg: DuskerConfig, llm: LocalLLMClient) -> str:
    """Use configured resume_model if available on the server, else fall back to llm.model."""
    desired = (cfg.llm.resume_model or "").strip()
    if desired and desired != cfg.llm.model:
        available = llm.list_models()
        if desired in available:
            return desired
    return cfg.llm.model


def _llm_tailor_resume(
    cfg: DuskerConfig,
    profile: CandidateProfile,
    target_role: str,
    jd_text: str,
    evidence: dict[str, Any],
    client: LocalLLMClient | None = None,
) -> tuple[dict[str, Any], bool, str, bool]:
    fallback = _fallback_structured_resume(profile, target_role, evidence)
    llm = client or LocalLLMClient(cfg.llm)
    chosen_model = _resolve_resume_model(cfg, llm)

    ev_lines: list[str] = []
    for repo, commits in evidence.get("repo_commits", {}).items():
        ev_lines.append(f"Repo {repo}: " + "; ".join(commits[:5]))
    for item in evidence.get("done_items", [])[:10]:
        ev_lines.append(f"Completed: {item}")
    for fa in evidence.get("facts", [])[:8]:
        ev_lines.append(f"Fact: {fa['fact_text']}")
    for f in evidence.get("files", [])[:6]:
        ev_lines.append(f"Proof File ({Path(f['path']).name}): {f['summary']}")

    if not ev_lines:
        return fallback, True, chosen_model, False

    prompt = (
        "You are an expert ATS Resume Writer. Using ONLY the verified evidence below (never invent companies, "
        "degrees, or metrics), tailor a concise resume JSON for the target role.\n\n"
        f"Target Role: {target_role or profile.headline}\n"
        f"Job Description:\n{jd_text[:2000]}\n\n"
        f"Candidate Extra Skills: {profile.extra_skills}\n"
        "Verified Work Evidence:\n" + "\n".join(ev_lines[:20]) + "\n\n"
        "Return STRICT JSON only with keys:\n"
        '{"summary": string, "skills": [string], '
        '"experience_items": [{"title": string, "context": string, "bullets": [string]}], '
        '"proof_highlights": [string]}'
    )

    try:
        try:
            resp = llm.chat(
                [{"role": "user", "content": prompt}],
                tools=None,
                model_override=chosen_model,
                response_format={"type": "json_object"},
            )
        except LLMModelError as err:
            if err.status_code == 400:
                resp = llm.chat([{"role": "user", "content": prompt}], tools=None, model_override=chosen_model)
            else:
                raise
        raw = resp["choices"][0]["message"].get("content", "")
        parsed = _extract_json_block(raw)
        if parsed and parsed.get("summary"):
            merged = {
                "summary": str(parsed.get("summary") or fallback["summary"]),
                "skills": list(parsed.get("skills") or fallback["skills"])[:18],
                "experience_items": parsed.get("experience_items") or fallback["experience_items"],
                "proof_highlights": parsed.get("proof_highlights") or fallback["proof_highlights"],
            }
            return merged, False, chosen_model, True
        return fallback, False, chosen_model, False
    except (LLMOfflineError, LLMModelError, KeyError, IndexError):
        return fallback, True, chosen_model, False


def render_resume_markdown(
    profile: CandidateProfile,
    target_role: str,
    structured: dict[str, Any],
) -> str:
    contact_bits = [b for b in (profile.email, profile.phone, profile.location, profile.links) if b.strip()]
    lines = [
        f"# {profile.full_name}",
        f"**{target_role or profile.headline}**",
        " | ".join(contact_bits) if contact_bits else "",
        "",
        "## Professional Summary",
        structured["summary"],
        "",
    ]
    if structured.get("skills"):
        lines.extend(["## Core Skills", ", ".join(str(s) for s in structured["skills"]), ""])

    if structured.get("experience_items"):
        lines.append("## Experience & Verified Projects")
        for item in structured["experience_items"]:
            title = item.get("title", "Project")
            ctx = item.get("context", "")
            lines.append(f"### {title}" + (f" — *{ctx}*" if ctx else ""))
            for b in item.get("bullets", []):
                lines.append(f"- {b}")
            lines.append("")

    if structured.get("proof_highlights"):
        lines.append("## Proof of Work & Key Facts")
        for h in structured["proof_highlights"]:
            lines.append(f"- {h}")
        lines.append("")

    if profile.education.strip():
        lines.extend(["## Education", profile.education.strip(), ""])

    return "\n".join(lines).strip() + "\n"


def render_resume_html(
    profile: CandidateProfile,
    target_role: str,
    structured: dict[str, Any],
) -> str:
    esc = html.escape
    contact_bits = [esc(b.strip()) for b in (profile.email, profile.phone, profile.location, profile.links) if b.strip()]
    skills_html = esc(", ".join(str(s) for s in structured.get("skills", [])))

    exp_blocks = []
    for item in structured.get("experience_items", []):
        bullets = "".join(f"<li>{esc(str(b))}</li>" for b in item.get("bullets", []))
        ctx = f"<span class='ctx'> &mdash; {esc(str(item.get('context')))}</span>" if item.get("context") else ""
        exp_blocks.append(
            f"<div class='exp'><h3>{esc(str(item.get('title', 'Project')))}{ctx}</h3><ul>{bullets}</ul></div>"
        )

    proof_items = "".join(f"<li>{esc(str(h))}</li>" for h in structured.get("proof_highlights", []))
    edu_block = (
        f"<section><h2>Education</h2><p>{esc(profile.education.strip())}</p></section>"
        if profile.education.strip()
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{esc(profile.full_name)} - Resume</title>
  <style>
    body {{ font-family: Helvetica, Arial, sans-serif; color: #111827; margin: 32px 38px; font-size: 10.5pt; line-height: 1.42; }}
    h1 {{ margin: 0 0 2px; font-size: 20pt; color: #0f172a; }}
    .role {{ font-size: 11.5pt; font-weight: bold; color: #0369a1; margin-bottom: 4px; }}
    .contact {{ font-size: 9.5pt; color: #475569; margin-bottom: 14px; border-bottom: 1.5px solid #cbd5e1; padding-bottom: 8px; }}
    h2 {{ font-size: 11.5pt; text-transform: uppercase; letter-spacing: 0.6px; color: #0f172a; border-bottom: 1px solid #e2e8f0; margin: 14px 0 6px; padding-bottom: 2px; }}
    h3 {{ font-size: 10.5pt; margin: 8px 0 3px; color: #1e293b; }}
    .ctx {{ font-weight: normal; color: #64748b; font-size: 9.5pt; }}
    ul {{ margin: 3px 0 6px; padding-left: 18px; }}
    li {{ margin-bottom: 3px; }}
    p {{ margin: 4px 0 8px; }}
  </style>
</head>
<body>
  <h1>{esc(profile.full_name)}</h1>
  <div class="role">{esc(target_role or profile.headline)}</div>
  <div class="contact">{" &bull; ".join(contact_bits)}</div>
  <section><h2>Professional Summary</h2><p>{esc(structured["summary"])}</p></section>
  {f'<section><h2>Core Skills</h2><p>{skills_html}</p></section>' if skills_html else ''}
  {f'<section><h2>Experience &amp; Verified Projects</h2>{"".join(exp_blocks)}</section>' if exp_blocks else ''}
  {f'<section><h2>Proof of Work &amp; Key Achievements</h2><ul>{proof_items}</ul></section>' if proof_items else ''}
  {edu_block}
</body>
</html>
"""


def render_resume_pdf_bytes(html_content: str) -> bytes:
    """Render clean ATS-parseable vector PDF from HTML using PyMuPDF Story."""
    import pymupdf

    story = pymupdf.Story(html=html_content)
    buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(buf)
    mediabox = pymupdf.paper_rect("letter")
    where = mediabox + (36, 36, -36, -36)
    more = True
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev, None)
        writer.end_page()
    writer.close()
    return buf.getvalue()


def render_resume_docx_bytes(
    profile: CandidateProfile,
    target_role: str,
    structured: dict[str, Any],
) -> bytes:
    """Generate a clean valid .docx file using pure-Python OOXML packaging."""
    esc = html.escape

    def para(text: str, bold: bool = False, size_half_pt: int = 21, bullet: bool = False) -> str:
        prefix = "• " if bullet else ""
        b_tag = "<w:b/>" if bold else ""
        return (
            "<w:p><w:r>"
            f"<w:rPr>{b_tag}<w:sz w:val=\"{size_half_pt}\"/></w:rPr>"
            f"<w:t xml:space=\"preserve\">{esc(prefix + text)}</w:t>"
            "</w:r></w:p>"
        )

    paragraphs = [
        para(profile.full_name, bold=True, size_half_pt=32),
        para(target_role or profile.headline, bold=True, size_half_pt=22),
    ]
    contact_bits = [b.strip() for b in (profile.email, profile.phone, profile.location, profile.links) if b.strip()]
    if contact_bits:
        paragraphs.append(para(" | ".join(contact_bits), size_half_pt=19))

    paragraphs.append(para("PROFESSIONAL SUMMARY", bold=True, size_half_pt=23))
    paragraphs.append(para(structured["summary"]))

    if structured.get("skills"):
        paragraphs.append(para("CORE SKILLS", bold=True, size_half_pt=23))
        paragraphs.append(para(", ".join(str(s) for s in structured["skills"])))

    if structured.get("experience_items"):
        paragraphs.append(para("EXPERIENCE & VERIFIED PROJECTS", bold=True, size_half_pt=23))
        for item in structured["experience_items"]:
            title = str(item.get("title", "Project"))
            ctx = f" — {item['context']}" if item.get("context") else ""
            paragraphs.append(para(title + ctx, bold=True, size_half_pt=21))
            for b in item.get("bullets", []):
                paragraphs.append(para(str(b), bullet=True))

    if structured.get("proof_highlights"):
        paragraphs.append(para("PROOF OF WORK & ACHIEVEMENTS", bold=True, size_half_pt=23))
        for h in structured["proof_highlights"]:
            paragraphs.append(para(str(h), bullet=True))

    if profile.education.strip():
        paragraphs.append(para("EDUCATION", bold=True, size_half_pt=23))
        paragraphs.append(para(profile.education.strip()))

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(paragraphs)}<w:sectPr/></w:body></w:document>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/>'
            "</Relationships>",
        )
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def build_resume(
    cfg: DuskerConfig,
    db: VaultDB,
    jd_text: str,
    target_role: str = "",
    profile: CandidateProfile | None = None,
    persona: str | None = None,
    client: LocalLLMClient | None = None,
) -> dict[str, Any]:
    """Generate tailored resume files (PDF, DOCX, MD, HTML) in ~/Worklog_Vault/resumes/."""
    active_persona = persona or cfg.vault.default_persona
    active_profile = profile or load_resume_profile(db)
    if profile is not None:
        save_resume_profile(db, profile)

    evidence = gather_resume_evidence(cfg, db, jd_text, active_persona)
    structured, offline, model_used, llm_tailored = _llm_tailor_resume(
        cfg, active_profile, target_role, jd_text, evidence, client=client
    )

    md_text = render_resume_markdown(active_profile, target_role, structured)
    html_text = render_resume_html(active_profile, target_role, structured)
    pdf_bytes = render_resume_pdf_bytes(html_text)
    docx_bytes = render_resume_docx_bytes(active_profile, target_role, structured)

    resumes_dir = cfg.vault.resolved_path / "resumes"
    resumes_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", (target_role or active_profile.headline).lower()).strip("-")[:32] or "resume"
    base_name = f"{slug}_{date.today().isoformat()}"

    (resumes_dir / f"{base_name}.md").write_text(md_text, encoding="utf-8")
    (resumes_dir / f"{base_name}.html").write_text(html_text, encoding="utf-8")
    (resumes_dir / f"{base_name}.pdf").write_bytes(pdf_bytes)
    (resumes_dir / f"{base_name}.docx").write_bytes(docx_bytes)

    return {
        "ok": True,
        "offline": offline,
        "model_used": model_used,
        "llm_tailored": llm_tailored,
        "base_name": base_name,
        "resumes_dir": str(resumes_dir),
        "files": {
            "pdf": f"{base_name}.pdf",
            "docx": f"{base_name}.docx",
            "md": f"{base_name}.md",
            "html": f"{base_name}.html",
        },
        "ats_match": {
            "match_percent": evidence["match_percent"],
            "matched_keywords": evidence["matched_keywords"],
            "missing_keywords": evidence["missing_keywords"][:10],
        },
        "markdown": md_text,
        "html": html_text,
    }
