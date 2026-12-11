#!/usr/bin/env python3
"""Simple PyQt6 GUI to hard-enable or hard-disable the ASUS NVIDIA dGPU."""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from gpu_backend import (
    EXIT_BLOCKED_BY_PROCS,
    SUPPORTED_LANGS,
    GpuStatus,
    detect_default_lang,
    get_status,
    normalize_lang,
)

APP_DIR = Path(__file__).resolve().parent
BACKEND_PATH = APP_DIR / "gpu_backend.py"

UI_STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "window_title": "ASUS ROG — Hard GPU Switch",
        "header_title": "NVIDIA dGPU — Hardware Control (ACPI/EC)",
        "header_subtitle": (
            "Power on or cut off the NVIDIA GPU at the ASUS firmware level "
            "(even if disabled under Windows)."
        ),
        "refresh_btn": "Refresh",
        "row_power": "GPU Power (dgpu_disable)",
        "row_pci": "NVIDIA PCI Bus",
        "row_kernel": "NVIDIA Kernel Module",
        "row_mux": "MUX / prime-select",
        "row_smi": "nvidia-smi",
        "enable_btn": "⚡ HARD ENABLE (Power On GPU)",
        "disable_btn": "⏻ HARD DISABLE (Power Off GPU)",
        "log_placeholder": "Execution logs will appear here...",
        "footer_note": (
            "No reboot needed: works hot-plugged in Hybrid mode (CUDA, nvidia-smi, Render Offload). "
            "A reboot or re-login is only required to switch the MUX or full desktop display."
        ),
        "power_on": "POWERED ON (dgpu_disable = 0)",
        "power_off": "POWERED OFF (dgpu_disable = 1)",
        "power_unknown": "ASUS interface not detected",
        "boot_sched_tag": " • Eco at boot active",
        "blocked_title": "NVIDIA GPU held by active session",
        "blocked_body": (
            "Your graphical session (e.g. gnome-shell or Vulkan/EGL apps) is holding /dev/nvidia* or DRM nodes, "
            "so the NVIDIA kernel module cannot be unloaded live.\n\n"
            "• Restart Session & Disable (No Reboot): closes all open windows immediately (save your work first!) "
            "and returns to the login screen with the dGPU powered off.\n"
            "• Disable on Next Boot: keeps your current session untouched and disables the dGPU automatically "
            "before login on future boots (cleared automatically when you click Hard Enable)."
        ),
        "btn_restart_dm": "Restart Session & Disable",
        "btn_sched_boot": "Disable on Next Boot",
        "btn_cancel": "Cancel",
        "pci_absent": "Absent from PCI bus",
        "kmod_missing": "Missing for kernel {kernel} (driver update/reinstall required)",
        "kmod_loaded": "Loaded ({mods})",
        "kmod_avail": "Available for {kernel} (not loaded)",
        "mux_hybrid": "Hybrid/Optimus (1)",
        "mux_dgpu": "dGPU-only (0)",
        "prime_unknown": "unknown",
        "mux_value": "MUX: {mux} | prime-select: {prime}",
        "auth_cancelled": "Authentication cancelled or pkexec unavailable.",
        "exec_error": "Execution error: {exc}",
        "exit_code_2": (
            "Hardware action completed, but the kernel module for your current kernel must be installed."
        ),
    },
    "fr": {
        "window_title": "ASUS ROG — Hard GPU Switch",
        "header_title": "NVIDIA dGPU — Contrôle Matériel (ACPI/EC)",
        "header_subtitle": (
            "Active ou coupe le GPU NVIDIA au niveau firmware ASUS "
            "(même si coupé sous Windows)."
        ),
        "refresh_btn": "Actualiser",
        "row_power": "Alimentation GPU (dgpu_disable)",
        "row_pci": "Bus PCI NVIDIA",
        "row_kernel": "Module noyau NVIDIA",
        "row_mux": "MUX / prime-select",
        "row_smi": "nvidia-smi",
        "enable_btn": "⚡ HARD ENABLE (Allumer GPU)",
        "disable_btn": "⏻ HARD DISABLE (Couper GPU)",
        "log_placeholder": "Les journaux d'exécution apparaîtront ici...",
        "footer_note": (
            "Sans redémarrer : fonctionne à chaud en mode Hybride (CUDA, nvidia-smi, Render Offload). "
            "Un redémarrage/relog reste requis uniquement pour basculer le MUX ou l'affichage complet du bureau."
        ),
        "power_on": "ALLUMÉ (dgpu_disable = 0)",
        "power_off": "COUPÉ (dgpu_disable = 1)",
        "power_unknown": "Interface ASUS non détectée",
        "boot_sched_tag": " • Coupure au démarrage active",
        "blocked_title": "GPU NVIDIA retenu par la session active",
        "blocked_body": (
            "Votre session graphique (ex. gnome-shell ou des apps Vulkan/EGL) retient /dev/nvidia* ou les nœuds DRM : "
            "le module noyau NVIDIA ne peut pas être déchargé à chaud.\n\n"
            "• Redémarrer la session & Couper (sans reboot) : ferme immédiatement toutes les fenêtres ouvertes "
            "(enregistrez votre travail avant !) et revient à l'écran de connexion avec le dGPU coupé.\n"
            "• Couper au prochain démarrage : laisse votre session intacte et coupe automatiquement le dGPU "
            "avant l'écran de connexion au démarrage (annulé automatiquement via Hard Enable)."
        ),
        "btn_restart_dm": "Redémarrer la session & Couper",
        "btn_sched_boot": "Couper au prochain démarrage",
        "btn_cancel": "Annuler",
        "pci_absent": "Absent du bus PCI",
        "kmod_missing": "Absent pour noyau {kernel} (mise à jour/réinstallation du pilote requise)",
        "kmod_loaded": "Chargé ({mods})",
        "kmod_avail": "Disponible pour {kernel} (non chargé)",
        "mux_hybrid": "Hybride/Optimus (1)",
        "mux_dgpu": "dGPU-only (0)",
        "prime_unknown": "inconnu",
        "mux_value": "MUX : {mux} | prime-select : {prime}",
        "auth_cancelled": "Authentification annulée ou pkexec indisponible.",
        "exec_error": "Erreur d'exécution : {exc}",
        "exit_code_2": (
            "Action matérielle terminée, mais le pilote noyau pour votre noyau actuel doit être installé."
        ),
    },
}


class ActionWorker(QThread):
    """Run privileged gpu_backend action via pkexec without blocking the GUI."""

    log_line = pyqtSignal(str)
    finished_code = pyqtSignal(int)

    def __init__(self, action: str, lang: str) -> None:
        super().__init__()
        self.action = action
        self.lang = normalize_lang(lang)

    def _tr(self, key: str, **kwargs: object) -> str:
        text = UI_STRINGS[self.lang][key]
        return text.format(**kwargs) if kwargs else text

    def run(self) -> None:
        cmd = [
            "pkexec",
            sys.executable,
            "-u",
            str(BACKEND_PATH),
            "--action",
            self.action,
            "--lang",
            self.lang,
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                self.log_line.emit(line.rstrip("\n"))
            code = proc.wait()
            if code in (126, 127):
                self.log_line.emit(self._tr("auth_cancelled"))
            self.finished_code.emit(code)
        except OSError as exc:
            self.log_line.emit(self._tr("exec_error", exc=exc))
            self.finished_code.emit(1)


class StatusRow(QWidget):
    """Key/value status row with color-coded pill."""

    def __init__(self, label_text: str = "") -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)

        self.key_label = QLabel(label_text)
        self.key_label.setStyleSheet("color: #9ca3af; font-size: 13px;")

        self.val_label = QLabel("...")
        self.val_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.val_label.setWordWrap(True)

        layout.addWidget(self.key_label, 1)
        layout.addWidget(self.val_label, 2)

    def set_label(self, text: str) -> None:
        self.key_label.setText(text)

    def set_value(self, text: str, tone: str = "neutral") -> None:
        colors = {
            "ok": "#34d399",
            "warn": "#fbbf24",
            "off": "#f87171",
            "neutral": "#e5e7eb",
        }
        color = colors.get(tone, "#e5e7eb")
        self.val_label.setText(text)
        self.val_label.setStyleSheet(
            f"color: {color}; font-weight: 600; font-size: 13px;"
        )


class MainWindow(QMainWindow):
    """Main window for ASUS ROG Hard GPU Switch."""

    def __init__(self, lang: str | None = None) -> None:
        super().__init__()
        self.lang = normalize_lang(lang)
        self.worker: ActionWorker | None = None
        self.setMinimumSize(640, 530)
        self._build_ui()
        self._apply_language()

    def _tr(self, key: str, **kwargs: object) -> str:
        text = UI_STRINGS[self.lang][key]
        return text.format(**kwargs) if kwargs else text

    def _build_ui(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget#root {
                background-color: #111827;
                color: #f3f4f6;
                font-family: "Ubuntu", "Cantarell", "Sans Serif";
            }
            QFrame#card {
                background-color: #1f2937;
                border: 1px solid #374151;
                border-radius: 10px;
            }
            QPushButton {
                border-radius: 8px;
                padding: 12px 16px;
                font-size: 14px;
                font-weight: 700;
            }
            QPushButton:disabled, QComboBox:disabled {
                opacity: 0.45;
            }
            QComboBox {
                background-color: #374151;
                color: #f9fafb;
                border: 1px solid #4b5563;
                border-radius: 8px;
                padding: 6px 10px;
                font-size: 12px;
                font-weight: 600;
            }
            QComboBox QAbstractItemView {
                background-color: #1f2937;
                color: #f9fafb;
                selection-background-color: #374151;
            }
            QPlainTextEdit {
                background-color: #0b1120;
                color: #d1d5db;
                border: 1px solid #374151;
                border-radius: 8px;
                padding: 8px;
                font-family: "Ubuntu Mono", "Monospace";
                font-size: 12px;
            }
            """
        )

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(18, 18, 18, 18)
        main_layout.setSpacing(14)

        # Header
        header_row = QHBoxLayout()
        title_col = QVBoxLayout()
        self.title_label = QLabel()
        self.title_label.setFont(QFont("Ubuntu", 16, QFont.Weight.Bold))
        self.subtitle_label = QLabel()
        self.subtitle_label.setWordWrap(True)
        self.subtitle_label.setStyleSheet("color: #9ca3af; font-size: 12px;")
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.subtitle_label)

        controls_row = QHBoxLayout()
        controls_row.setSpacing(8)

        self.lang_combo = QComboBox()
        self.lang_combo.addItem("EN", "en")
        self.lang_combo.addItem("FR", "fr")
        idx = self.lang_combo.findData(self.lang)
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)

        self.refresh_btn = QPushButton()
        self.refresh_btn.setStyleSheet(
            "background-color: #374151; color: #f9fafb; padding: 8px 14px; font-size: 12px;"
        )
        self.refresh_btn.clicked.connect(self.refresh_status)

        controls_row.addWidget(self.lang_combo)
        controls_row.addWidget(self.refresh_btn)

        header_row.addLayout(title_col, 1)
        header_row.addLayout(controls_row)
        main_layout.addLayout(header_row)

        # Status card
        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 12, 16, 12)
        card_layout.setSpacing(6)

        self.row_power = StatusRow()
        self.row_pci = StatusRow()
        self.row_kernel = StatusRow()
        self.row_mux = StatusRow()
        self.row_smi = StatusRow()

        for row in (
            self.row_power,
            self.row_pci,
            self.row_kernel,
            self.row_mux,
            self.row_smi,
        ):
            card_layout.addWidget(row)

        main_layout.addWidget(card)

        # Action buttons
        btn_grid = QGridLayout()
        btn_grid.setSpacing(12)

        self.enable_btn = QPushButton()
        self.enable_btn.setStyleSheet(
            "QPushButton { background-color: #059669; color: #ffffff; }"
            "QPushButton:hover { background-color: #10b981; }"
        )
        self.enable_btn.clicked.connect(lambda: self._run_action("enable"))

        self.disable_btn = QPushButton()
        self.disable_btn.setStyleSheet(
            "QPushButton { background-color: #dc2626; color: #ffffff; }"
            "QPushButton:hover { background-color: #ef4444; }"
        )
        self.disable_btn.clicked.connect(lambda: self._run_action("disable"))

        btn_grid.addWidget(self.enable_btn, 0, 0)
        btn_grid.addWidget(self.disable_btn, 0, 1)
        main_layout.addLayout(btn_grid)

        # Log output
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        main_layout.addWidget(self.log_box, 1)

        # Footer note
        self.note_label = QLabel()
        self.note_label.setWordWrap(True)
        self.note_label.setStyleSheet("color: #9ca3af; font-size: 11px;")
        main_layout.addWidget(self.note_label)

    def _on_language_changed(self) -> None:
        selected = self.lang_combo.currentData()
        if isinstance(selected, str) and selected in SUPPORTED_LANGS:
            self.lang = selected
            self._apply_language()

    def _apply_language(self) -> None:
        self.setWindowTitle(self._tr("window_title"))
        self.title_label.setText(self._tr("header_title"))
        self.subtitle_label.setText(self._tr("header_subtitle"))
        self.refresh_btn.setText(self._tr("refresh_btn"))
        self.row_power.set_label(self._tr("row_power"))
        self.row_pci.set_label(self._tr("row_pci"))
        self.row_kernel.set_label(self._tr("row_kernel"))
        self.row_mux.set_label(self._tr("row_mux"))
        self.row_smi.set_label(self._tr("row_smi"))
        self.enable_btn.setText(self._tr("enable_btn"))
        self.disable_btn.setText(self._tr("disable_btn"))
        self.log_box.setPlaceholderText(self._tr("log_placeholder"))
        self.note_label.setText(self._tr("footer_note"))
        self.refresh_status()

    def _append_log(self, text: str) -> None:
        self.log_box.appendPlainText(text)

    def _set_busy(self, busy: bool) -> None:
        self.enable_btn.setDisabled(busy)
        self.disable_btn.setDisabled(busy)
        self.refresh_btn.setDisabled(busy)
        self.lang_combo.setDisabled(busy)

    def refresh_status(self) -> None:
        status: GpuStatus = get_status(lang=self.lang)

        sched_suffix = self._tr("boot_sched_tag") if status.boot_disable_scheduled else ""
        if status.dgpu_disable == "0":
            self.row_power.set_value(self._tr("power_on") + sched_suffix, "ok")
        elif status.dgpu_disable == "1":
            self.row_power.set_value(self._tr("power_off") + sched_suffix, "off")
        else:
            self.row_power.set_value(self._tr("power_unknown") + sched_suffix, "warn")

        if status.pci_names:
            short = status.pci_names[0]
            if len(status.pci_names) > 1:
                short += f" (+{len(status.pci_names) - 1})"
            self.row_pci.set_value(short, "ok")
        else:
            self.row_pci.set_value(self._tr("pci_absent"), "off")

        if not status.nvidia_module_available:
            self.row_kernel.set_value(
                self._tr("kmod_missing", kernel=status.kernel_release),
                "warn",
            )
        elif status.loaded_modules:
            self.row_kernel.set_value(
                self._tr("kmod_loaded", mods=", ".join(status.loaded_modules)), "ok"
            )
        else:
            self.row_kernel.set_value(
                self._tr("kmod_avail", kernel=status.kernel_release), "neutral"
            )

        mux_txt = (
            self._tr("mux_hybrid")
            if status.gpu_mux_mode == "1"
            else (self._tr("mux_dgpu") if status.gpu_mux_mode == "0" else "?")
        )
        prime_txt = status.prime_mode or self._tr("prime_unknown")
        self.row_mux.set_value(
            self._tr("mux_value", mux=mux_txt, prime=prime_txt),
            "warn" if status.gpu_mux_mode == "0" else "neutral",
        )

        if status.nvidia_smi_ok:
            self.row_smi.set_value(status.nvidia_smi_summary, "ok")
        else:
            self.row_smi.set_value(status.nvidia_smi_summary, "off")

    def _run_action(self, action: str) -> None:
        if self.worker and self.worker.isRunning():
            return
        self._set_busy(True)
        labels = {
            "enable": "HARD ENABLE",
            "disable": "HARD DISABLE",
            "schedule-disable": "SCHEDULE BOOT DISABLE",
            "disable-restart-dm": "HARD DISABLE (SESSION RESTART)",
        }
        label = labels.get(action, action.upper())
        self._append_log(f"\n=== {label} ===")

        self.worker = ActionWorker(action, lang=self.lang)
        self.worker.log_line.connect(self._append_log)
        self.worker.finished_code.connect(self._on_action_finished)
        self.worker.start()

    def _prompt_blocked_disable(self) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(self._tr("blocked_title"))
        box.setText(self._tr("blocked_body"))
        restart_btn = box.addButton(
            self._tr("btn_restart_dm"), QMessageBox.ButtonRole.DestructiveRole
        )
        sched_btn = box.addButton(
            self._tr("btn_sched_boot"), QMessageBox.ButtonRole.AcceptRole
        )
        box.addButton(self._tr("btn_cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()

        clicked = box.clickedButton()
        if clicked == restart_btn:
            self._run_action("disable-restart-dm")
        elif clicked == sched_btn:
            self._run_action("schedule-disable")

    def _on_action_finished(self, code: int) -> None:
        self._set_busy(False)
        self.refresh_status()
        if code == 2:
            self._append_log(self._tr("exit_code_2"))
        elif code == EXIT_BLOCKED_BY_PROCS:
            self._prompt_blocked_disable()


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--lang", choices=list(SUPPORTED_LANGS), default=None)
    args, qt_args = parser.parse_known_args(sys.argv[1:])

    app = QApplication([sys.argv[0], *qt_args])
    win = MainWindow(lang=args.lang or detect_default_lang())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
