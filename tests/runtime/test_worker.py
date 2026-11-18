"""The replay worker (phase-5.md §5b), in process: pause, step, resume, stop, pacing, relaunch.

The worker runs on a thread with the scripted FakeLLM; the test steers it through control.sqlite
like the API does. With the rule orchestrator, a paused, stepped and resumed run ends in the same
store as one that ran straight through. The real separate-process launch is tested in tests/api.
"""

from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "api"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from api_run import LOCAL, ROOT, SCENARIO, SCENARIO_ID, START, llm  # noqa: E402

from harness.core.scenario_config import (  # noqa: E402
    ScenarioConfig,
    load_scenario,
    overridden_hash,
    with_budget_overrides,
)
from harness.data.filestore import FileStoreAdapter  # noqa: E402
from harness.data.interfaces import DataSource  # noqa: E402
from harness.runtime.replay import ReplayInterrupted, ReplayRunner, ReplaySettings  # noqa: E402
from harness.runtime.worker import LaunchSpec, WorkerControl, run_worker  # noqa: E402
from harness.store import RunStore  # noqa: E402
from harness.store.control import ControlStore, Status  # noqa: E402
from harness.store.digest import store_digest  # noqa: E402

END = datetime(2026, 11, 3, 14, tzinfo=UTC)  # eight hourly steps


def spec(run_id: str = "w1", **kw: object) -> LaunchSpec:
    base: dict[str, object] = dict(
        run_id=run_id,
        scenario_path=str(SCENARIO),
        start=START,
        end=END,
        speed=0.0,
        max_llm_calls=100,
        max_tokens=500_000,
    )
    return LaunchSpec.model_validate(base | kw)


def data_for(cfg: ScenarioConfig) -> DataSource:
    return FileStoreAdapter(ROOT / cfg.dataset)


def prepare(root: Path, s: LaunchSpec) -> Path:
    run_dir = root / s.run_id
    run_dir.mkdir(parents=True)
    (run_dir / "launch.json").write_text(s.model_dump_json(), encoding="utf-8")
    return run_dir


def start(run_dir: Path) -> tuple[threading.Thread, list[str]]:
    out: list[str] = []
    t = threading.Thread(
        target=lambda: out.append(
            run_worker(run_dir, llm=llm(), data_for=data_for, poll=0.01, heartbeat=0.05)
        ),
        daemon=True,
    )
    t.start()
    return t, out


def wait_for(cond: Callable[[], bool], timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def status(c: ControlStore) -> Status:
    s = c.status()
    assert s is not None
    return s


def digest(run_dir: Path) -> str:
    with RunStore.open(run_dir / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        return store_digest(s)


@pytest.fixture(scope="module")
def straight(tmp_path_factory: pytest.TempPathFactory) -> Path:
    run_dir = prepare(tmp_path_factory.mktemp("straight"), spec("w1"))
    assert run_worker(run_dir, llm=llm(), data_for=data_for) == "finished"
    return run_dir


def test_a_run_goes_straight_through(straight: Path) -> None:
    c = ControlStore(straight / "control.sqlite")
    states = [s.state for s in c.statuses()]
    assert states[0] == "starting" and states[-1] == "finished"
    assert status(c).steps_done == 8 and status(c).clock == END
    assert json.loads((straight / "run_manifest.json").read_text())["finished"] is True


def test_pause_step_resume_gives_the_same_store(straight: Path, tmp_path: Path) -> None:
    run_dir = prepare(tmp_path, spec("w1", start_paused=True))
    t, out = start(run_dir)
    c = ControlStore(run_dir / "control.sqlite")
    wait_for(lambda: (s := c.status()) is not None and s.state == "paused")
    time.sleep(0.2)
    assert status(c).steps_done == 0  # paused before the first step
    for n in (1, 2):
        c.add_command("step")
        wait_for(lambda n=n: status(c).steps_done == n)  # type: ignore[misc]
        wait_for(lambda: status(c).state == "paused")
        time.sleep(0.1)
        assert status(c).steps_done == n  # exactly one step per "step"
    c.add_command("resume")
    t.join(120)
    assert out == ["finished"]
    assert digest(run_dir) == digest(straight)


def test_stop_is_final_and_leaves_a_readable_run(tmp_path: Path) -> None:
    run_dir = prepare(tmp_path, spec("w2", start_paused=True))
    t, out = start(run_dir)
    c = ControlStore(run_dir / "control.sqlite")
    wait_for(lambda: (s := c.status()) is not None and s.state == "paused")
    c.add_command("step")
    wait_for(lambda: status(c).steps_done == 1)
    c.add_command("stop")
    t.join(60)
    assert out == ["stopped"] and status(c).state == "stopped" and status(c).steps_done == 1
    assert json.loads((run_dir / "run_manifest.json").read_text())["finished"] is False
    with RunStore.open(run_dir / "store.sqlite", scenario_id=SCENARIO_ID) as s:
        assert s.logs.run("w2") is not None


def test_a_relaunched_worker_resumes_from_the_last_checkpoint(
    straight: Path, tmp_path: Path
) -> None:
    """A worker that died after the first midnight: the relaunch ends in the same store."""
    s = spec("w1", end=datetime(2026, 11, 4, 3, tzinfo=UTC))
    full = prepare(tmp_path / "full", s)
    assert run_worker(full, llm=llm(), data_for=data_for) == "finished"
    crashed = prepare(tmp_path / "crash", s)
    cfg, chash = s.config()
    runner = ReplayRunner(
        cfg,
        data=data_for(cfg),
        llm=llm(),
        run_dir=crashed,
        run_id=s.run_id,
        settings=ReplaySettings(start=s.start, end=s.end),
        config_hash=chash,
        stop_after=datetime(2026, 11, 4, 1, tzinfo=UTC),  # just after the first checkpoint
    )
    with pytest.raises(ReplayInterrupted):
        runner.run()
    assert run_worker(crashed, llm=llm(), data_for=data_for) == "finished"
    assert digest(crashed) == digest(full)


def test_a_failure_is_reported_in_the_status(tmp_path: Path) -> None:
    run_dir = prepare(tmp_path, spec("w3", scenario_path=str(tmp_path / "missing.yaml")))
    assert run_worker(run_dir, llm=llm(), data_for=data_for) == "failed"
    s = status(ControlStore(run_dir / "control.sqlite"))
    assert s.state == "failed" and s.error


# ------------------------------------------------------------------ pacing, with a fake clock


class FakeTime:
    def __init__(self) -> None:
        self.t = datetime(2026, 11, 18, 12, tzinfo=UTC)
        self.slept = 0.0

    def now(self) -> datetime:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.slept += seconds
        self.t += timedelta(seconds=seconds)


def test_pacing_waits_step_over_speed_between_steps(tmp_path: Path) -> None:
    ft = FakeTime()
    c = ControlStore(tmp_path / "control.sqlite")
    wc = WorkerControl(c, spec(speed=4.0), now=ft.now, sleep=ft.sleep, poll=0.1)

    async def two_steps() -> None:
        assert await wc.before_step(START, START + timedelta(hours=1))
        wc.after_step(START + timedelta(hours=1))
        assert await wc.before_step(START + timedelta(hours=1), START + timedelta(hours=2))

    asyncio.run(two_steps())
    assert ft.slept == pytest.approx(0.25)  # 1 simulated hour at 4 hours per second


def test_a_pause_during_pacing_holds_the_next_step(tmp_path: Path) -> None:
    ft = FakeTime()
    c = ControlStore(tmp_path / "control.sqlite")
    wc = WorkerControl(c, spec(speed=0.001), now=ft.now, sleep=ft.sleep, poll=0.5)
    wc.after_step(START)
    c.add_command("pause", now=ft.now)
    c.add_command("stop", now=ft.now)
    assert asyncio.run(wc.before_step(START, START + timedelta(hours=1))) is False
    assert ft.slept == 0.0  # stop is seen before any wait


# ------------------------------------------------------------------ caps and the config hash


def test_the_override_helpers_match_the_replay_script() -> None:
    from run_static import config_hash, with_overrides

    over = {"max_llm_calls_per_run": 7, "max_tokens_per_run": 900}
    cfg = load_scenario(SCENARIO, created_at=START)
    assert overridden_hash(SCENARIO.read_bytes(), over) == config_hash(SCENARIO, over)
    assert overridden_hash(SCENARIO.read_bytes(), {}) == config_hash(SCENARIO, {})
    assert with_budget_overrides(cfg, over).scenario == with_overrides(cfg, over).scenario


def test_the_api_serves_the_matrix_of_a_capped_run(straight: Path) -> None:
    """5a fix: a run with budget caps hashes the file plus the caps; the API still loads it."""
    from fastapi.testclient import TestClient

    from harness.api.app import create_app

    app = create_app(straight.parent, lambda p: FileStoreAdapter(ROOT / p))
    with TestClient(app, base_url=LOCAL) as client:
        r = client.get(f"/scenarios/{SCENARIO_ID}/matrix")
        assert r.status_code == 200, r.text
    app.state.registry.close()
