"""A test launcher: the replay worker in a real separate process (multiprocessing, spawn), with the
scripted FakeLLM instead of a real backend. Same contract as SubprocessLauncher."""

from __future__ import annotations

import multiprocessing
from multiprocessing.process import BaseProcess
from pathlib import Path

from harness.api.control import pid_alive


def worker_main(run_dir: str) -> None:
    from api_run import ROOT, llm

    from harness.data.filestore import FileStoreAdapter
    from harness.runtime.worker import run_worker

    run_worker(
        Path(run_dir),
        llm=llm(),
        data_for=lambda cfg: FileStoreAdapter(ROOT / cfg.dataset),
        poll=0.02,
        heartbeat=0.1,
    )


class SpawnLauncher:
    def __init__(self) -> None:
        self.ctx = multiprocessing.get_context("spawn")
        self.procs: dict[int, BaseProcess] = {}
        self.launched: list[Path] = []

    def launch(self, run_dir: Path) -> int:
        p = self.ctx.Process(target=worker_main, args=(str(run_dir),))
        p.start()
        assert p.pid is not None
        self.procs[p.pid] = p
        self.launched.append(run_dir)
        return p.pid

    def alive(self, pid: int) -> bool:
        p = self.procs.get(pid)
        return p.is_alive() if p is not None else pid_alive(pid)

    def join(self, timeout: float = 60) -> None:
        for p in self.procs.values():
            p.join(timeout)


class NoLauncher:
    """Records launches and starts nothing; ``pid`` is reported as given (dead by default)."""

    def __init__(self, pid: int = 2**22 + 12345, alive: bool = False) -> None:
        self.pid, self._alive = pid, alive
        self.launched: list[Path] = []

    def launch(self, run_dir: Path) -> int:
        self.launched.append(run_dir)
        return self.pid

    def alive(self, pid: int) -> bool:
        return self._alive
