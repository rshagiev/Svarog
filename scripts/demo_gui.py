#!/usr/bin/env python3
from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts import demo_scenarios  # noqa: E402


class DemoApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Svarog Demo Helper")
        self.geometry("820x520")
        self.resizable(False, False)

        self.demo_dir_var = tk.StringVar(value="demo")
        self._current_keys: list[str] = []
        self._build_layout()
        self.refresh_status()

    def _build_layout(self) -> None:
        container = ttk.Frame(self, padding=16)
        container.pack(fill=tk.BOTH, expand=True)

        path_frame = ttk.Frame(container)
        path_frame.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(path_frame, text="Demo directory:").pack(side=tk.LEFT)
        ttk.Entry(path_frame, textvariable=self.demo_dir_var, width=40).pack(side=tk.LEFT, padx=(8, 8))
        ttk.Button(path_frame, text="Browse…", command=self._choose_dir).pack(side=tk.LEFT)

        list_frame = ttk.Frame(container)
        list_frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(list_frame, text="Scenarios (select one or more):").pack(anchor=tk.W)

        self.listbox = tk.Listbox(list_frame, selectmode=tk.MULTIPLE, height=10, activestyle="dotbox")
        self.listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, pady=(4, 0))

        scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=self.listbox.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.listbox.config(yscrollcommand=scrollbar.set)

        button_frame = ttk.Frame(container)
        button_frame.pack(fill=tk.X, pady=8)
        ttk.Button(button_frame, text="Refresh", command=self.refresh_status).pack(side=tk.LEFT)
        ttk.Button(button_frame, text="Generate Selected", command=self.generate_selected).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="Generate All", command=self.generate_all).pack(side=tk.LEFT, padx=5)
        ttk.Button(button_frame, text="Show cURL", command=self.show_curl).pack(side=tk.LEFT, padx=5)

        log_label = ttk.Label(container, text="Output:")
        log_label.pack(anchor=tk.W)
        self.output = tk.Text(container, height=10, wrap=tk.WORD, state=tk.DISABLED)
        self.output.pack(fill=tk.BOTH, expand=True)

    def _choose_dir(self) -> None:
        from tkinter import filedialog

        selected = filedialog.askdirectory(title="Select demo directory")
        if selected:
            self.demo_dir_var.set(selected)
            self.refresh_status()

    def _demo_dir(self) -> Path:
        return Path(self.demo_dir_var.get()).expanduser()

    def refresh_status(self) -> None:
        self.listbox.delete(0, tk.END)
        self._current_keys: list[str] = []
        base_dir = self._demo_dir()
        for scenario, exists in demo_scenarios.scenario_status(base_dir):
            status = "✓" if exists else "✗"
            label = f"[{status}] {scenario.key} → {scenario.filename} ({scenario.reason_code})"
            self.listbox.insert(tk.END, label)
            self._current_keys.append(scenario.key)
        self._log("Обновлен список сценариев.")

    def _selected_keys(self) -> list[str]:
        selections = self.listbox.curselection()
        return [self._current_keys[idx] for idx in selections]

    def generate_selected(self) -> None:
        keys = self._selected_keys()
        if not keys:
            messagebox.showinfo("Нет выбора", "Выберите хотя бы один сценарий.")
            return
        self._generate(keys)

    def generate_all(self) -> None:
        self._generate(["all"])

    def _generate(self, keys: list[str]) -> None:
        messages = demo_scenarios.generate_files(self._demo_dir(), keys, force=False)
        for msg in messages:
            self._log(msg)
        self.refresh_status()

    def show_curl(self) -> None:
        keys = self._selected_keys()
        if len(keys) != 1:
            messagebox.showinfo("Выбор сценария", "Выберите ровно один сценарий для показа curl.")
            return
        key = keys[0]
        try:
            payload = demo_scenarios.build_curl(
                scenario_key=key,
                base_dir=self._demo_dir(),
                endpoint="http://localhost:8080/ingest",
                tenant="demo",
                source="seed",
            )
        except FileNotFoundError as exc:
            messagebox.showwarning("Файл не найден", str(exc))
            return
        self._log(payload)

    def _log(self, text: str) -> None:
        self.output.configure(state=tk.NORMAL)
        self.output.insert(tk.END, text + "\n")
        self.output.see(tk.END)
        self.output.configure(state=tk.DISABLED)


def main() -> None:
    app = DemoApp()
    app.mainloop()


if __name__ == "__main__":
    main()
