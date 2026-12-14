"""Dialog simplu pentru alegerea unui grup dintr-o listă."""

import tkinter as tk
from tkinter import ttk


class GroupChoiceDialog(tk.Toplevel):
    """Listă din care se alege un grup; result este identificatorul ales."""

    def __init__(
            self,
            parent: tk.Misc,
            title: str,
            prompt: str,
            choices: list[tuple[str, str]],
            action_text: str,
    ) -> None:
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.result: str | None = None
        self._identifiers: list[str] = []

        ttk.Label(
            self, text=prompt, wraplength=520, justify="left",
        ).pack(anchor="w", padx=12, pady=(12, 6))

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=12)
        scrollbar = ttk.Scrollbar(frame, orient="vertical")
        scrollbar.pack(side="right", fill="y")

        height = len(choices)
        if height < 3:
            height = 3
        if height > 12:
            height = 12

        self.listbox = tk.Listbox(
            frame,
            height=height,
            width=70,
            exportselection=False,
            activestyle="none",
            yscrollcommand=scrollbar.set,
        )
        scrollbar.configure(command=self.listbox.yview)
        self.listbox.pack(side="left", fill="both", expand=True)

        for identifier, text in choices:
            self._identifiers.append(identifier)
            self.listbox.insert("end", text)
        if choices:
            self.listbox.selection_set(0)

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", padx=12, pady=12)
        self.cancel_button = ttk.Button(
            buttons, text="Renunță", command=self.destroy,
        )
        self.cancel_button.pack(side="right")
        self.ok_button = ttk.Button(
            buttons, text=action_text, command=self._accept,
        )
        self.ok_button.pack(side="right", padx=(0, 8))

        self.listbox.bind("<Double-Button-1>", lambda _event: self._accept())
        self.bind("<Return>", lambda _event: self._accept())
        self.bind("<Escape>", lambda _event: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)

    def _accept(self) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return

        self.result = self._identifiers[selection[0]]
        self.destroy()


def ask_target_group(
        parent: tk.Misc,
        title: str,
        prompt: str,
        choices: list[tuple[str, str]],
        action_text: str,
) -> str | None:
    """Arată dialogul și întoarce identificatorul ales, sau None."""
    dialog = GroupChoiceDialog(parent, title, prompt, choices, action_text)
    dialog.wait_visibility()
    dialog.grab_set()
    parent.wait_window(dialog)
    return dialog.result