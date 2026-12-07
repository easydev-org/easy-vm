"""Shared Task factories for a microvm guest. A distro file only passes its metadata here.

prepare Task (one runner, ubuntu): build the rootfs with the repo's own builder, push tags to ghcr.
smoke Task (one runner, ubuntu + /dev/kvm): pull the tags, boot with easy-hypervisor, assert, stop.

Both are plain declarative Jobs; nothing about relays, tunnels or child dispatch appears here.
"""
from __future__ import annotations

from gharunner.plan import Task, Job

KERNEL_TAG = "microvm-bzImage"          # shared microvm kernel, built once by .github/kernel.py


def prepare_task(distro: str, build_script: str, build_env: dict, outputs: list[tuple[str, str]]) -> Task:
    """Build + publish the guest's files. `outputs` is [(tag, produced_file), ...]."""
    env_export = " ".join("%s=%s" % (k, v) for k, v in build_env.items())
    push_lines = "\n".join(
        "python3 -c \"import os; from easyvm.oci import Registry; "
        "Registry('ghcr.io', os.environ['GITHUB_REPOSITORY'], "
        "token=os.environ['GITHUB_TOKEN']).push('%s', '%s')\"" % (tag, f)
        for tag, f in outputs)
    script = (
        "set -euo pipefail\n"
        "python3 -m pip install --quiet \"git+https://github.com/easydev-org/easyvm-client.git@main\"\n"
        "export GITHUB_TOKEN=\"${{ github.token }}\"\n"
        "export EASYVM_PUBLISH_REPOSITORY=\"${{ github.repository }}\"\n"
        "cd \"$GITHUB_WORKSPACE\"\n"
        + (env_export + " " if env_export else "")
        + "PYTHONPATH=\"$GITHUB_WORKSPACE/.github:$GITHUB_WORKSPACE\" "
        "PYTHONUNBUFFERED=1 python3 " + build_script + " \"$GITHUB_WORKSPACE\"\n"
        + push_lines + "\n"
    )
    return Task("%s-prepare" % distro, os="ubuntu-latest", needs_caps=("python",),
                jobs=(Job("build", kind="shell", shell=script, timeout=3600),))


def smoke_task(distro: str, walkthrough: str, assets: list[str], needs: tuple[str, ...] = ()) -> Task:
    """Pull the published tags, boot with easy-hypervisor (VMM + serve in one binary), assert, stop."""
    tags = " ".join(assets)
    script = (
        "set -euo pipefail\n"
        "# toolchain: ip/zstd/dnsmasq for the tap + disks; /dev/kvm must exist (microvm).\n"
        "need=\"\"; for c in ip zstd dnsmasq; do command -v $c >/dev/null 2>&1 || need=\"$need $c\"; done\n"
        "[ -z \"$need\" ] || (apt-get update -qq && apt-get install -y -qq --no-install-recommends $need >/dev/null)\n"
        "python3 -c \"import os,fcntl; fd=os.open('/dev/kvm',os.O_RDWR); print('KVM api',fcntl.ioctl(fd,0xAE00,0)); os.close(fd)\"\n"
        "# newest easy-hypervisor build artifact -> /usr/local/bin/easy-hypervisor (ONE binary: VMM + serve).\n"
        "run=$(gh api \"repos/easydev-org/easy-hypervisor/actions/runs?per_page=20\" "
        "--jq '[.workflow_runs[]|select(.name==\"build\" and .conclusion==\"success\")][0].id')\n"
        "gh run download \"$run\" -R easydev-org/easy-hypervisor -D /tmp/eh\n"
        "install -m755 \"$(find /tmp/eh -type f -name easy-hypervisor | head -1)\" /usr/local/bin/easy-hypervisor\n"
        "easy-hypervisor --version\n"
        "# pull this leg's published files from ghcr\n"
        "python3 .github/easyemu_pull.py --work \"$RUNNER_TEMP/ee\" --tags " + tags + " --keep-zst\n"
        "# boot + assert via the unchanged walkthrough, driven by easy-hypervisor's serve control plane\n"
        "export EASYVM_WORK=\"$RUNNER_TEMP/ee\"; export EASYVM_DAEMON_WORK=\"$RUNNER_TEMP/ee\"\n"
        "export EASYVM_HTTP=http://127.0.0.1:18080\n"
        "export EASYEMU_BIN=/usr/local/bin/easy-hypervisor\n"
        "export EASY_HYPERVISOR_BIN=/usr/local/bin/easy-hypervisor\n"
        "python3 .github/easyemu_run.py \"" + walkthrough + "\" --work \"$RUNNER_TEMP/ee\" "
        "--daemon http://127.0.0.1:18080 --easyemu /usr/local/bin/easy-hypervisor "
        "2>&1 | tee \"$RUNNER_TEMP/ee/boot.log\"\n"
    )
    return Task("%s-smoke" % distro, os="ubuntu-latest", needs=needs,
                needs_caps=("kvm", "docker"),
                jobs=(Job("boot", kind="shell", shell=script, timeout=2700),))