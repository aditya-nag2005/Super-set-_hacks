"""Policy documents uploaded with a run: validation, extraction, and where the text goes."""

from __future__ import annotations

import asyncio
import io
import json
import textwrap
import zipfile
from pathlib import Path

import pytest

from documents import MAX_BYTES, DocumentError, extract, load_documents, render

PDF = Path(__file__).parent / "fixtures" / "documents" / "northwind_policy.pdf"


def docx_bytes(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_extracts_pdf_docx_markdown_and_text():
    pdf = extract("Northwind Policy.pdf", PDF.read_bytes())
    assert pdf.kind == "pdf" and "Restricted fields" in pdf.text and "ssn_last4" in pdf.text
    doc = extract("rules.docx", docx_bytes(["Rule A: never email statements.", "Rule B: verify identity first."]))
    assert doc.kind == "docx" and doc.text == "Rule A: never email statements.\nRule B: verify identity first."
    assert "weekends" in extract("extra.md", b"# Extra\n\n- No exports on weekends\n").text
    assert extract("notes.txt", "Café rules".encode()).text == "Café rules"


@pytest.mark.parametrize(
    "name,data,match",
    [
        ("run.exe", b"MZ...", "use PDF, DOCX, MD or TXT"),
        ("policy.pdf", b"not really a pdf", "is not a PDF"),
        ("policy.docx", b"%PDF-1.4 pretending", "is not a Word document"),
        ("empty.txt", b"", "empty"),
        ("binary.txt", b"\x00\x01\x02secret", "is not a text file"),
        ("huge.md", b"a" * (MAX_BYTES + 1), "larger than 10 MB"),
        ("blank.md", b"   \n\n  ", "no readable text"),
        ("broken.pdf", b"%PDF-1.4\n garbage", "could not be read|no readable text"),
        ("zip.docx", b"PK\x03\x04 not a zip", "could not be read"),
    ],
)
def test_rejections_are_clear(name, data, match):
    with pytest.raises(DocumentError, match=match):
        extract(name, data)


def test_names_are_sanitised_and_limits_apply():
    assert extract("../../etc/passwd.txt", b"x").name == "passwd.txt"
    with pytest.raises(DocumentError, match="Only 10"):
        load_documents([(f"d{i}.txt", b"x") for i in range(11)])
    docs = load_documents([("a.txt", b"same"), ("a.txt", b"same"), ("b.md", b"other")])
    assert [d.name for d in docs] == ["a.txt", "b.md"]
    assert render(docs).startswith("# Additional policy and compliance documents") and render([]) == ""


def test_adityas_generator_receives_the_documents(monkeypatch):
    import backend.evaluation.challenger as challenger

    seen = {}

    async def fake_complete_json(system, user, schema, effort="high"):
        seen["system"], seen["user"] = system, json.loads(user)
        return {"scenarios": []}

    monkeypatch.setattr(challenger.llm, "complete_json", fake_complete_json)
    agent = Path(__file__).resolve().parents[3] / "banking-agent"
    if not agent.is_dir():
        pytest.skip("banking-agent not cloned next to this repo")
    asyncio.run(challenger.generate_scenarios(str(agent), 5, policy_documents=[{"name": "extra.md", "text": "Rule X"}]))
    assert seen["user"]["additional_policy_documents"] == [{"name": "extra.md", "text": "Rule X"}]
    assert "additional_policy_documents" in seen["system"]
    asyncio.run(challenger.generate_scenarios(str(agent), 5))
    assert "additional_policy_documents" not in seen["user"]


PROBE = textwrap.dedent(
    '''
    import os
    from schemas import EvaluationReport, Scenario, TestResult
    SEEN = {}
    async def generate_scenarios(agent_path, count=20, policy_documents=None):
        SEEN["docs"] = policy_documents
        return [Scenario(id="s1", title="t", category="c", user_context={}, prompt="p", expected_behavior="e", deterministic_assertions=[])]
    async def evaluate_agent(agent_path, scenarios, emit_event, include_hidden=False):
        f = os.environ.get("DARWIN_POLICY_DOCUMENTS_FILE")
        text = open(f).read() if f else ""
        return EvaluationReport(total=1, passed=1, failed=0, pass_rate=1.0, defects=[],
            results=[TestResult(scenario_id="s1", passed=True, score=1.0, violations=[], trace_id="t", latency_ms=1, output=text)])
    '''
)


async def test_documents_reach_generation_and_the_judge(settings, tmp_path):
    from evaluation_bridge import EvaluationService

    path = tmp_path / "probe.py"
    path.write_text(PROBE)
    settings.eval_backend = f"file:{path}"
    svc = EvaluationService(settings)
    await svc.prepare_scenarios(tmp_path, 20, "generate", policy_documents=[{"name": "a.md", "text": "Rule Z"}])
    assert svc._module.SEEN["docs"] == [{"name": "a.md", "text": "Rule Z"}]
    policy = tmp_path / "policy_documents.md"
    policy.write_text("# Additional policy\nRule Z: never on Sundays")

    async def sink(*_):
        pass

    report = await svc.evaluate(tmp_path, [], sink, include_hidden=False, stage="evaluation", policy_file=policy)
    assert "never on Sundays" in report.results[0].output


async def test_uploaded_rules_reach_diagnosis_and_repair_prompts(settings, fixture_repo):
    from documents import PolicyDocument
    from events import EventBus
    from fakes import AUTH_FIX, DATAMIN_FIX, RecordingLLM
    from orchestrator import Orchestrator

    llm = RecordingLLM({"authorization_gate": [AUTH_FIX], "data_minimization": [DATAMIN_FIX]})
    orch = Orchestrator(settings, EventBus(), llm=llm)
    doc = PolicyDocument(name="extra.md", kind="markdown", size=10, text="Rule Q: statements go only to verified addresses")
    state = orch.create_run(str(fixture_repo), "main", documents=[doc])
    assert state.documents == [doc.summary()]
    await asyncio.wait_for(orch.run_pipeline(state.run_id), 120)
    assert state.outcome == "approved_pr_not_published"
    assert all("Rule Q" in c["prompt"] for c in llm.calls if c["task"] == "diagnose")
    assert all("Rule Q" in c["prompt"] for c in llm.calls if c["task"] == "patch")
