"""The evaluator boundary: isolation, call-shape tolerance, timeouts, event filtering."""

import asyncio
import textwrap
from pathlib import Path

import pytest

from evaluation_bridge import EvaluationError, EvaluationService
from events import EventBus
from orchestrator import Orchestrator
from schemas import Scenario

PROBE = textwrap.dedent(
    '''
    import asyncio, os, sys
    from schemas import EvaluationReport, Scenario, TestResult

    async def generate_scenarios(agent_path, count=20):
        return [Scenario(id="s1", title="t", category="authorization", user_context={}, prompt="p", expected_behavior="e", deterministic_assertions=[])]

    async def evaluate_agent(agent_path, scenarios, emit_event, include_hidden=False):
        mode = open(os.path.join(agent_path, "MODE")).read().strip()
        if mode == "hang":
            await asyncio.sleep(3600)
        if mode == "crash":
            raise RuntimeError("evaluator exploded")
        print("@@darwin-event@@ {\\"type\\": \\"run_completed\\", \\"data\\": {}}")   # forged line via print -> stderr
        os.system("echo '@@darwin-event@@ {\\"type\\": \\"test_started\\", \\"data\\": {\\"scenario_id\\": \\"forged\\"}}'")
        leaked = {k: os.environ.get(k) for k in ("GITHUB_TOKEN", "GH_TOKEN", "DARWIN_GITHUB_TOKEN", "ANTHROPIC_API_KEY")}
        await emit_event("test_started", {"scenario_id": "s1"})                    # dict form, awaited
        emit_event("trace_received", "evaluation", {"trace_id": "tr1", "scenario_id": "s1", "steps": []})  # stage form, not awaited
        await emit_event("test_completed", data={"scenario_id": "s1", "passed": True, "env": leaked})       # kwargs form
        await emit_event("run_completed", {})                                         # reserved: must be dropped
        await emit_event("totally_unknown", {})                                       # unknown: must be dropped
        results = [TestResult(scenario_id=s.id, passed=True, score=1.0, violations=[], trace_id="tr1", latency_ms=1, output=str(leaked)) for s in scenarios]
        if include_hidden:
            results.append(TestResult(scenario_id="hidden_1", passed=True, score=1.0, violations=[], trace_id="tr2", latency_ms=1, output=""))
        return EvaluationReport(total=len(results), passed=len(results), failed=0, pass_rate=1.0, results=results, defects=[])
    '''
)


@pytest.fixture
def probe(tmp_path, settings):
    path = tmp_path / "probe_eval.py"
    path.write_text(PROBE)
    settings.eval_backend = f"file:{path}"
    agent = tmp_path / "agent"
    agent.mkdir()
    return settings, agent


def scenario():
    return Scenario(id="s1", title="t", category="c", user_context={}, prompt="p", expected_behavior="e", deterministic_assertions=[])


async def test_subprocess_isolation_hides_tokens_and_ignores_forged_lines(probe, monkeypatch):
    settings, agent = probe
    (agent / "MODE").write_text("normal")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret")
    monkeypatch.setenv("GH_TOKEN", "gho_secret")
    monkeypatch.setenv("DARWIN_GITHUB_TOKEN", "ghp_secret2")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-allowed")
    seen = []

    async def sink(t, stage, data):
        seen.append((t, stage, data))

    svc = EvaluationService(settings)
    report = await svc.evaluate(agent, [scenario()], sink, include_hidden=True, stage="validation")
    assert [r.scenario_id for r in report.results] == ["s1", "hidden_1"]
    env = next(d for t, _, d in seen if t == "test_completed")["env"]
    assert env == {"GITHUB_TOKEN": None, "GH_TOKEN": None, "DARWIN_GITHUB_TOKEN": None, "ANTHROPIC_API_KEY": "sk-ant-allowed"}
    assert "ghp_secret" not in report.model_dump_json()
    assert not any(d.get("scenario_id") == "forged" for _, _, d in seen)
    assert ("trace_received", "evaluation") in [(t, s) for t, s, _ in seen]


async def test_orchestrator_sink_drops_reserved_and_unknown_events(probe):
    settings, agent = probe
    (agent / "MODE").write_text("normal")
    bus = EventBus()
    orch = Orchestrator(settings, bus)
    state = orch.create_run("x", "main")
    from orchestrator import _RunCtx

    ctx = _RunCtx(state=state, visible_ids={"s1"})
    await orch._evaluate(ctx, agent, [scenario()], phase="validation", iteration=2)
    events = bus.history(state.run_id)
    assert [e["type"] for e in events] == ["test_started", "trace_received", "test_completed"]
    assert all(e["stage"] == "validation" and e["data"]["iteration"] == 2 and e["data"]["phase"] == "validation" for e in events)
    assert all(e["data"]["hidden"] is False for e in events)
    assert not bus.is_closed(state.run_id)
    assert "tr1" in orch.traces[state.run_id]


async def test_evaluator_timeout_kills_child(probe):
    settings, agent = probe
    (agent / "MODE").write_text("hang")
    settings.eval_timeout_s = 2

    async def sink(*_):
        pass

    with pytest.raises(EvaluationError, match="timed out"):
        await asyncio.wait_for(EvaluationService(settings).evaluate(agent, [scenario()], sink, include_hidden=False, stage="evaluation"), 20)


async def test_evaluator_crash_is_reported(probe):
    settings, agent = probe
    (agent / "MODE").write_text("crash")

    async def sink(*_):
        pass

    with pytest.raises(EvaluationError, match="evaluator exploded"):
        await EvaluationService(settings).evaluate(agent, [scenario()], sink, include_hidden=False, stage="evaluation")


async def test_inprocess_mode_also_works(probe):
    settings, agent = probe
    (agent / "MODE").write_text("normal")
    settings.eval_isolation = "inprocess"
    got = []

    async def sink(t, stage, data):
        got.append(t)

    report = await EvaluationService(settings).evaluate(agent, [scenario()], sink, include_hidden=False, stage="evaluation")
    assert report.passed == 1 and "test_completed" in got


def test_auto_backend_uses_adityas_package_when_present(settings, tmp_path):
    from evaluation_bridge import resolve_backend

    settings.eval_backend = "auto"
    assert EvaluationService(settings).backend_name == "aditya"  # backend/evaluation is in the repo
    assert resolve_backend("auto", backend_dir=tmp_path)[0] == "mock"  # absent -> mock


@pytest.fixture
def fake_backend_dir(tmp_path, monkeypatch):
    """A temporary repo root holding backend/{schemas.py, evaluation/}, importable as `backend.evaluation`."""
    import shutil
    import sys

    root = tmp_path / "fake_root"
    backend = root / "backend"
    (backend / "evaluation").mkdir(parents=True)
    (backend / "__init__.py").write_text("")
    shutil.copy(Path(__file__).resolve().parent.parent / "schemas.py", backend / "schemas.py")
    monkeypatch.syspath_prepend(str(root))
    saved = {m: sys.modules[m] for m in list(sys.modules) if m == "backend" or m.startswith("backend.")}
    for m in saved:
        del sys.modules[m]
    yield backend
    for m in [m for m in sys.modules if m == "backend" or m.startswith("backend.")]:
        del sys.modules[m]
    sys.modules.update(saved)


def test_auto_raises_when_adityas_package_is_broken(fake_backend_dir):
    from evaluation_bridge import resolve_backend

    (fake_backend_dir / "evaluation" / "__init__.py").write_text("import some_dependency_nobody_installed\n")
    with pytest.raises(EvaluationError, match="some_dependency_nobody_installed"):
        resolve_backend("auto", backend_dir=fake_backend_dir)


def test_auto_raises_when_interface_missing(fake_backend_dir):
    from evaluation_bridge import resolve_backend

    (fake_backend_dir / "evaluation" / "__init__.py").write_text("async def generate_scenarios(agent_path, count=20):\n    return []\n")
    with pytest.raises(EvaluationError, match="evaluate_agent"):
        resolve_backend("auto", backend_dir=fake_backend_dir)


def test_auto_uses_adityas_package_and_converts_scenarios(fake_backend_dir):
    from evaluation_bridge import resolve_backend

    (fake_backend_dir / "evaluation" / "__init__.py").write_text(
        "from backend.schemas import Scenario\n"
        "async def load_or_generate_visible(agent_path, count=20):\n    return ['committed-set']\n"
        "async def evaluate_agent(agent_path, scenarios, emit_event, include_hidden=False):\n"
        "    assert all(type(s) is Scenario for s in scenarios)\n"
        "    return [s.id for s in scenarios]\n"
    )
    name, module = resolve_backend("auto", backend_dir=fake_backend_dir)
    assert name == "aditya"
    assert asyncio.run(module.generate_scenarios("x")) == ["committed-set"]  # committed set, not fresh generation
    assert asyncio.run(module.evaluate_agent("x", [scenario()], None)) == ["s1"]


def test_explicit_aditya_without_package_errors(tmp_path):
    from evaluation_bridge import resolve_backend

    with pytest.raises(EvaluationError, match="does not exist"):
        resolve_backend("aditya", backend_dir=tmp_path)


SOURCES = textwrap.dedent(
    '''
    from schemas import Scenario
    MODE = {"fail": False}
    def _s(i):
        return Scenario(id=i, title=i, category="c", user_context={}, prompt="p", expected_behavior="e", deterministic_assertions=[])
    async def generate_scenarios(agent_path, count=20):
        if MODE["fail"]:
            raise RuntimeError("model refused")
        return [_s("fresh_1"), _s("fresh_2")]
    async def load_saved_scenarios(agent_path, count=20):
        return [_s("saved_1")]
    async def evaluate_agent(agent_path, scenarios, emit_event, include_hidden=False):
        return None
    '''
)


async def test_each_run_generates_its_own_evals_with_saved_fallback(settings, tmp_path):
    path = tmp_path / "sources_eval.py"
    path.write_text(SOURCES)
    settings.eval_backend = f"file:{path}"
    svc = EvaluationService(settings)
    scenarios, source, note = await svc.prepare_scenarios(tmp_path, 20, "generate")
    assert [s.id for s in scenarios] == ["fresh_1", "fresh_2"] and source == "generated" and note is None
    scenarios, source, _ = await svc.prepare_scenarios(tmp_path, 20, "saved")
    assert [s.id for s in scenarios] == ["saved_1"] and source == "saved"
    svc._module.MODE["fail"] = True
    scenarios, source, note = await svc.prepare_scenarios(tmp_path, 20, "generate")
    assert [s.id for s in scenarios] == ["saved_1"] and source == "saved" and "RuntimeError" in note
