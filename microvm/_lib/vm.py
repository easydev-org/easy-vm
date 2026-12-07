"""VM client compat layer: the builders used `easyvm.asyncvm.AsyncEasyVM` (the deprecated easyvm daemon
client). The daemon is gone; easy-hypervisor is the VMM. `AsyncEasyVM` here IS the easy-hypervisor client
(`Hypervisor`), with the same AsyncEasyVM-shaped calls the builders already make (launch/agent/stop/state/
screenshot/exec_agent/wait_for). `budget` and friends stay the easyvm-client helpers (pip) - pure logic.

So a builder only changes its import: `from vm import AsyncEasyVM, budget` instead of
`from vm import AsyncEasyVM, budget`. Nothing else in the builder changes.
"""
from __future__ import annotations

import os

from hypervisor import Hypervisor

try:  # the easyvm-client pure helpers (budget/progress); not the daemon
    from easyvm.asyncvm import budget  # noqa: F401
except Exception:  # pragma: no cover - only if easyvm-client is absent at import time
    import contextlib

    @contextlib.asynccontextmanager
    async def budget(seconds, label="", **_):  # type: ignore
        class _Step:
            def note(self, *_): pass
            async def sleep(self, s): import asyncio; await asyncio.sleep(s)
        yield _Step()


class AsyncEasyVM(Hypervisor):
    """Hypervisor with the AsyncEasyVM constructor signature the builders use:
    `AsyncEasyVM(url, work=..., daemon_work=...)`. `binary` comes from EASY_HYPERVISOR."""
    def __init__(self, daemon_url: str, *, work: str = "/tmp/easyhv", daemon_work: str | None = None,
                 binary: str | None = None, **kw):
        b = binary or os.environ.get("EASY_HYPERVISOR") or "/usr/local/bin/easy-hypervisor"
        # the daemon is gone: IGNORE the builder's daemon_url (it is the old "http://daemon:8080",
        # which is unresolvable here and made easy-hypervisor's serve try to bind "daemon:8080").
        # easy-hypervisor serve listens on a LOCAL address we own.
        local = os.environ.get("EASYHV_LISTEN") or "127.0.0.1:18080"
        super().__init__("http://" + local, binary=b, work=work, **kw)
        self.daemon_work = daemon_work


async def run_builder(builder, work, param=None, value=None):
    """Invoke a builder module's entry with one consistent contract, whatever it is named:
      build(work[, value]) | build_rootfs(work)+boot_and_configure(...) | main().
    The entry is CALLED in a thread (a sync `main()` may itself run asyncio.run); if it returns a
    coroutine (async `build`), that coroutine is awaited on our loop."""
    import asyncio, pathlib, os, sys
    work = pathlib.Path(work)

    def _pick_and_call():
        if hasattr(builder, "build"):
            return builder.build(work, value) if param in ("distro", "desktop") else builder.build(work)
        if hasattr(builder, "build_rootfs"):
            tree = builder.build_rootfs(work)
            return builder.boot_and_configure(work, tree, work / "nixos.raw")
        os.environ["EASYVM_WORK"] = str(work)
        old = sys.argv
        sys.argv = [getattr(builder, "__name__", "builder"), str(work)]
        try:
            return builder.main()
        finally:
            sys.argv = old

    r = await asyncio.to_thread(_pick_and_call)
    if asyncio.iscoroutine(r):
        r = await r
    return r
