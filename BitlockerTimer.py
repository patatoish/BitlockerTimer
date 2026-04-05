"""
Minimal floating BitLocker progress monitor for Windows (tkinter).
Right-click the bar for Settings and Exit.
"""
from __future__ import annotations

import json
import locale
import re
import subprocess
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Any

CONFIG_NAME = "config.json"
EXAMPLE_CONFIG = "config.example.json"

DEFAULTS: dict[str, Any] = {
    "drive": "C",
    "poll_interval_seconds": 10,
    "always_on_top": True,
    "opacity": 1.0,
    "window_width": 260,
    "window_height": 44,
    "window_x": 10,
    "window_y": 10,
    "language": "en",
    "progress_mode": "inverse",
    "exit_when_complete": False,
}

STRINGS: dict[str, dict[str, str]] = {
    "en": {
        "starting": "Starting…",
        "unavailable": "Status unavailable",
        "complete": "BitLocker: complete",
        "progress": "BitLocker: {pct:.1f}%",
        "settings": "Settings",
        "exit": "Exit",
        "save": "Save",
        "cancel": "Cancel",
        "drive": "Drive letter",
        "interval": "Refresh (seconds)",
        "always_top": "Always on top",
        "opacity": "Opacity",
        "language": "Language",
        "mode": "Progress mode",
        "mode_inverse": "Decrypt / wait (inverse %)",
        "mode_direct": "Encryption (direct %)",
        "exit_done": "Exit when complete",
        "need_admin": "Open PowerShell as admin",
        "bde_failed": "manage-bde error — see console",
    },
    "tr": {
        "starting": "Başlatılıyor…",
        "unavailable": "Durum alınamadı",
        "complete": "BitLocker: tamamlandı",
        "progress": "BitLocker: %{pct:.1f}",
        "settings": "Ayarlar",
        "exit": "Çıkış",
        "save": "Kaydet",
        "cancel": "İptal",
        "drive": "Sürücü harfi",
        "interval": "Yenileme (saniye)",
        "always_top": "Her zaman üstte",
        "opacity": "Opaklık",
        "language": "Dil",
        "mode": "İlerleme modu",
        "mode_inverse": "Şifre çöz / bekle (ters %)",
        "mode_direct": "Şifreleme (doğrudan %)",
        "exit_done": "Bitince çık",
        "need_admin": "PowerShell'ı yönetici açın",
        "bde_failed": "manage-bde hatası",
    },
}

# Localized `manage-bde -status` percentage lines (add more as needed)
PCT_PATTERN = re.compile(
    r"(?:Percentage Encrypted|Percent Encrypted|Şifrelenme yüzdesi|"
    r"Prozent verschlüsselt|Verschlüsselungsgrad|Pourcentage chiffr[ée]|"
    r"Porcentaje cifrado|Percentage versleuteld)\s*:\s*([\d,.]+)\s*%?",
    re.IGNORECASE,
)

# Any line that looks like a labeled percentage (fallback for other languages)
PCT_FALLBACK = re.compile(
    r"(?m)^\s*.+?\s*:\s*([\d,.]+)\s*%",
)


def config_path() -> Path:
    return Path(__file__).resolve().parent / CONFIG_NAME


def load_config() -> dict[str, Any]:
    path = config_path()
    data = dict(DEFAULTS)
    if path.is_file():
        try:
            merged = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(merged, dict):
                data.update(merged)
        except (json.JSONDecodeError, OSError):
            pass
    return data


def save_config(cfg: dict[str, Any]) -> None:
    path = config_path()
    out = {k: cfg[k] for k in DEFAULTS if k in cfg}
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def t(cfg: dict[str, Any], key: str, **fmt: Any) -> str:
    lang = cfg.get("language") or "en"
    if lang not in STRINGS:
        lang = "en"
    s = STRINGS[lang].get(key) or STRINGS["en"].get(key) or key
    return s.format(**fmt) if fmt else s


def _decode_console_output(raw: bytes) -> str:
    """Windows often emits OEM or ANSI code pages, not UTF-8."""
    preferred = locale.getpreferredencoding(False) or ""
    for enc in (
        "utf-8",
        preferred,
        "cp1252",
        "cp850",
        "mbcs",
    ):
        if not enc:
            continue
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _is_access_denied(output: str) -> bool:
    u = output.casefold()
    # Localized CLI tools sometimes keep "ERROR:" in English; body may be localized.
    if any(
        n in u
        for n in (
            "administrative rights",
            "administrator rights",
            "administrative privileges",
            "elevated command",
            "zugriff verweigert",
            "administratorrechten",
            "accès refusé",
            "droits d'administrateur",
        )
    ):
        return True
    if not re.search(r"(?:error|hata|fehler)\s*:", u):
        return False
    return any(
        n in u
        for n in (
            "denied",
            "administrator",
            "administrative",
            "verweigert",
            "refusé",
            "reddedildi",
            "erişim",
            "yönetici",
        )
    )


def run_manage_bde_status(drive: str) -> tuple[str | None, int]:
    """Returns (combined stdout+stderr text, return code). Text is None on spawn/timeout failure."""
    letter = (drive or "C").strip().rstrip(":").upper()[:1] or "C"
    target = f"{letter}:"
    try:
        proc = subprocess.run(
            ["manage-bde", "-status", target],
            capture_output=True,
            timeout=60,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, -1
    raw = (proc.stdout or b"") + b"\n" + (proc.stderr or b"")
    return _decode_console_output(raw), int(proc.returncode)


def parse_bitlocker(output: str | None, progress_mode: str) -> float | None:
    if not output:
        return None
    text = output.casefold()
    # Fully decrypted (EN + TR-style phrases)
    if re.search(r"fully\s+decrypted", output, re.I):
        return 100.0 if progress_mode == "inverse" else 0.0
    if "tamamen" in text and "çözülmüş" in text:
        return 100.0 if progress_mode == "inverse" else 0.0
    # Fully encrypted
    if re.search(r"fully\s+encrypted", output, re.I):
        return 100.0 if progress_mode == "direct" else 0.0
    if "tamamen" in text and "şifrelenmiş" in text:
        return 100.0 if progress_mode == "direct" else 0.0

    m = PCT_PATTERN.search(output)
    if not m:
        # Prefer lines that mention encryption-ish words to avoid picking wrong percentages
        for line in output.splitlines():
            if "%" not in line:
                continue
            if not re.search(
                r"encrypt|şifre|chiffr|cifr|verschlüsselt|versleutel",
                line,
                re.I,
            ):
                continue
            fm = re.search(r"([\d,.]+)\s*%", line)
            if fm:
                m = fm
                break
        else:
            # Last resort: first percentage-like label in output
            fm = PCT_FALLBACK.search(output)
            if not fm:
                return None
            m = fm
    raw = m.group(1).replace(",", ".")
    try:
        encrypted_val = float(raw)
    except ValueError:
        return None
    if progress_mode == "direct":
        return encrypted_val
    return 100.0 - encrypted_val


class BitlockerTimerApp:
    def __init__(self) -> None:
        self.cfg = load_config()
        self._stop = threading.Event()
        self.root = tk.Tk()
        self.root.title("BitLocker")
        self._apply_window_attrs()
        self.bg = "#1e1e1e"
        self.fg = "#e8e8e8"
        self.accent = "#3d9a58"
        self.root.configure(bg=self.bg)
        self.label = tk.Label(
            self.root,
            text=t(self.cfg, "starting"),
            font=("Segoe UI", 10, "bold"),
            fg=self.fg,
            bg=self.bg,
            cursor="hand2",
        )
        self.label.pack(expand=True, fill="both", padx=8, pady=6)
        self.label.bind("<B1-Motion>", self._move_window)
        self.label.bind("<Button-3>", self._context_menu)
        self.root.bind("<Button-3>", self._context_menu)
        self._thread: threading.Thread | None = None
        self._start_poll_thread()

    def _apply_window_attrs(self) -> None:
        w = int(self.cfg.get("window_width") or DEFAULTS["window_width"])
        h = int(self.cfg.get("window_height") or DEFAULTS["window_height"])
        x = int(self.cfg.get("window_x") or DEFAULTS["window_x"])
        y = int(self.cfg.get("window_y") or DEFAULTS["window_y"])
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.attributes("-topmost", bool(self.cfg.get("always_on_top", True)))
        try:
            op = float(self.cfg.get("opacity") or 1.0)
            self.root.attributes("-alpha", max(0.35, min(1.0, op)))
        except (TypeError, ValueError):
            self.root.attributes("-alpha", 1.0)
        self.root.overrideredirect(True)

    def _move_window(self, event: tk.Event) -> None:
        self.root.geometry(f"+{event.x_root}+{event.y_root}")

    def _context_menu(self, event: tk.Event) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=t(self.cfg, "settings"), command=self._open_settings)
        menu.add_command(label=t(self.cfg, "exit"), command=self._quit)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _quit(self) -> None:
        self._stop.set()
        self.root.destroy()

    def _persist_geometry(self) -> None:
        g = self.root.geometry()
        # format: WxH+X+Y
        m = re.match(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", g)
        if m:
            self.cfg["window_width"] = int(m.group(1))
            self.cfg["window_height"] = int(m.group(2))
            self.cfg["window_x"] = int(m.group(3))
            self.cfg["window_y"] = int(m.group(4))

    def _open_settings(self) -> None:
        top = tk.Toplevel(self.root)
        top.title("BitLocker")
        top.configure(bg=self.bg)
        top.attributes("-topmost", True)
        top.resizable(False, False)

        row = 0
        lang_var = tk.StringVar(value=str(self.cfg.get("language", "en")))
        mode_var = tk.StringVar(value=str(self.cfg.get("progress_mode", "inverse")))
        drive_var = tk.StringVar(value=str(self.cfg.get("drive", "C")))
        interval_var = tk.StringVar(value=str(int(self.cfg.get("poll_interval_seconds", 10))))
        top_var = tk.BooleanVar(value=bool(self.cfg.get("always_on_top", True)))
        opacity_var = tk.StringVar(value=str(float(self.cfg.get("opacity", 1.0))))
        exit_done_var = tk.BooleanVar(value=bool(self.cfg.get("exit_when_complete", False)))

        def lbl(text: str) -> tk.Label:
            return tk.Label(top, text=text, fg=self.fg, bg=self.bg, anchor="w")

        lbl(t(self.cfg, "drive")).grid(row=row, column=0, sticky="w", padx=10, pady=(10, 2))
        tk.Entry(top, textvariable=drive_var, width=8).grid(row=row, column=1, sticky="e", padx=10, pady=(10, 2))
        row += 1

        lbl(t(self.cfg, "interval")).grid(row=row, column=0, sticky="w", padx=10, pady=2)
        tk.Spinbox(top, from_=5, to=600, textvariable=interval_var, width=8).grid(
            row=row, column=1, sticky="e", padx=10, pady=2
        )
        row += 1

        lbl(t(self.cfg, "opacity")).grid(row=row, column=0, sticky="w", padx=10, pady=2)
        tk.Spinbox(
            top,
            from_=0.35,
            to=1.0,
            increment=0.05,
            format="%.2f",
            textvariable=opacity_var,
            width=8,
        ).grid(row=row, column=1, sticky="e", padx=10, pady=2)
        row += 1

        tk.Checkbutton(
            top,
            text=t(self.cfg, "always_top"),
            variable=top_var,
            fg=self.fg,
            bg=self.bg,
            selectcolor=self.bg,
            activebackground=self.bg,
            activeforeground=self.fg,
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=10, pady=2)
        row += 1

        tk.Checkbutton(
            top,
            text=t(self.cfg, "exit_done"),
            variable=exit_done_var,
            fg=self.fg,
            bg=self.bg,
            selectcolor=self.bg,
            activebackground=self.bg,
            activeforeground=self.fg,
        ).grid(row=row, column=0, columnspan=2, sticky="w", padx=10, pady=2)
        row += 1

        lbl(t(self.cfg, "language")).grid(row=row, column=0, sticky="w", padx=10, pady=2)
        lang_menu = tk.OptionMenu(top, lang_var, *sorted(STRINGS.keys()))
        lang_menu.configure(bg=self.bg, fg=self.fg, highlightthickness=0)
        lang_menu.grid(row=row, column=1, sticky="e", padx=10, pady=2)
        row += 1

        lbl(t(self.cfg, "mode")).grid(row=row, column=0, sticky="w", padx=10, pady=2)
        mode_frame = tk.Frame(top, bg=self.bg)
        mode_frame.grid(row=row, column=1, sticky="e", padx=10, pady=2)
        tk.Radiobutton(
            mode_frame,
            text=t(self.cfg, "mode_inverse"),
            variable=mode_var,
            value="inverse",
            fg=self.fg,
            bg=self.bg,
            selectcolor=self.bg,
            activebackground=self.bg,
            activeforeground=self.fg,
        ).pack(anchor="e")
        tk.Radiobutton(
            mode_frame,
            text=t(self.cfg, "mode_direct"),
            variable=mode_var,
            value="direct",
            fg=self.fg,
            bg=self.bg,
            selectcolor=self.bg,
            activebackground=self.bg,
            activeforeground=self.fg,
        ).pack(anchor="e")
        row += 1

        btn_row = tk.Frame(top, bg=self.bg)
        btn_row.grid(row=row, column=0, columnspan=2, pady=(8, 10))

        def on_save() -> None:
            self._persist_geometry()
            d = (drive_var.get() or "C").strip().upper()[:1] or "C"
            self.cfg["drive"] = d
            try:
                self.cfg["poll_interval_seconds"] = max(5, min(600, int(float(interval_var.get()))))
            except ValueError:
                self.cfg["poll_interval_seconds"] = 10
            try:
                self.cfg["opacity"] = max(0.35, min(1.0, float(opacity_var.get().replace(",", "."))))
            except ValueError:
                self.cfg["opacity"] = 1.0
            self.cfg["always_on_top"] = top_var.get()
            self.cfg["exit_when_complete"] = exit_done_var.get()
            self.cfg["language"] = lang_var.get() if lang_var.get() in STRINGS else "en"
            self.cfg["progress_mode"] = mode_var.get() if mode_var.get() in ("inverse", "direct") else "inverse"
            save_config(self.cfg)
            self._stop.set()
            if self._thread:
                self._thread.join(timeout=2.0)
            self._stop.clear()
            self._apply_window_attrs()
            self.label.config(fg=self.fg)
            self._start_poll_thread()
            top.destroy()

        tk.Button(btn_row, text=t(self.cfg, "save"), command=on_save, width=10).pack(side="left", padx=4)
        tk.Button(btn_row, text=t(self.cfg, "cancel"), command=top.destroy, width=10).pack(side="left", padx=4)

    def _start_poll_thread(self) -> None:
        self._thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._thread.start()

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            cfg = dict(self.cfg)
            drive = str(cfg.get("drive", "C"))
            mode = str(cfg.get("progress_mode", "inverse"))
            out, code = run_manage_bde_status(drive)
            msg_key: str | None = None
            pct: float | None = None
            if out is None:
                msg_key = "unavailable"
            elif _is_access_denied(out):
                msg_key = "need_admin"
            else:
                pct = parse_bitlocker(out, mode)
                if pct is None:
                    if code != 0 and re.search(r"ERROR\s*:", out, re.I):
                        msg_key = "bde_failed"
                    else:
                        msg_key = "unavailable"

            def ui_update() -> None:
                if msg_key is not None:
                    self.label.config(text=t(cfg, msg_key), fg=self.fg)
                elif pct is None:
                    self.label.config(text=t(cfg, "unavailable"), fg=self.fg)
                elif pct >= 99.95:
                    self.label.config(text=t(cfg, "complete"), fg=self.accent)
                    if cfg.get("exit_when_complete"):
                        self._quit()
                else:
                    self.label.config(text=t(cfg, "progress", pct=pct), fg=self.fg)

            try:
                self.root.after(0, ui_update)
            except tk.TclError:
                break

            try:
                interval = int(cfg.get("poll_interval_seconds", 10))
            except (TypeError, ValueError):
                interval = 10
            interval = max(5, min(600, interval))
            if self._stop.wait(timeout=interval):
                break

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    example = Path(__file__).resolve().parent / EXAMPLE_CONFIG
    if not config_path().is_file() and example.is_file():
        try:
            config_path().write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        except OSError:
            pass
    BitlockerTimerApp().run()


if __name__ == "__main__":
    main()
