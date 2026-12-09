// easy-vm / microvm — the ORCHESTRATION, in TypeScript (easy-action-engine).
//
// This is the TS replacement for the old ci.py: it declares every guest and the presets, and leaves the
// actual rootfs BUILD and smoke BOOT to the Python payload (microvm/_lib/eae_entry.py), which uses the
// easy-vm toolchain + easy-hypervisor (another repo). This file therefore owns ONLY the plan — every
// guest, the prepare -> smoke dependency, and the presets — i.e. exactly the "编排层".
//
//   prepare  = python.script(eae_entry build <distro>)  then  oci.push each OUTPUT to its ghcr tag
//   smoke    = oci.pull those tags  then  python.script(eae_entry smoke <distro>) under KVM
//
// Dispatch a subset with `targets` (all | a preset | a task). Guests: <distro>-prepare / <distro>-smoke
// (plus hello-publish). A smoke-only preset selects only the -smoke guest; its prepare dependency is
// absent from the run, so the engine treats it as already satisfied (exactly ci.py's no_deps presets).
import { plan, python, oci, runIfOrchestrated } from "easy-action-engine";
import { GUESTS } from "./microvm/generated.ts";

const REPO = process.env.GITHUB_REPOSITORY || "easydev-org/easy-vm";
const KERNEL_REPO = "easydev-org/easyvm-microvm"; // shared kernel lives here until easy-vm publishes one
const OS = "ubuntu-26.04";

const p = plan("easy-vm");

// A tiny python driver (the payload stays Python; this just invokes it in the shipped worksource tree).
function entry(action: "build" | "smoke", distro: string): string {
  return [
    "import sys, subprocess",
    "subprocess.run(['sudo','-n','chmod','666','/dev/kvm'], check=False)",
    `subprocess.run([sys.executable,'-m','microvm._lib.eae_entry','${action}','${distro}','evm'], check=True)`,
  ].join("\n");
}

// ---- hello: a zero-dependency leg (no builder, no boot) — writes a file and round-trips it via OCI ----
p.guest("hello-publish", OS)
  .build()
    .step(python.script({ code: "from pathlib import Path\np=Path('evm');p.mkdir(parents=True,exist_ok=True)\n(p/'hello.txt').write_text('hello from easy-vm\\nzero external dependencies\\n')", cwd: "." } as never))
    .step(oci.push({ src: "evm/hello.txt", ref: `ghcr.io/${REPO}:rootfs-hello-artifact` }));

// ---- every other guest = two tasks: <distro>-prepare -> <distro>-smoke ----
for (const distro of Object.keys(GUESTS)) {
  const g = GUESTS[distro]!;
  if (g.outputs.length === 0) continue; // hello handled above
  const prepare = `${distro}-prepare`;
  const smoke = `${distro}-smoke`;

  // PREPARE: run the Python builder, then publish each produced file to its ghcr tag.
  const pb = p.guest(prepare, OS).build().step(python.script({ code: entry("build", distro), cwd: "." } as never));
  for (const [tag, file] of g.outputs) {
    pb.step(oci.push({ src: `evm/${file}`, ref: `ghcr.io/${REPO}:${tag}` }));
  }

  // SMOKE: pull the published tags (+ any external kernel), boot under KVM.
  const sb = p.guest(smoke, OS).after(prepare).build();
  for (const [tag] of g.outputs) {
    sb.step(oci.pull({ ref: `ghcr.io/${REPO}:${tag}`, dst: "evm" }));
  }
  if (g.kernel && !g.outputs.some(([, f]) => f === g.kernel)) {
    sb.step(oci.pull({ ref: `ghcr.io/${KERNEL_REPO}:${g.kernel}`, dst: "evm" }));
  }
  sb.step(python.script({ code: entry("smoke", distro), cwd: "." } as never));
}

// ---- presets: named groups, dispatched by name (parity with ci.py) ----
const PRESETS: Record<string, string[]> = {
  "hello": ["hello-publish"],
  "microvm.all": ["alpine-minimal-prepare", "alpine-minimal-smoke", "arch-budgie-prepare", "arch-budgie-smoke", "arch-cinnamon-prepare", "arch-cinnamon-smoke", "arch-cinnamon-wayland-prepare", "arch-cinnamon-wayland-smoke", "arch-deepin-prepare", "arch-deepin-smoke", "arch-enlightenment-prepare", "arch-enlightenment-smoke", "arch-flashback-prepare", "arch-flashback-smoke", "arch-gnome-prepare", "arch-gnome-smoke", "arch-hyprland-prepare", "arch-hyprland-smoke", "arch-i3-prepare", "arch-i3-smoke", "arch-labwc-prepare", "arch-labwc-smoke", "arch-lxqt-prepare", "arch-lxqt-smoke", "arch-lxqt-wayland-prepare", "arch-lxqt-wayland-smoke", "arch-mangowm-prepare", "arch-mangowm-smoke", "arch-mate-prepare", "arch-mate-smoke", "arch-minimal-prepare", "arch-minimal-smoke", "arch-phosh-prepare", "arch-phosh-smoke", "arch-plasma-prepare", "arch-plasma-smoke", "arch-plasma-bigscreen-prepare", "arch-plasma-bigscreen-smoke", "arch-plasma-mobile-prepare", "arch-plasma-mobile-smoke", "arch-qtile-prepare", "arch-qtile-smoke", "arch-qtile-wayland-prepare", "arch-qtile-wayland-smoke", "arch-sway-prepare", "arch-sway-smoke", "arch-wayfire-prepare", "arch-wayfire-smoke", "arch-xfce-prepare", "arch-xfce-smoke", "arch-xfce-wayland-prepare", "arch-xfce-wayland-smoke", "debian-minimal-prepare", "debian-minimal-smoke", "fedora-minimal-prepare", "fedora-minimal-smoke", "freebsd-minimal-prepare", "freebsd-minimal-smoke", "hello-publish", "netbsd-minimal-prepare", "netbsd-minimal-smoke", "nixos-minimal-prepare", "nixos-minimal-smoke", "opensuse-minimal-prepare", "opensuse-minimal-smoke", "ubuntu-minimal-prepare", "ubuntu-minimal-smoke", "unikraft-minimal-prepare", "unikraft-minimal-smoke", "void-minimal-prepare", "void-minimal-smoke", "void-musl-minimal-prepare", "void-musl-minimal-smoke", "wamr-minimal-prepare", "wamr-minimal-smoke", "wasm-minimal-prepare", "wasm-minimal-smoke"],
  "microvm.alpine-minimal": ["alpine-minimal-prepare", "alpine-minimal-smoke"],
  "microvm.arch": ["arch-budgie-prepare", "arch-budgie-smoke", "arch-cinnamon-prepare", "arch-cinnamon-smoke", "arch-cinnamon-wayland-prepare", "arch-cinnamon-wayland-smoke", "arch-deepin-prepare", "arch-deepin-smoke", "arch-enlightenment-prepare", "arch-enlightenment-smoke", "arch-flashback-prepare", "arch-flashback-smoke", "arch-gnome-prepare", "arch-gnome-smoke", "arch-hyprland-prepare", "arch-hyprland-smoke", "arch-i3-prepare", "arch-i3-smoke", "arch-labwc-prepare", "arch-labwc-smoke", "arch-lxqt-prepare", "arch-lxqt-smoke", "arch-lxqt-wayland-prepare", "arch-lxqt-wayland-smoke", "arch-mangowm-prepare", "arch-mangowm-smoke", "arch-mate-prepare", "arch-mate-smoke", "arch-minimal-prepare", "arch-minimal-smoke", "arch-phosh-prepare", "arch-phosh-smoke", "arch-plasma-prepare", "arch-plasma-smoke", "arch-plasma-bigscreen-prepare", "arch-plasma-bigscreen-smoke", "arch-plasma-mobile-prepare", "arch-plasma-mobile-smoke", "arch-qtile-prepare", "arch-qtile-smoke", "arch-qtile-wayland-prepare", "arch-qtile-wayland-smoke", "arch-sway-prepare", "arch-sway-smoke", "arch-wayfire-prepare", "arch-wayfire-smoke", "arch-xfce-prepare", "arch-xfce-smoke", "arch-xfce-wayland-prepare", "arch-xfce-wayland-smoke"],
  "microvm.arch-budgie": ["arch-budgie-prepare", "arch-budgie-smoke"],
  "microvm.arch-cinnamon": ["arch-cinnamon-prepare", "arch-cinnamon-smoke"],
  "microvm.arch-cinnamon-wayland": ["arch-cinnamon-wayland-prepare", "arch-cinnamon-wayland-smoke"],
  "microvm.arch-deepin": ["arch-deepin-prepare", "arch-deepin-smoke"],
  "microvm.arch-enlightenment": ["arch-enlightenment-prepare", "arch-enlightenment-smoke"],
  "microvm.arch-flashback": ["arch-flashback-prepare", "arch-flashback-smoke"],
  "microvm.arch-gnome": ["arch-gnome-prepare", "arch-gnome-smoke"],
  "microvm.arch-hyprland": ["arch-hyprland-prepare", "arch-hyprland-smoke"],
  "microvm.arch-i3": ["arch-i3-prepare", "arch-i3-smoke"],
  "microvm.arch-labwc": ["arch-labwc-prepare", "arch-labwc-smoke"],
  "microvm.arch-lxqt": ["arch-lxqt-prepare", "arch-lxqt-smoke"],
  "microvm.arch-lxqt-wayland": ["arch-lxqt-wayland-prepare", "arch-lxqt-wayland-smoke"],
  "microvm.arch-mangowm": ["arch-mangowm-prepare", "arch-mangowm-smoke"],
  "microvm.arch-mate": ["arch-mate-prepare", "arch-mate-smoke"],
  "microvm.arch-minimal": ["arch-minimal-prepare", "arch-minimal-smoke"],
  "microvm.arch-phosh": ["arch-phosh-prepare", "arch-phosh-smoke"],
  "microvm.arch-plasma": ["arch-plasma-prepare", "arch-plasma-smoke"],
  "microvm.arch-plasma-bigscreen": ["arch-plasma-bigscreen-prepare", "arch-plasma-bigscreen-smoke"],
  "microvm.arch-plasma-mobile": ["arch-plasma-mobile-prepare", "arch-plasma-mobile-smoke"],
  "microvm.arch-qtile": ["arch-qtile-prepare", "arch-qtile-smoke"],
  "microvm.arch-qtile-wayland": ["arch-qtile-wayland-prepare", "arch-qtile-wayland-smoke"],
  "microvm.arch-sway": ["arch-sway-prepare", "arch-sway-smoke"],
  "microvm.arch-wayfire": ["arch-wayfire-prepare", "arch-wayfire-smoke"],
  "microvm.arch-xfce": ["arch-xfce-prepare", "arch-xfce-smoke"],
  "microvm.arch-xfce-wayland": ["arch-xfce-wayland-prepare", "arch-xfce-wayland-smoke"],
  "microvm.bsd": ["freebsd-minimal-prepare", "freebsd-minimal-smoke", "netbsd-minimal-prepare", "netbsd-minimal-smoke"],
  "microvm.debian-minimal": ["debian-minimal-prepare", "debian-minimal-smoke"],
  "microvm.fedora-minimal": ["fedora-minimal-prepare", "fedora-minimal-smoke"],
  "microvm.freebsd-minimal": ["freebsd-minimal-prepare", "freebsd-minimal-smoke"],
  "microvm.hello": ["hello-publish"],
  "microvm.linux-nodesktop": ["alpine-minimal-prepare", "alpine-minimal-smoke", "arch-minimal-prepare", "arch-minimal-smoke", "debian-minimal-prepare", "debian-minimal-smoke", "fedora-minimal-prepare", "fedora-minimal-smoke", "nixos-minimal-prepare", "nixos-minimal-smoke", "opensuse-minimal-prepare", "opensuse-minimal-smoke", "ubuntu-minimal-prepare", "ubuntu-minimal-smoke", "void-minimal-prepare", "void-minimal-smoke", "void-musl-minimal-prepare", "void-musl-minimal-smoke"],
  "microvm.minimal": ["alpine-minimal-prepare", "alpine-minimal-smoke", "arch-minimal-prepare", "arch-minimal-smoke", "debian-minimal-prepare", "debian-minimal-smoke", "fedora-minimal-prepare", "fedora-minimal-smoke", "freebsd-minimal-prepare", "freebsd-minimal-smoke", "netbsd-minimal-prepare", "netbsd-minimal-smoke", "nixos-minimal-prepare", "nixos-minimal-smoke", "opensuse-minimal-prepare", "opensuse-minimal-smoke", "ubuntu-minimal-prepare", "ubuntu-minimal-smoke", "unikraft-minimal-prepare", "unikraft-minimal-smoke", "void-minimal-prepare", "void-minimal-smoke", "void-musl-minimal-prepare", "void-musl-minimal-smoke", "wamr-minimal-prepare", "wamr-minimal-smoke", "wasm-minimal-prepare", "wasm-minimal-smoke"],
  "microvm.netbsd-minimal": ["netbsd-minimal-prepare", "netbsd-minimal-smoke"],
  "microvm.nixos-minimal": ["nixos-minimal-prepare", "nixos-minimal-smoke"],
  "microvm.opensuse-minimal": ["opensuse-minimal-prepare", "opensuse-minimal-smoke"],
  "microvm.smoke-only.alpine-minimal": ["alpine-minimal-smoke"],
  "microvm.smoke-only.arch-budgie": ["arch-budgie-smoke"],
  "microvm.smoke-only.arch-cinnamon": ["arch-cinnamon-smoke"],
  "microvm.smoke-only.arch-cinnamon-wayland": ["arch-cinnamon-wayland-smoke"],
  "microvm.smoke-only.arch-deepin": ["arch-deepin-smoke"],
  "microvm.smoke-only.arch-enlightenment": ["arch-enlightenment-smoke"],
  "microvm.smoke-only.arch-flashback": ["arch-flashback-smoke"],
  "microvm.smoke-only.arch-gnome": ["arch-gnome-smoke"],
  "microvm.smoke-only.arch-hyprland": ["arch-hyprland-smoke"],
  "microvm.smoke-only.arch-i3": ["arch-i3-smoke"],
  "microvm.smoke-only.arch-labwc": ["arch-labwc-smoke"],
  "microvm.smoke-only.arch-lxqt": ["arch-lxqt-smoke"],
  "microvm.smoke-only.arch-lxqt-wayland": ["arch-lxqt-wayland-smoke"],
  "microvm.smoke-only.arch-mangowm": ["arch-mangowm-smoke"],
  "microvm.smoke-only.arch-mate": ["arch-mate-smoke"],
  "microvm.smoke-only.arch-minimal": ["arch-minimal-smoke"],
  "microvm.smoke-only.arch-phosh": ["arch-phosh-smoke"],
  "microvm.smoke-only.arch-plasma": ["arch-plasma-smoke"],
  "microvm.smoke-only.arch-plasma-bigscreen": ["arch-plasma-bigscreen-smoke"],
  "microvm.smoke-only.arch-plasma-mobile": ["arch-plasma-mobile-smoke"],
  "microvm.smoke-only.arch-qtile": ["arch-qtile-smoke"],
  "microvm.smoke-only.arch-qtile-wayland": ["arch-qtile-wayland-smoke"],
  "microvm.smoke-only.arch-sway": ["arch-sway-smoke"],
  "microvm.smoke-only.arch-wayfire": ["arch-wayfire-smoke"],
  "microvm.smoke-only.arch-xfce": ["arch-xfce-smoke"],
  "microvm.smoke-only.arch-xfce-wayland": ["arch-xfce-wayland-smoke"],
  "microvm.smoke-only.bsd": ["freebsd-minimal-smoke", "netbsd-minimal-smoke"],
  "microvm.smoke-only.debian-minimal": ["debian-minimal-smoke"],
  "microvm.smoke-only.fedora-minimal": ["fedora-minimal-smoke"],
  "microvm.smoke-only.freebsd-minimal": ["freebsd-minimal-smoke"],
  "microvm.smoke-only.hello": [],
  "microvm.smoke-only.linux-nodesktop": ["alpine-minimal-smoke", "arch-minimal-smoke", "debian-minimal-smoke", "fedora-minimal-smoke", "nixos-minimal-smoke", "opensuse-minimal-smoke", "ubuntu-minimal-smoke", "void-minimal-smoke", "void-musl-minimal-smoke"],
  "microvm.smoke-only.netbsd-minimal": ["netbsd-minimal-smoke"],
  "microvm.smoke-only.nixos-minimal": ["nixos-minimal-smoke"],
  "microvm.smoke-only.opensuse-minimal": ["opensuse-minimal-smoke"],
  "microvm.smoke-only.ubuntu-minimal": ["ubuntu-minimal-smoke"],
  "microvm.smoke-only.unikraft-minimal": ["unikraft-minimal-smoke"],
  "microvm.smoke-only.void-minimal": ["void-minimal-smoke"],
  "microvm.smoke-only.void-musl-minimal": ["void-musl-minimal-smoke"],
  "microvm.smoke-only.wamr-minimal": ["wamr-minimal-smoke"],
  "microvm.smoke-only.wasm-minimal": ["wasm-minimal-smoke"],
  "microvm.tiny": ["unikraft-minimal-prepare", "unikraft-minimal-smoke", "wamr-minimal-prepare", "wamr-minimal-smoke", "wasm-minimal-prepare", "wasm-minimal-smoke"],
  "microvm.ubuntu-minimal": ["ubuntu-minimal-prepare", "ubuntu-minimal-smoke"],
  "microvm.unikraft-minimal": ["unikraft-minimal-prepare", "unikraft-minimal-smoke"],
  "microvm.void-minimal": ["void-minimal-prepare", "void-minimal-smoke"],
  "microvm.void-musl-minimal": ["void-musl-minimal-prepare", "void-musl-minimal-smoke"],
  "microvm.wamr-minimal": ["wamr-minimal-prepare", "wamr-minimal-smoke"],
  "microvm.wasm-minimal": ["wasm-minimal-prepare", "wasm-minimal-smoke"],
};

for (const [name, guests] of Object.entries(PRESETS)) p.preset(name, guests);

export default p;

// Drive the plan under the orchestrator (GHA_CONTROL set); no-op under check/plan/local.
await runIfOrchestrated(p, { srcDir: process.cwd() });
