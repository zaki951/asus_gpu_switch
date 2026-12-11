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
NVIDIA_DAEMON_SERVICES = ("nvidia-powerd", "nvidia-persistenced")
DISPLAY_MANAGER_CANDIDATES = (
    "display-manager.service",
    "gdm.service",
    "gdm3.service",
    "sddm.service",
    "lightdm.service",
)
DISPLAY_SERVER_PROCS = {
    "gnome-shell",
    "Xorg",
    "Xwayland",
    "kwin_wayland",
    "kwin_x11",
    "sway",
    "Hyprland",
    "weston",
    "mutter",
    "plasmashell",
}
BOOT_DISABLE_SERVICE_NAME = "asus-dgpu-disable.service"
BOOT_DISABLE_SERVICE_PATH = Path(f"/etc/systemd/system/{BOOT_DISABLE_SERVICE_NAME}")
EXIT_BLOCKED_BY_PROCS = 3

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
        "dis_step1": "1/4 Stopping NVIDIA daemons & checking processes using GPU nodes...",
        "stopped_daemon": "    Stopped service: {svc}",
        "restored_daemon": "    Restored service: {svc}",
        "started_daemon": "    Started service: {svc}",
        "cleared_boot_disable": "    Disabled boot-time Eco service ({svc}).",
        "dis_refused_procs": "REFUSED: processes are still using the NVIDIA GPU: {blockers}",
        "dis_hint_procs": (
            "    Close these applications before disabling the dGPU."
        ),
        "dis_hint_wayland": (
            "    Your active graphical session (display server / Vulkan-EGL apps) is holding the NVIDIA GPU.\n"
            "    Live module unloading is blocked until the display session restarts without the dGPU.\n"
            "    Options: use '--action disable-restart-dm' (no reboot, closes open windows) or "
            "'--action schedule-disable' (applies on next boot)."
        ),
        "sched_ok": "SUCCESS: Boot-time dGPU disable enabled ({svc}). The dGPU will be powered off before the login screen on next boot.",
        "sched_err": "ERROR enabling boot-time dGPU disable ({svc}): {err}",
        "unsched_ok": "SUCCESS: Boot-time dGPU disable cleared ({svc}).",
        "unsched_noop": "Boot-time dGPU disable service ({svc}) is not active.",
        "dm_not_found": "ERROR: No active systemd display-manager service found.",
        "dm_restart_launch": "Scheduling detached graphical session restart & dGPU power-off (no reboot)...",
        "dm_restart_err": "ERROR launching detached session restart: {err}",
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
        "dis_step1": "1/4 Arrêt des démons NVIDIA et vérification des processus utilisant le GPU...",
        "stopped_daemon": "    Service arrêté : {svc}",
        "restored_daemon": "    Service relancé : {svc}",
        "started_daemon": "    Service démarré : {svc}",
        "cleared_boot_disable": "    Service Eco au démarrage désactivé ({svc}).",
        "dis_refused_procs": "REFUSÉ : des processus utilisent encore le GPU NVIDIA : {blockers}",
        "dis_hint_procs": (
            "    Fermez ces applications avant de couper le dGPU."
        ),
        "dis_hint_wayland": (
            "    Votre session graphique active (serveur d'affichage / apps Vulkan-EGL) retient le GPU NVIDIA.\n"
            "    Le déchargement à chaud est impossible tant que la session graphique n'est pas redémarrée sans le dGPU.\n"
            "    Options : utilisez '--action disable-restart-dm' (sans redémarrage, ferme les fenêtres ouvertes) "
            "ou '--action schedule-disable' (actif au prochain démarrage)."
        ),
        "sched_ok": "SUCCÈS : coupure du dGPU au démarrage activée ({svc}). Le dGPU sera coupé avant l'écran de connexion au prochain démarrage.",
        "sched_err": "ERREUR lors de l'activation du service au démarrage ({svc}) : {err}",
        "unsched_ok": "SUCCÈS : coupure du dGPU au démarrage annulée ({svc}).",
        "unsched_noop": "Le service de coupure au démarrage ({svc}) n'était pas activé.",
        "dm_not_found": "ERREUR : aucun service display-manager systemd actif détecté.",
        "dm_restart_launch": "Lancement du redémarrage de session détaché avec coupure du dGPU (sans reboot)...",
        "dm_restart_err": "ERREUR lors du lancement du redémarrage détaché : {err}",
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
    boot_disable_scheduled: bool = False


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
    boot_scheduled = _is_boot_disable_scheduled()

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
        boot_disable_scheduled=boot_scheduled,
    )


def _write_sysfs(path: str, value: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"{value}\n")


def _find_nvidia_drm_nodes() -> list[str]:
    """Return /dev/dri/card* and /dev/dri/renderD* device nodes owned by NVIDIA (0x10de)."""
    nodes: list[str] = []
    for sys_drm in sorted(
        [*glob.glob("/sys/class/drm/card[0-9]*"), *glob.glob("/sys/class/drm/renderD[0-9]*")]
    ):
        name = Path(sys_drm).name
        if "-" in name:
            continue
        vendor_path = Path(sys_drm) / "device" / "vendor"
        try:
            vendor = vendor_path.read_text(encoding="utf-8").strip().lower()
        except OSError:
            continue
        if vendor == NVIDIA_VENDOR_ID:
            dev_node = f"/dev/dri/{name}"
            if Path(dev_node).exists():
                nodes.append(dev_node)
    return nodes


def _find_blocking_nvidia_pids() -> list[tuple[str, str]]:
    """Return sorted (pid, comm) pairs for processes holding /dev/nvidia* or NVIDIA DRM nodes."""
    dev_nodes = sorted(set(glob.glob("/dev/nvidia*") + _find_nvidia_drm_nodes()))
    if not dev_nodes:
        return []
    fuser_bin = _find_cmd("fuser")
    res = _run([fuser_bin, *dev_nodes], timeout=5)
    raw_pids = set()
    for token in res.stdout.split():
        cleaned = token.rstrip("mMeEcCrRtT")
        if cleaned.isdigit():
            raw_pids.add(cleaned)

    blockers: list[tuple[str, str]] = []
    for pid in sorted(raw_pids, key=int):
        if int(pid) == os.getpid():
            continue
        comm = "?"
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8").strip()
        except OSError:
            pass
        blockers.append((pid, comm))
    return blockers


def _stop_nvidia_daemons(log: Callable[[str], None], lang: str) -> list[str]:
    """Stop active NVIDIA systemd daemons before checking user processes."""
    systemctl_bin = shutil.which("systemctl", path=SAFE_ENV["PATH"])
    if not systemctl_bin:
        return []
    stopped: list[str] = []
    for svc in NVIDIA_DAEMON_SERVICES:
        active = _run([systemctl_bin, "is-active", "--quiet", svc], timeout=5)
        if active.returncode == 0:
            res = _run([systemctl_bin, "stop", svc], timeout=10)
            if res.returncode == 0:
                stopped.append(svc)
                log(_msg(lang, "stopped_daemon", svc=svc))
    if stopped:
        for _ in range(10):
            if not any(comm in NVIDIA_DAEMON_SERVICES for _, comm in _find_blocking_nvidia_pids()):
                break
            time.sleep(0.15)
    return stopped


def _restore_nvidia_daemons(services: list[str], log: Callable[[str], None], lang: str) -> None:
    """Restart NVIDIA daemons that were stopped prior to an aborted disable."""
    if not services:
        return
    systemctl_bin = shutil.which("systemctl", path=SAFE_ENV["PATH"])
    if not systemctl_bin:
        return
    for svc in services:
        res = _run([systemctl_bin, "start", svc], timeout=10)
        if res.returncode == 0:
            log(_msg(lang, "restored_daemon", svc=svc))


def _is_boot_disable_scheduled() -> bool:
    systemctl_bin = shutil.which("systemctl", path=SAFE_ENV["PATH"])
    if not systemctl_bin:
        return False
    res = _run([systemctl_bin, "is-enabled", "--quiet", BOOT_DISABLE_SERVICE_NAME], timeout=5)
    return res.returncode == 0


def _build_boot_disable_unit() -> str:
    backend_path = Path(__file__).resolve()
    app_dir = backend_path.parent
    python_bin = sys.executable or "/usr/bin/python3"
    return (
        "[Unit]\n"
        "Description=ASUS ROG Hard Disable NVIDIA dGPU before Display Manager\n"
        "After=systemd-udev-settle.service local-fs.target\n"
        "Before=gpu-manager.service display-manager.service nvidia-powerd.service nvidia-persistenced.service\n"
        f"RequiresMountsFor={app_dir}\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"ExecStart={python_bin} {backend_path} --action disable --lang en\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def _install_and_enable_boot_disable() -> tuple[bool, str]:
    systemctl_bin = _find_cmd("systemctl")
    try:
        BOOT_DISABLE_SERVICE_PATH.write_text(_build_boot_disable_unit(), encoding="utf-8")
    except OSError as exc:
        return False, str(exc)
    reload_res = _run([systemctl_bin, "daemon-reload"], timeout=10)
    if reload_res.returncode != 0:
        return False, (reload_res.stderr or reload_res.stdout).strip()
    en_res = _run([systemctl_bin, "enable", BOOT_DISABLE_SERVICE_NAME], timeout=10)
    if en_res.returncode != 0:
        return False, (en_res.stderr or en_res.stdout).strip()
    return True, ""


def _disable_boot_disable_service() -> bool:
    systemctl_bin = shutil.which("systemctl", path=SAFE_ENV["PATH"])
    changed = False
    if systemctl_bin and _is_boot_disable_scheduled():
        _run([systemctl_bin, "disable", BOOT_DISABLE_SERVICE_NAME], timeout=10)
        changed = True
    if BOOT_DISABLE_SERVICE_PATH.exists():
        try:
            BOOT_DISABLE_SERVICE_PATH.unlink()
            changed = True
        except OSError:
            pass
        if systemctl_bin:
            _run([systemctl_bin, "daemon-reload"], timeout=10)
    return changed


def _detect_display_manager_service() -> str | None:
    systemctl_bin = shutil.which("systemctl", path=SAFE_ENV["PATH"])
    if not systemctl_bin:
        return None
    for unit in DISPLAY_MANAGER_CANDIDATES:
        res = _run([systemctl_bin, "is-active", "--quiet", unit], timeout=5)
        if res.returncode == 0:
            return unit
    return None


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

    if _disable_boot_disable_service():
        log(_msg(resolved_lang, "cleared_boot_disable", svc=BOOT_DISABLE_SERVICE_NAME))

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
    systemctl_bin = shutil.which("systemctl", path=SAFE_ENV["PATH"])
    if systemctl_bin:
        en_check = _run([systemctl_bin, "is-enabled", "--quiet", "nvidia-powerd"], timeout=5)
        if en_check.returncode == 0:
            if _run([systemctl_bin, "start", "nvidia-powerd"], timeout=10).returncode == 0:
                log(_msg(resolved_lang, "started_daemon", svc="nvidia-powerd"))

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
    stopped_daemons = _stop_nvidia_daemons(log, resolved_lang)
    blockers = _find_blocking_nvidia_pids()
    if blockers:
        blocker_text = ", ".join(f"{pid} ({comm})" for pid, comm in blockers)
        log(_msg(resolved_lang, "dis_refused_procs", blockers=blocker_text))
        if any(comm in DISPLAY_SERVER_PROCS for _, comm in blockers):
            log(_msg(resolved_lang, "dis_hint_wayland"))
        else:
            log(_msg(resolved_lang, "dis_hint_procs"))
        _restore_nvidia_daemons(stopped_daemons, log, resolved_lang)
        return EXIT_BLOCKED_BY_PROCS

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
            _restore_nvidia_daemons(stopped_daemons, log, resolved_lang)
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


def schedule_disable(log: Callable[[str], None] = print, lang: str | None = None) -> int:
    """Install and enable boot-time systemd unit to hard-disable the dGPU before display-manager."""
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

    ok, err = _install_and_enable_boot_disable()
    if not ok:
        log(_msg(resolved_lang, "sched_err", svc=BOOT_DISABLE_SERVICE_NAME, err=err))
        return 1
    log(_msg(resolved_lang, "sched_ok", svc=BOOT_DISABLE_SERVICE_NAME))
    return 0


def unschedule_disable(log: Callable[[str], None] = print, lang: str | None = None) -> int:
    """Disable and remove the boot-time dGPU disable systemd unit."""
    resolved_lang = normalize_lang(lang)
    if os.geteuid() != 0:
        log(_msg(resolved_lang, "err_root"))
        return 1

    if _disable_boot_disable_service():
        log(_msg(resolved_lang, "unsched_ok", svc=BOOT_DISABLE_SERVICE_NAME))
    else:
        log(_msg(resolved_lang, "unsched_noop", svc=BOOT_DISABLE_SERVICE_NAME))
    return 0


def disable_restart_dm(log: Callable[[str], None] = print, lang: str | None = None) -> int:
    """Launch a detached systemd unit to stop DM, hard-disable dGPU, and restart DM."""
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

    dm_unit = _detect_display_manager_service()
    if not dm_unit:
        log(_msg(resolved_lang, "dm_not_found"))
        return 1

    ok, err = _install_and_enable_boot_disable()
    if not ok:
        log(_msg(resolved_lang, "sched_err", svc=BOOT_DISABLE_SERVICE_NAME, err=err))
        return 1

    systemd_run_bin = _find_cmd("systemd-run")
    backend_path = Path(__file__).resolve()
    python_bin = sys.executable or "/usr/bin/python3"
    unit_name = f"asus-gpu-switch-restart-{int(time.time())}"
    log(_msg(resolved_lang, "dm_restart_launch"))
    res = _run(
        [
            systemd_run_bin,
            f"--unit={unit_name}",
            "--collect",
            "--no-block",
            python_bin,
            str(backend_path),
            "--action",
            "_detached-disable-restart",
            "--lang",
            resolved_lang,
        ],
        timeout=10,
    )
    if res.returncode != 0:
        err_txt = (res.stderr or res.stdout).strip()
        log(_msg(resolved_lang, "dm_restart_err", err=err_txt))
        return 1
    return 0


def _detached_disable_restart(log: Callable[[str], None] = print, lang: str | None = None) -> int:
    """Internal detached worker: stop DM, wait for GPU release, hard-disable, and start DM."""
    resolved_lang = normalize_lang(lang)
    if os.geteuid() != 0:
        log(_msg(resolved_lang, "err_root"))
        return 1

    dm_unit = _detect_display_manager_service() or "display-manager.service"
    systemctl_bin = _find_cmd("systemctl")
    time.sleep(0.5)
    try:
        _run([systemctl_bin, "stop", dm_unit], timeout=30)
        for _ in range(20):
            non_daemon = [
                p for p in _find_blocking_nvidia_pids() if p[1] not in NVIDIA_DAEMON_SERVICES
            ]
            if not non_daemon:
                break
            time.sleep(0.5)
        return hard_disable(log=log, lang=resolved_lang)
    finally:
        _run([systemctl_bin, "start", dm_unit], timeout=30)


def main() -> int:
    parser = argparse.ArgumentParser(description="ASUS ROG Hard GPU Switch backend")
    parser.add_argument(
        "--action",
        choices=[
            "status",
            "enable",
            "disable",
            "schedule-disable",
            "unschedule-disable",
            "disable-restart-dm",
            "_detached-disable-restart",
        ],
        default="status",
        help="Action to execute",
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
    if args.action == "schedule-disable":
        return schedule_disable(lang=lang)
    if args.action == "unschedule-disable":
        return unschedule_disable(lang=lang)
    if args.action == "disable-restart-dm":
        return disable_restart_dm(lang=lang)
    if args.action == "_detached-disable-restart":
        return _detached_disable_restart(lang=lang)
    return 1


if __name__ == "__main__":
    sys.exit(main())
