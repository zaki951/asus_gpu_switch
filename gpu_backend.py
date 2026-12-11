#!/usr/bin/env python3
"""Backend for inspecting and hard-enabling/hard-disabling the ASUS discrete NVIDIA GPU."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import glob
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import time
from typing import Callable

DGPU_DISABLE_PATHS = [
    "/sys/class/firmware-attributes/asus-armoury/attributes/dgpu_disable/current_value",
    "/sys/devices/platform/asus-nb-wmi/dgpu_disable",
]

GPU_MUX_PATHS = [
    "/sys/class/firmware-attributes/asus-armoury/attributes/gpu_mux_mode/current_value",
    "/sys/devices/platform/asus-nb-wmi/gpu_mux_mode",
]

PENDING_REBOOT_PATH = "/sys/class/firmware-attributes/asus-armoury/attributes/pending_reboot"
PCI_DEVICES_DIR = "/sys/bus/pci/devices"
PCI_RESCAN_PATH = "/sys/bus/pci/rescan"
NVIDIA_VENDOR_ID = "0x10de"
NVIDIA_MODULES_UNLOAD_ORDER = ["nvidia_drm", "nvidia_uvm", "nvidia_modeset", "nvidia"]
NVIDIA_MODULES_LOAD_ORDER = ["nvidia", "nvidia_modeset", "nvidia_uvm", "nvidia_drm"]

SAFE_ENV = {
    **os.environ,
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
}

SUPPORTED_LANGS = ("en", "fr")

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "smi_not_found": "nvidia-smi not found",
        "smi_unavailable": "Unavailable",
        "err_root": "ERROR: root privileges are required (use pkexec or sudo).",
        "err_no_dgpu_sysfs_full": "ERROR: ASUS dgpu_disable sysfs interface not found (asus_armoury / asus_nb_wmi).",
        "err_no_dgpu_sysfs": "ERROR: ASUS dgpu_disable sysfs interface not found.",
        "en_step1": "1/4 Writing '0' to {path} (ACPI/EC hardware power-on)...",
        "err_write": "ERROR writing to {path}: {exc}",
        "en_step2": "2/4 Checking PCI bus (rescanning if needed)...",
        "warn_rescan": "Warning during PCI rescan: {exc}",
        "err_no_pci": "ERROR: dgpu_disable=0 written, but no NVIDIA PCI device (0x10de) detected.",
        "note_pending_reboot": "Note: pending_reboot=1 -> a full reboot is requested by the firmware.",
        "detected_pci": "    Detected: {name}",
        "en_step3": "3/4 Checking nvidia kernel module for {kernel}...",
        "warn_no_kmod": (
            "WARNING: GPU is powered on and visible on the PCI bus, "
            "but the 'nvidia' kernel module is missing for kernel {kernel}."
        ),
        "hint_install_kmod": "    Run (Debian/Ubuntu): sudo apt update && sudo apt full-upgrade (or reinstall the NVIDIA driver).",
        "err_modprobe_load": "ERROR loading {mod}: {err}",
        "note_mod_not_loaded": "    Note: {mod} not loaded ({err})",
        "loaded_mod": "    Loaded module: {mod}",
        "en_step4": "4/4 Checking nvidia-smi...",
        "en_success": "SUCCESS: GPU ready without reboot -> {summary}",
        "info_prime_nvidia": (
            "Info: prime-select is set to 'nvidia'. CUDA / Render Offload already works, "
            "but to switch the entire desktop session to the dGPU, log out and log back in."
        ),
        "en_partial": "GPU powered on and modules loaded, but nvidia-smi returned: {summary}",
        "dis_refused_mux": (
            "REFUSED: MUX is currently in dGPU-only mode (gpu_mux_mode=0). "
            "Firmware forbids disabling the dGPU in this mode."
        ),
        "dis_step1": "1/4 Checking processes using /dev/nvidia*...",
        "dis_refused_procs": "REFUSED: processes are still using the NVIDIA GPU: {blockers}",
        "dis_hint_procs": (
            "    Close these applications (or switch to 'sudo prime-select on-demand' and log out/in "
            "if the display server holds the GPU) before disabling the dGPU."
        ),
        "dis_step2": "2/4 Unloading NVIDIA kernel modules...",
        "err_modprobe_unload": "ERROR: failed to unload {mod}: {err}",
        "dis_abort_safe": "    Aborting safely (GPU was not powered off).",
        "unloaded_mod": "    Unloaded module: {mod}",
        "dis_step3": "3/4 Cleanly removing NVIDIA PCI device...",
        "removed_pci": "    Removed PCI device: {bdf}",
        "warn_remove_pci": "    Warning removing {bdf}: {exc}",
        "dis_step4": "4/4 Writing '1' to {path} (ACPI/EC hardware power-off)...",
        "dis_success": "SUCCESS: NVIDIA GPU hardware-disabled without reboot (dgpu_disable=1).",
        "dis_after": "Post-disable state: dgpu_disable={dgpu}, remaining PCI={remaining}",
    },
    "fr": {
        "smi_not_found": "nvidia-smi introuvable",
        "smi_unavailable": "Inaccessible",
        "err_root": "ERREUR : les droits root sont requis (utilisez pkexec ou sudo).",
        "err_no_dgpu_sysfs_full": "ERREUR : interface sysfs ASUS dgpu_disable introuvable (asus_armoury / asus_nb_wmi).",
        "err_no_dgpu_sysfs": "ERREUR : interface sysfs ASUS dgpu_disable introuvable.",
        "en_step1": "1/4 Écriture de '0' dans {path} (réactivation matérielle ACPI/EC)...",
        "err_write": "ERREUR lors de l'écriture dans {path} : {exc}",
        "en_step2": "2/4 Vérification du bus PCI (rescan si nécessaire)...",
        "warn_rescan": "Avertissement lors du rescan PCI : {exc}",
        "err_no_pci": "ERREUR : dgpu_disable=0 écrit, mais aucun périphérique PCI NVIDIA (0x10de) détecté.",
        "note_pending_reboot": "Note : pending_reboot=1 -> un redémarrage complet est demandé par le firmware.",
        "detected_pci": "    Détecté : {name}",
        "en_step3": "3/4 Vérification du module noyau nvidia pour {kernel}...",
        "warn_no_kmod": (
            "ATTENTION : Le GPU est réactivé matériellement et visible sur le bus PCI, "
            "mais le module noyau 'nvidia' est absent pour le noyau {kernel}."
        ),
        "hint_install_kmod": "    Exécutez (Debian/Ubuntu) : sudo apt update && sudo apt full-upgrade (ou réinstallez le pilote NVIDIA).",
        "err_modprobe_load": "ERREUR lors du chargement de {mod} : {err}",
        "note_mod_not_loaded": "    Note : {mod} non chargé ({err})",
        "loaded_mod": "    Module chargé : {mod}",
        "en_step4": "4/4 Vérification nvidia-smi...",
        "en_success": "SUCCÈS : GPU prêt sans redémarrage -> {summary}",
        "info_prime_nvidia": (
            "Info : prime-select est sur 'nvidia'. Le calcul CUDA / Render Offload fonctionne déjà, "
            "mais pour basculer tout l'affichage du bureau sur le dGPU, fermez/rouvrez la session."
        ),
        "en_partial": "GPU alimenté et modules chargés, mais nvidia-smi a répondu : {summary}",
        "dis_refused_mux": (
            "REFUSÉ : le MUX est actuellement en mode dGPU-only (gpu_mux_mode=0). "
            "Le firmware interdit de couper le dGPU dans ce mode."
        ),
        "dis_step1": "1/4 Vérification des processus utilisant /dev/nvidia*...",
        "dis_refused_procs": "REFUSÉ : des processus utilisent encore le GPU NVIDIA : {blockers}",
        "dis_hint_procs": (
            "    Fermez ces applications (ou passez en 'sudo prime-select on-demand' puis rouvrez "
            "la session si le serveur graphique tient le GPU) avant de couper le dGPU."
        ),
        "dis_step2": "2/4 Déchargement des modules noyau NVIDIA...",
        "err_modprobe_unload": "ERREUR : impossible de décharger {mod} : {err}",
        "dis_abort_safe": "    Abandon par sécurité (le GPU n'a pas été coupé).",
        "unloaded_mod": "    Module déchargé : {mod}",
        "dis_step3": "3/4 Retrait propre du périphérique PCI NVIDIA...",
        "removed_pci": "    Périphérique PCI retiré : {bdf}",
        "warn_remove_pci": "    Avertissement lors du retrait de {bdf} : {exc}",
        "dis_step4": "4/4 Écriture de '1' dans {path} (coupure matérielle ACPI/EC)...",
        "dis_success": "SUCCÈS : GPU NVIDIA coupé matériellement sans redémarrage (dgpu_disable=1).",
        "dis_after": "État après coupure : dgpu_disable={dgpu}, PCI restants={remaining}",
    },
}


def detect_default_lang() -> str:
    """Detect default UI/CLI language ('fr' or 'en') from environment locale."""
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var, "").strip().lower()
        if val:
            return "fr" if val.startswith("fr") else "en"
    return "en"


def normalize_lang(lang: str | None) -> str:
    """Return a supported language code ('en' or 'fr')."""
    if lang and lang.lower() in SUPPORTED_LANGS:
        return lang.lower()
    return detect_default_lang()


def _msg(lang: str, key: str, **kwargs: object) -> str:
    table = MESSAGES.get(lang, MESSAGES["en"])
    template = table[key]
    return template.format(**kwargs) if kwargs else template


@dataclass
class GpuStatus:
    dgpu_disable: str | None
    dgpu_disable_path: str | None
    gpu_mux_mode: str | None
    pending_reboot: str | None
    pci_devices: list[str]
    pci_names: list[str]
    kernel_release: str
    nvidia_module_available: bool
    loaded_modules: list[str]
    prime_mode: str | None
    nvidia_smi_ok: bool
    nvidia_smi_summary: str


def _read_first_existing(paths: list[str]) -> tuple[str | None, str | None]:
    for path in paths:
        try:
            value = Path(path).read_text(encoding="utf-8").strip()
            return value, path
        except OSError:
            continue
    return None, None


def _run(cmd: list[str], timeout: int = 10) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=SAFE_ENV,
        check=False,
    )


def _find_cmd(name: str) -> str:
    return shutil.which(name, path=SAFE_ENV["PATH"]) or name


def find_nvidia_pci_bdfs() -> list[str]:
    """Return sorted PCI bus-device-function IDs for NVIDIA devices (vendor 0x10de)."""
    bdfs: list[str] = []
    for vendor_file in sorted(glob.glob(f"{PCI_DEVICES_DIR}/*/vendor")):
        try:
            vendor = Path(vendor_file).read_text(encoding="utf-8").strip().lower()
            if vendor == NVIDIA_VENDOR_ID:
                bdfs.append(Path(vendor_file).parent.name)
        except OSError:
            continue
    return bdfs


def _get_pci_names(bdfs: list[str]) -> list[str]:
    if not bdfs:
        return []
    lspci_bin = _find_cmd("lspci")
    names: list[str] = []
    for bdf in bdfs:
        res = _run([lspci_bin, "-s", bdf], timeout=5)
        line = res.stdout.strip()
        if line:
            names.append(line)
        else:
            names.append(bdf)
    return names


def _get_loaded_nvidia_modules() -> list[str]:
    loaded: list[str] = []
    try:
        lines = Path("/proc/modules").read_text(encoding="utf-8").splitlines()
    except OSError:
        return loaded
    targets = set(NVIDIA_MODULES_UNLOAD_ORDER)
    for line in lines:
        mod = line.split(" ", 1)[0].strip()
        if mod in targets:
            loaded.append(mod)
    return loaded


def _is_nvidia_module_available() -> bool:
    modinfo_bin = _find_cmd("modinfo")
    res = _run([modinfo_bin, "nvidia"], timeout=5)
    return res.returncode == 0


def _get_prime_mode() -> str | None:
    prime_bin = shutil.which("prime-select", path=SAFE_ENV["PATH"])
    if not prime_bin:
        return None
    res = _run([prime_bin, "query"], timeout=5)
    if res.returncode == 0:
        return res.stdout.strip()
    return None


def _get_nvidia_smi_status(lang: str = "en") -> tuple[bool, str]:
    lang = normalize_lang(lang)
    smi_bin = shutil.which("nvidia-smi", path=SAFE_ENV["PATH"])
    if not smi_bin:
        return False, _msg(lang, "smi_not_found")
    res = _run(
        [
            smi_bin,
            "--query-gpu=name,temperature.gpu,power.draw",
            "--format=csv,noheader",
        ],
        timeout=4,
    )
    if res.returncode == 0 and res.stdout.strip():
        return True, res.stdout.strip().splitlines()[0]
    err = (res.stderr or res.stdout).strip().splitlines()
    return False, err[0] if err else _msg(lang, "smi_unavailable")


def get_status(lang: str | None = None) -> GpuStatus:
    """Collect current ASUS dGPU, PCI, kernel module, and NVIDIA driver status."""
    resolved_lang = normalize_lang(lang)
    dgpu_disable, dgpu_path = _read_first_existing(DGPU_DISABLE_PATHS)
    gpu_mux_mode, _ = _read_first_existing(GPU_MUX_PATHS)
    pending_reboot, _ = _read_first_existing([PENDING_REBOOT_PATH])
    bdfs = find_nvidia_pci_bdfs()
    pci_names = _get_pci_names(bdfs)
    loaded_modules = _get_loaded_nvidia_modules()
    mod_avail = _is_nvidia_module_available()
    prime_mode = _get_prime_mode()
    smi_ok, smi_summary = _get_nvidia_smi_status(resolved_lang)

    return GpuStatus(
        dgpu_disable=dgpu_disable,
        dgpu_disable_path=dgpu_path,
        gpu_mux_mode=gpu_mux_mode,
        pending_reboot=pending_reboot,
        pci_devices=bdfs,
        pci_names=pci_names,
        kernel_release=platform.release(),
        nvidia_module_available=mod_avail,
        loaded_modules=loaded_modules,
        prime_mode=prime_mode,
        nvidia_smi_ok=smi_ok,
        nvidia_smi_summary=smi_summary,
    )


def _write_sysfs(path: str, value: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"{value}\n")


def _find_blocking_nvidia_pids() -> list[str]:
    """Return human-readable PID/command strings for processes holding /dev/nvidia*."""
    dev_nodes = sorted(glob.glob("/dev/nvidia*"))
    if not dev_nodes:
        return []
    fuser_bin = _find_cmd("fuser")
    res = _run([fuser_bin, *dev_nodes], timeout=5)
    raw_pids = set()
    for token in (res.stdout + " " + res.stderr).split():
        cleaned = token.rstrip("mMeEcCrRtT")
        if cleaned.isdigit():
            raw_pids.add(cleaned)

    blockers: list[str] = []
    for pid in sorted(raw_pids, key=int):
        comm = "?"
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
        except OSError:
            pass
        blockers.append(f"{pid} ({comm})")
    return blockers


def hard_enable(log: Callable[[str], None] = print, lang: str | None = None) -> int:
    """Power on the ASUS dGPU (dgpu_disable=0), rescan PCI, and load NVIDIA modules."""
    resolved_lang = normalize_lang(lang)
    if os.geteuid() != 0:
        log(_msg(resolved_lang, "err_root"))
        return 1

    _, dgpu_path = _read_first_existing(DGPU_DISABLE_PATHS)
    if not dgpu_path:
        log(_msg(resolved_lang, "err_no_dgpu_sysfs_full"))
        return 1

    log(_msg(resolved_lang, "en_step1", path=dgpu_path))
    try:
        _write_sysfs(dgpu_path, "0")
    except OSError as exc:
        log(_msg(resolved_lang, "err_write", path=dgpu_path, exc=exc))
        return 1

    log(_msg(resolved_lang, "en_step2"))
    bdfs = find_nvidia_pci_bdfs()
    if not bdfs:
        try:
            _write_sysfs(PCI_RESCAN_PATH, "1")
        except OSError as exc:
            log(_msg(resolved_lang, "warn_rescan", exc=exc))
        for _ in range(15):
            time.sleep(0.25)
            bdfs = find_nvidia_pci_bdfs()
            if bdfs:
                break

    if not bdfs:
        log(_msg(resolved_lang, "err_no_pci"))
        pending, _ = _read_first_existing([PENDING_REBOOT_PATH])
        if pending == "1":
            log(_msg(resolved_lang, "note_pending_reboot"))
        return 1

    for name in _get_pci_names(bdfs):
        log(_msg(resolved_lang, "detected_pci", name=name))

    kernel_rel = platform.release()
    log(_msg(resolved_lang, "en_step3", kernel=kernel_rel))
    if not _is_nvidia_module_available():
        log(_msg(resolved_lang, "warn_no_kmod", kernel=kernel_rel))
        log(_msg(resolved_lang, "hint_install_kmod"))
        return 2

    modprobe_bin = _find_cmd("modprobe")
    for mod in NVIDIA_MODULES_LOAD_ORDER:
        res = _run([modprobe_bin, mod], timeout=15)
        if res.returncode != 0:
            if mod == "nvidia":
                log(_msg(resolved_lang, "err_modprobe_load", mod=mod, err=res.stderr.strip()))
                return 1
            log(_msg(resolved_lang, "note_mod_not_loaded", mod=mod, err=res.stderr.strip()))
        else:
            log(_msg(resolved_lang, "loaded_mod", mod=mod))

    time.sleep(0.5)
    log(_msg(resolved_lang, "en_step4"))
    smi_ok, smi_summary = _get_nvidia_smi_status(resolved_lang)
    if smi_ok:
        log(_msg(resolved_lang, "en_success", summary=smi_summary))
        prime_mode = _get_prime_mode()
        if prime_mode == "nvidia":
            log(_msg(resolved_lang, "info_prime_nvidia"))
        return 0

    log(_msg(resolved_lang, "en_partial", summary=smi_summary))
    return 0


def hard_disable(log: Callable[[str], None] = print, lang: str | None = None) -> int:
    """Safely unload NVIDIA modules, remove PCI device, and cut dGPU power (dgpu_disable=1)."""
    resolved_lang = normalize_lang(lang)
    if os.geteuid() != 0:
        log(_msg(resolved_lang, "err_root"))
        return 1

    mux_val, _ = _read_first_existing(GPU_MUX_PATHS)
    if mux_val == "0":
        log(_msg(resolved_lang, "dis_refused_mux"))
        return 1

    _, dgpu_path = _read_first_existing(DGPU_DISABLE_PATHS)
    if not dgpu_path:
        log(_msg(resolved_lang, "err_no_dgpu_sysfs"))
        return 1

    log(_msg(resolved_lang, "dis_step1"))
    blockers = _find_blocking_nvidia_pids()
    if blockers:
        log(_msg(resolved_lang, "dis_refused_procs", blockers=", ".join(blockers)))
        log(_msg(resolved_lang, "dis_hint_procs"))
        return 1

    systemctl_bin = _find_cmd("systemctl")
    _run([systemctl_bin, "stop", "nvidia-persistenced"], timeout=10)

    log(_msg(resolved_lang, "dis_step2"))
    modprobe_bin = _find_cmd("modprobe")
    loaded = set(_get_loaded_nvidia_modules())
    for mod in NVIDIA_MODULES_UNLOAD_ORDER:
        if mod not in loaded:
            continue
        res = _run([modprobe_bin, "-r", mod], timeout=15)
        if res.returncode != 0:
            log(_msg(resolved_lang, "err_modprobe_unload", mod=mod, err=res.stderr.strip()))
            log(_msg(resolved_lang, "dis_abort_safe"))
            return 1
        log(_msg(resolved_lang, "unloaded_mod", mod=mod))

    log(_msg(resolved_lang, "dis_step3"))
    for bdf in sorted(find_nvidia_pci_bdfs(), reverse=True):
        remove_path = f"{PCI_DEVICES_DIR}/{bdf}/remove"
        try:
            _write_sysfs(remove_path, "1")
            log(_msg(resolved_lang, "removed_pci", bdf=bdf))
        except OSError as exc:
            log(_msg(resolved_lang, "warn_remove_pci", bdf=bdf, exc=exc))

    time.sleep(0.3)
    log(_msg(resolved_lang, "dis_step4", path=dgpu_path))
    try:
        _write_sysfs(dgpu_path, "1")
    except OSError as exc:
        log(_msg(resolved_lang, "err_write", path=dgpu_path, exc=exc))
        return 1

    dgpu_after, _ = _read_first_existing(DGPU_DISABLE_PATHS)
    remaining = find_nvidia_pci_bdfs()
    if dgpu_after == "1" and not remaining:
        log(_msg(resolved_lang, "dis_success"))
        return 0

    log(_msg(resolved_lang, "dis_after", dgpu=dgpu_after, remaining=remaining))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="ASUS ROG Hard GPU Switch backend")
    parser.add_argument(
        "--action",
        choices=["status", "enable", "disable"],
        default="status",
        help="Action to execute (status, enable, disable)",
    )
    parser.add_argument(
        "--lang",
        choices=list(SUPPORTED_LANGS),
        default=None,
        help="Output language (en or fr; defaults to system locale)",
    )
    args = parser.parse_args()
    lang = normalize_lang(args.lang)

    if args.action == "status":
        print(json.dumps(asdict(get_status(lang=lang)), indent=2, ensure_ascii=False))
        return 0
    if args.action == "enable":
        return hard_enable(lang=lang)
    if args.action == "disable":
        return hard_disable(lang=lang)
    return 1


if __name__ == "__main__":
    sys.exit(main())
