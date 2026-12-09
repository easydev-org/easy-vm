"""Bridge entrypoint for the TypeScript orchestrator (easy-vm/ci.ts).

The PLAN (guests, dependencies, presets) lives in `ci.ts` (easy-action-engine). This file keeps the
Python PAYLOAD — the rootfs builders and the smoke boot — because they depend on the easy-vm toolchain
(easyvm-client / easyfsmod) and easy-hypervisor (another repo). `ci.ts` invokes these as python.script
steps. Nothing here knows about GitHub/relays: it builds or boots ONE guest.

Guest modules import `gharunner.plan` at top level (for their old Task factories), which is NOT installed
on a child runner. So we do NOT import the guest module — we read its constants (BUILD_SCRIPT /
BUILD_VALUE / SMOKE) with `ast`, then import only the builder module + the hypervisor, which are gharunner-free.

  python -m microvm._lib.eae_entry build  <distro> <workdir>
  python -m microvm._lib.eae_entry smoke  <distro> <workdir>
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import os
import pathlib
import subprocess
import sys

_HERE = pathlib.Path(__file__).resolve().parent          # microvm/_lib
_MICROVM = _HERE.parent                                   # microvm/


def _guest_file(distro: str) -> pathlib.Path:
    return _MICROVM / f"{distro.replace('-', '_')}.py"


def _constants(distro: str) -> dict:
    """Read DISTRO / BUILD_SCRIPT / BUILD_PARAM / BUILD_VALUE / SMOKE from the guest module WITHOUT
    importing it (so gharunner is never needed)."""
    tree = ast.parse(_guest_file(distro).read_text())
    out: dict = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = node.value
    consts: dict = {}
    for key in ("BUILD_SCRIPT", "BUILD_PARAM", "BUILD_VALUE"):
        if key in out:
            try:
                consts[key] = ast.literal_eval(out[key])
            except Exception:
                consts[key] = None
    # SMOKE is a dict(...) call; evaluate its literal kwargs/args when possible (all literals in practice).
    if "SMOKE" in out:
        try:
            consts["SMOKE"] = _eval(out["SMOKE"])
        except Exception:
            consts["SMOKE"] = None
    return consts


def _eval(node: ast.AST):
    """Evaluate a literal OR a `dict(key=val, ...)` call of literals."""
    if isinstance(node, ast.Call):
        fname = getattr(node.func, "id", getattr(node.func, "attr", None))
        if fname == "dict":
            d = {}
            for kw in node.keywords:
                if kw.arg is None:
                    d.update(ast.literal_eval(kw.value))
                else:
                    d[kw.arg] = ast.literal_eval(kw.value)
            for pos in node.args:
                # dict([(k,v),...]) or dict(base) is unusual here; only handle literal mapping/seq
                v = ast.literal_eval(pos)
                if isinstance(v, dict):
                    d.update(v)
                else:
                    d.update(dict(v))
            return d
        if fname == "list":
            return [ast.literal_eval(a) for a in node.args]
        if fname == "tuple":
            return tuple(ast.literal_eval(a) for a in node.args)
    return ast.literal_eval(node)


def _ensure_paths() -> None:
    sys.path.insert(0, os.getcwd())
    sys.path.insert(0, str(_HERE))


async def _build(distro: str, work: pathlib.Path) -> None:
    _ensure_paths()
    subprocess.run(["sudo", "-n", "chmod", "666", "/dev/kvm"], check=False)
    consts = _constants(distro)
    builder = importlib.import_module(consts.get("BUILD_SCRIPT") or "bootdistro")
    from vm import run_builder  # type: ignore

    await run_builder(builder, work, consts.get("BUILD_PARAM"), consts.get("BUILD_VALUE"))


def _provision_toolchain() -> None:
    """Install what the smoke boot needs on a bare runner — the SAME provisioning the old ci.py plan did
    in its toolchain/prepare jobs. easy-hypervisor (the VMM) is another repo's released artifact; we FETCH
    it, we do not reimplement it. Idempotent: skips if the binary is already present."""
    if os.path.exists("/usr/local/bin/easy-hypervisor"):
        return
    need = [c for c in ("zstd", "ip", "dnsmasq", "gh", "curl") if not _have(c)]
    if need:
        subprocess.run(["sudo", "-n", "apt-get", "-qq", "update"], check=False)
        subprocess.run(
            ["sudo", "-n", "apt-get", "-y", "-qq", "install", "--no-install-recommends", *need],
            check=False,
        )
    tok = os.environ.get("GITHUB_TOKEN", "")
    env = dict(os.environ, GH_TOKEN=tok)
    repo = os.environ.get("EASY_HYPERVISOR_REPO", "easydev-org/easy-hypervisor")
    # newest successful `build` run's artifact, downloaded with gh (follows blob redirects with auth)
    try:
        rid = subprocess.run(
            ["gh", "api", f"repos/{repo}/actions/runs?per_page=20",
             "--jq", '[.workflow_runs[]|select(.name=="build" and .conclusion=="success")][0].id'],
            capture_output=True, text=True, env=env, check=True,
        ).stdout.strip()
        os.makedirs("/tmp/eh", exist_ok=True)
        subprocess.run(["gh", "run", "download", rid, "-R", repo, "-D", "/tmp/eh"], check=True, env=env)
        found = next(pathlib.Path("/tmp/eh").rglob("easy-hypervisor"))
        subprocess.run(["sudo", "-n", "install", "-m755", str(found), "/usr/local/bin/easy-hypervisor"], check=True)
    except Exception as e:  # pragma: no cover
        print(f"WARN: could not provision easy-hypervisor: {e}", file=sys.stderr)


def _have(cmd: str) -> bool:
    from shutil import which

    return which(cmd) is not None


async def _smoke(distro: str, work: pathlib.Path) -> None:
    _ensure_paths()
    _provision_toolchain()
    from hypervisor import run_smoke  # type: ignore

    consts = _constants(distro)
    smoke = consts.get("SMOKE")
    if smoke is None:
        # Fallback: import the module (works only if gharunner IS importable, e.g. under orchestrate SDK).
        sys.path.insert(0, str(_MICROVM.parent))
        smoke = importlib.import_module(f"microvm.{distro.replace('-', '_')}").SMOKE
    work.mkdir(parents=True, exist_ok=True)
    for z in work.glob("*.zst"):
        subprocess.run(["zstd", "-d", "--sparse", "-f", str(z), "-o", str(z.with_suffix(""))], check=True)
    binary = os.environ.get("EASY_HYPERVISOR", "/usr/local/bin/easy-hypervisor")
    await run_smoke(work, smoke, binary=binary)


async def _hello(work: pathlib.Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    (work / "hello.txt").write_text("hello from easy-vm\nzero external dependencies\n")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: eae_entry <build|smoke|hello> [distro] <workdir>", file=sys.stderr)
        return 2
    action = argv[1]
    if action == "hello":
        asyncio.run(_hello(pathlib.Path(argv[2] if len(argv) > 2 else "evm")))
        return 0
    distro, work = argv[2], pathlib.Path(argv[3])
    if action == "build":
        asyncio.run(_build(distro, work))
    elif action == "smoke":
        asyncio.run(_smoke(distro, work))
    else:
        print(f"unknown action {action}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
