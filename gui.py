
"""
Tkinter GUI replacement for the curses TUI.
Same public interface: same constructor args and public methods.
"""

import re
import threading
import tkinter as tk
from tkinter import ttk, font as tkfont
from collections import deque
from typing import Callable, Dict, Tuple, Optional, List


class GUI:
    def __init__(
        self,
        run_step: Callable[[str], Tuple[str, Dict[str, str]]],
        on_exit: Optional[Callable[[], None]] = None,
        read_qr: Optional[Callable[[], List[str]]] = None,
        title: Optional[str] = None,
        extend_timeout: Optional[Callable[[], None]] = None,
        decrease_timeout: Optional[Callable[[], None]] = None,
        max_logs: int = 500,
    ):
        self.run_step = run_step
        self.on_exit = on_exit
        self.read_qr = read_qr
        self.title = title
        self.extend_timeout = extend_timeout
        self.decrease_timeout = decrease_timeout
        self.logs = deque(maxlen=max_logs)

        # main panel state
        self.selected = 0
        self.message = "Loading…"
        self.options: Dict[str, str] = {}
        self.keys: list[str] = []
        self.values: list[str] = []

        # QR / third panel state (only used when read_qr is provided)
        self.qr_items: list[str] = []          # accumulated results – never auto-cleared
        self.qr_selected = 0                   # 0 = "Read from screen", 1.. = qr_items
        self.focus = "main"                    # "main" | "qr"

        self.input_buffer = ""
        self.input_mode = False

        # Holds the PIN/password for the duration of the next run_step only
        self._sensitive: Optional[str] = None

        # Spinner / background step state
        self._busy = False
        self._step_result: Optional[Tuple[str, Dict[str, str]]] = None
        self._step_error: Optional[Exception] = None
        self._was_sensitive_step = False
        self._is_first_step = True          # used to detect the init step
        self.enable_logs = True

        # Tkinter widgets (created in run)
        self.root: Optional[tk.Tk] = None
        self._msg_label: Optional[tk.Label] = None
        self._options_list: Optional[tk.Listbox] = None
        self._qr_list: Optional[tk.Listbox] = None
        self._log_text: Optional[tk.Text] = None
        self._status_var: Optional[tk.StringVar] = None
        self._input_entry: Optional[tk.Entry] = None
        self._input_frame: Optional[tk.Frame] = None
        self._main_frame: Optional[tk.Frame] = None
        self._qr_frame: Optional[tk.Frame] = None
        self._progress: Optional[ttk.Progressbar] = None
        self._paned: Optional[tk.PanedWindow] = None

    # ------------------------------------------------------------------
    def disable_logging(self) -> None:
        self.log("Logging disabled")
        self.enable_logs = False

    def enable_logging(self) -> None:
        self.enable_logs = True
        self.log("Logging enabled")

    def log(self, msg: str) -> None:
        """Append a debug line. Sensitive values are replaced with asterisks."""
        if not self.enable_logs:
            return
        if self._sensitive:
            msg = msg.replace(self._sensitive, "*" * len(self._sensitive))
        self.logs.append(str(msg))
        if self._log_text is not None:
            try:
                self._log_text.configure(state="normal")
                self._log_text.insert(tk.END, str(msg) + "\n")
                self._log_text.see(tk.END)
                self._log_text.configure(state="disabled")
            except tk.TclError:
                pass

    def run(self) -> None:
        self.root = tk.Tk()
        self.root.title(self.title or "GUI")
        self.root.geometry("1100x650")
        self.root.minsize(700, 400)
        self.root.protocol("WM_DELETE_WINDOW", self._quit)

        # Colours / fonts
        bg = "#1e1e2e"
        fg = "#cdd6f4"
        accent = "#89b4fa"
        select_bg = "#313244"
        log_fg = "#a6e3a1"
        title_fg = "#cba6f7"
        border = "#45475a"

        self.root.configure(bg=bg)
        default_font = tkfont.nametofont("TkDefaultFont")
        default_font.configure(size=10)
        mono = tkfont.Font(family="Consolas", size=10)

        # Dark-mode ttk styles (progress bar, scrollbar)
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Dark.Horizontal.TProgressbar",
            troughcolor="#313244",
            background=accent,
            bordercolor="#313244",
            lightcolor=accent,
            darkcolor=accent,
            thickness=8,
        )
        style.configure(
            "Vertical.TScrollbar",
            background="#313244",
            troughcolor="#181825",
            bordercolor="#313244",
            arrowcolor=fg,
            relief="flat",
        )
        style.map(
            "Vertical.TScrollbar",
            background=[("active", "#45475a"), ("pressed", accent)],
        )

        # ---- layout ----
        outer = tk.Frame(self.root, bg=bg)
        outer.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        # Optional title
        if self.title:
            title_lbl = tk.Label(
                outer,
                text=f"✦  {self.title}",
                bg=bg,
                fg=title_fg,
                font=("Segoe UI", 12, "bold"),
                anchor="w",
            )
            title_lbl.pack(fill=tk.X, pady=(0, 4))

        # Main horizontal split: left panels | logs  (logs start narrower)
        self._paned = tk.PanedWindow(
            outer, orient=tk.HORIZONTAL, bg=border, sashwidth=5, sashrelief=tk.RAISED
        )
        self._paned.pack(fill=tk.BOTH, expand=True)

        left = tk.Frame(self._paned, bg=bg)
        right = tk.Frame(self._paned, bg=bg)
        # Give left side more weight so logs stay narrower by default
        self._paned.add(left, minsize=420, stretch="always", width=720)
        self._paned.add(right, minsize=200, stretch="never", width=280)

        # ---- Left: Main panel ----
        self._main_frame = tk.LabelFrame(
            left,
            text=" Main ",
            bg=bg,
            fg=accent,
            font=("Segoe UI", 10, "bold"),
            labelanchor="nw",
            bd=1,
            relief=tk.GROOVE,
        )
        self._main_frame.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)

        self._msg_label = tk.Label(
            self._main_frame,
            text=self.message,
            bg=bg,
            fg=fg,
            font=("Segoe UI", 10),
            wraplength=500,
            justify=tk.LEFT,
            anchor="nw",
        )
        self._msg_label.pack(fill=tk.X, padx=8, pady=(6, 4))

        self._options_list = tk.Listbox(
            self._main_frame,
            bg="#181825",
            fg=fg,
            selectbackground=select_bg,
            selectforeground=accent,
            activestyle="none",
            font=("Segoe UI", 10),
            highlightthickness=0,
            bd=0,
            exportselection=False,
        )
        self._options_list.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 6))
        self._options_list.bind("<<ListboxSelect>>", self._on_main_select)
        self._options_list.bind("<Double-Button-1>", lambda e: self._activate_main())
        self._options_list.bind("<Return>", lambda e: self._activate_main())
        # Instance bindings run before Listbox class bindings; "break" prevents
        # the default Up/Down handler from also moving the selection (double-step).
        self._options_list.bind("<Up>", self._on_key_up)
        self._options_list.bind("<Down>", self._on_key_down)

        # ---- Left: QR panel (optional) ----
        if self.read_qr is not None:
            self._qr_frame = tk.LabelFrame(
                left,
                text=" QR / Screen ",
                bg=bg,
                fg=accent,
                font=("Segoe UI", 10, "bold"),
                labelanchor="nw",
                bd=1,
                relief=tk.GROOVE,
            )
            self._qr_frame.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)

            self._qr_list = tk.Listbox(
                self._qr_frame,
                bg="#181825",
                fg=fg,
                selectbackground="#1e3a2f",
                selectforeground="#a6e3a1",
                activestyle="none",
                font=("Segoe UI", 10),
                highlightthickness=0,
                bd=0,
                exportselection=False,
            )
            self._qr_list.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
            self._qr_list.bind("<<ListboxSelect>>", self._on_qr_select)
            self._qr_list.bind("<Double-Button-1>", lambda e: self._activate_qr())
            self._qr_list.bind("<Return>", lambda e: self._activate_qr())
            self._qr_list.bind("<Up>", self._on_key_up)
            self._qr_list.bind("<Down>", self._on_key_down)
            self._refresh_qr_list()

        # ---- Right: Logs ----
        log_frame = tk.LabelFrame(
            right,
            text=" Logs ",
            bg=bg,
            fg=accent,
            font=("Segoe UI", 10, "bold"),
            labelanchor="nw",
            bd=1,
            relief=tk.GROOVE,
        )
        log_frame.pack(fill=tk.BOTH, expand=True, padx=2, pady=2)

        self._log_text = tk.Text(
            log_frame,
            bg="#11111b",
            fg=log_fg,
            font=mono,
            wrap=tk.WORD,
            state="disabled",
            highlightthickness=0,
            bd=0,
            padx=6,
            pady=4,
            width=32,           # keep logs pane reasonably narrow
        )
        scroll = ttk.Scrollbar(log_frame, orient=tk.VERTICAL, command=self._log_text.yview)
        self._log_text.configure(yscrollcommand=scroll.set)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._log_text.pack(fill=tk.BOTH, expand=True)

        # ---- Bottom bar ----
        bottom = tk.Frame(outer, bg=bg)
        bottom.pack(fill=tk.X, pady=(6, 0))

        # Status row: optional progress bar + help / busy text
        self._status_row = tk.Frame(bottom, bg="#313244")
        self._status_row.pack(fill=tk.X)

        self._progress = ttk.Progressbar(
            self._status_row,
            mode="indeterminate",
            length=120,
            style="Dark.Horizontal.TProgressbar",
        )
        # not packed until busy

        self._status_var = tk.StringVar(value=self._help_text())
        self._status_lbl = tk.Label(
            self._status_row,
            textvariable=self._status_var,
            bg="#313244",
            fg=fg,
            font=("Segoe UI", 9),
            anchor="w",
            padx=8,
            pady=4,
        )
        self._status_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Hidden input entry (shown when input_mode)
        self._input_frame = tk.Frame(bottom, bg=bg)
        self._input_label = tk.Label(
            self._input_frame, text="Input:", bg=bg, fg="#f9e2af",
            font=("Segoe UI", 10, "bold")
        )
        self._input_label.pack(side=tk.LEFT, padx=(0, 4))
        self._input_entry = tk.Entry(
            self._input_frame,
            bg="#181825",
            fg=fg,
            insertbackground=fg,
            font=("Segoe UI", 11),
            relief=tk.FLAT,
            highlightthickness=1,
            highlightcolor=accent,
            highlightbackground=border,
        )
        self._input_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._input_entry.bind("<Return>", self._on_input_submit)
        self._input_entry.bind("<Escape>", self._on_input_cancel)

        # ---- key bindings ----
        # bind_all so Ctrl+Q works even when a Listbox/Entry has focus
        self.root.bind_all("<Control-q>", self._on_ctrl_q)
        self.root.bind_all("<Control-Q>", self._on_ctrl_q)
        self.root.bind("<Up>", self._on_key_up)
        self.root.bind("<Down>", self._on_key_down)
        self.root.bind("<Tab>", self._on_tab)
        self.root.bind("<Shift-Tab>", self._on_tab)
        self.root.bind("<Left>", self._on_tab)
        self.root.bind("<Right>", self._on_tab)
        self.root.bind("<Return>", self._on_enter)
        self.root.bind("<Key>", self._on_any_key)

        # Focus main list
        self._options_list.focus_set()
        self._update_focus_visual()

        # Ensure sash starts with logs narrower (after widgets exist)
        self.root.update_idletasks()
        try:
            total = self._paned.winfo_width()
            if total > 100:
                # leave ~26 % for logs
                self._paned.sash_place(0, int(total * 0.74), 0)
        except tk.TclError:
            pass

        # Start first step after UI is up
        self.root.after(50, lambda: self._start_step("init"))
        self.root.mainloop()

    # ------------------------------------------------------------------
    def _help_text(self) -> str:
        if self.read_qr is not None:
            return (
                " ↑↓ / click navigate   Tab focus   Enter / double-click select   "
                "type free-input   Ctrl+Q quit "
            )
        return (
            " ↑↓ / click navigate   Enter / double-click select   "
            "type free-input   Ctrl+Q quit "
        )

    def _on_ctrl_q(self, event=None):
        self._quit()
        return "break"

    def _quit(self) -> None:
        self.log("Quit requested")
        if self.on_exit is not None:
            try:
                self.on_exit()
            except Exception as e:
                try:
                    self.log(f"on_exit error: {e}")
                except Exception:
                    pass
        # Unbind so a second Ctrl+Q during teardown doesn't re-enter
        if self.root is not None:
            try:
                self.root.unbind_all("<Control-q>")
                self.root.unbind_all("<Control-Q>")
            except tk.TclError:
                pass
            try:
                self.root.destroy()
            except tk.TclError:
                pass
        raise SystemExit

    # ------------------------------------------------------------------
    def _start_step(self, cmd: str) -> None:
        """Launch run_step in a background thread and show a spinner."""
        if self._busy:
            return
        self._busy = True
        self._step_result = None
        self._step_error = None
        self._was_sensitive_step = bool(self._sensitive)

        if self._was_sensitive_step and self.extend_timeout is not None:
            try:
                self.extend_timeout()
                self.log("extend_timeout() called")
            except Exception as e:
                self.log(f"extend_timeout error: {e}")

        self.log(f"→ run_step({cmd!r})")
        self._set_busy_ui(True)

        def worker():
            try:
                result = self.run_step(cmd)
                self._step_result = result
            except SystemExit:
                self._step_error = SystemExit()
            except Exception as e:
                self._step_error = e
            # Schedule finish on main thread
            if self.root is not None:
                try:
                    self.root.after(0, self._finish_step)
                except tk.TclError:
                    pass

        t = threading.Thread(target=worker, daemon=True)
        t.start()

    def _finish_step(self) -> None:
        """Called on the main thread once the background step completes."""
        self._busy = False

        if isinstance(self._step_error, SystemExit):
            self._quit()
            return
        elif self._step_error is not None:
            self.message = f"Error: {self._step_error}"
            self.options = {"retry": "Retry"}
            self.log(f"EXCEPTION: {self._step_error}")
        else:
            self.message, self.options = self._step_result  # type: ignore

        self.keys = list(self.options.keys())
        self.values = list(self.options.values())
        self.selected = 0
        self.input_buffer = ""
        self.input_mode = False
        self._sensitive = None
        self._step_result = None
        self._step_error = None

        should_decrease = False
        if self._is_first_step:
            should_decrease = True
            self._is_first_step = False
        elif self._was_sensitive_step:
            should_decrease = True

        if should_decrease and self.decrease_timeout is not None:
            try:
                self.decrease_timeout()
                self.log("decrease_timeout() called")
            except Exception as e:
                self.log(f"decrease_timeout error: {e}")

        self._was_sensitive_step = False
        self._set_busy_ui(False)
        self._refresh_main_panel()
        self._hide_input()

    def _set_busy_ui(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        if self._options_list is not None:
            self._options_list.configure(state=state)
        if self._qr_list is not None:
            self._qr_list.configure(state=state)

        if self._progress is None or self._status_var is None:
            return

        if busy:
            # show indeterminate progress bar on the left of the status row
            self._progress.pack(side=tk.LEFT, padx=(8, 4), pady=4, before=self._status_lbl)
            self._status_var.set("Working…  (Ctrl+Q to quit)")
            try:
                self._progress.start(12)
            except tk.TclError:
                pass
        else:
            try:
                self._progress.stop()
            except tk.TclError:
                pass
            self._progress.pack_forget()
            self._status_var.set(self._help_text())

    # ------------------------------------------------------------------
    def _should_mask_input(self) -> bool:
        return bool(re.search(r"\b(pin|password)\b", self.message, re.IGNORECASE))

    # ------------------------------------------------------------------
    def _refresh_main_panel(self) -> None:
        if self._msg_label is None or self._options_list is None:
            return
        self._msg_label.configure(text=self.message)
        # update wraplength based on current width
        try:
            w = self._main_frame.winfo_width()
            if w > 50:
                self._msg_label.configure(wraplength=max(200, w - 40))
        except tk.TclError:
            pass
        self._options_list.delete(0, tk.END)
        for val in self.values:
            self._options_list.insert(tk.END, f"  {val}")
        if self.values:
            self.selected = max(0, min(self.selected, len(self.values) - 1))
            self._options_list.selection_clear(0, tk.END)
            self._options_list.selection_set(self.selected)
            self._options_list.activate(self.selected)
            self._options_list.see(self.selected)
        self._update_focus_visual()

    def _refresh_qr_list(self) -> None:
        if self._qr_list is None:
            return
        self._qr_list.delete(0, tk.END)
        items = ["Read from screen"] + self.qr_items
        for text in items:
            self._qr_list.insert(tk.END, f"  {text}")
        total = len(items)
        if total:
            self.qr_selected = max(0, min(self.qr_selected, total - 1))
            self._qr_list.selection_clear(0, tk.END)
            self._qr_list.selection_set(self.qr_selected)
            self._qr_list.activate(self.qr_selected)
            self._qr_list.see(self.qr_selected)

    def _update_focus_visual(self) -> None:
        if self._main_frame is not None:
            self._main_frame.configure(
                text=" Main [FOCUSED] " if (self.focus == "main" and self.read_qr) else " Main "
            )
        if self._qr_frame is not None:
            self._qr_frame.configure(
                text=" QR / Screen [FOCUSED] " if self.focus == "qr" else " QR / Screen "
            )

    # ------------------------------------------------------------------
    def _on_main_select(self, event=None) -> None:
        if self._options_list is None or self._busy:
            return
        sel = self._options_list.curselection()
        if sel:
            self.selected = sel[0]
            self.focus = "main"
            self._update_focus_visual()

    def _on_qr_select(self, event=None) -> None:
        if self._qr_list is None or self._busy:
            return
        sel = self._qr_list.curselection()
        if sel:
            self.qr_selected = sel[0]
            self.focus = "qr"
            self._update_focus_visual()

    def _activate_main(self) -> None:
        if self._busy or not self.keys:
            return
        chosen = self.keys[self.selected]
        self._start_step(chosen)

    def _activate_qr(self) -> None:
        if self._busy or self.read_qr is None:
            return
        if self.qr_selected == 0:
            self.log("Calling read_qr()…")
            try:
                results = self.read_qr() or []
                self.qr_items.extend(results)
                self.log(f"read_qr returned {len(results)} item(s)")
                self._refresh_qr_list()
            except Exception as e:
                self.log(f"read_qr error: {e}")
        else:
            text = self.qr_items[self.qr_selected - 1]
            self._start_step(text)

    # ------------------------------------------------------------------
    def _on_key_up(self, event=None):
        if self._busy or self.input_mode:
            return "break"
        if self.focus == "main" and self.values:
            self.selected = (self.selected - 1) % len(self.values)
            self._options_list.selection_clear(0, tk.END)
            self._options_list.selection_set(self.selected)
            self._options_list.activate(self.selected)
            self._options_list.see(self.selected)
        elif self.focus == "qr" and self._qr_list is not None:
            total = 1 + len(self.qr_items)
            if total:
                self.qr_selected = (self.qr_selected - 1) % total
                self._qr_list.selection_clear(0, tk.END)
                self._qr_list.selection_set(self.qr_selected)
                self._qr_list.activate(self.qr_selected)
                self._qr_list.see(self.qr_selected)
        return "break"

    def _on_key_down(self, event=None):
        if self._busy or self.input_mode:
            return "break"
        if self.focus == "main" and self.values:
            self.selected = (self.selected + 1) % len(self.values)
            self._options_list.selection_clear(0, tk.END)
            self._options_list.selection_set(self.selected)
            self._options_list.activate(self.selected)
            self._options_list.see(self.selected)
        elif self.focus == "qr" and self._qr_list is not None:
            total = 1 + len(self.qr_items)
            if total:
                self.qr_selected = (self.qr_selected + 1) % total
                self._qr_list.selection_clear(0, tk.END)
                self._qr_list.selection_set(self.qr_selected)
                self._qr_list.activate(self.qr_selected)
                self._qr_list.see(self.qr_selected)
        return "break"

    def _on_tab(self, event=None):
        if self.read_qr is None or self._busy or self.input_mode:
            return "break"
        self.focus = "qr" if self.focus == "main" else "main"
        self._update_focus_visual()
        if self.focus == "main":
            self._options_list.focus_set()
        else:
            self._qr_list.focus_set()
        return "break"

    def _on_enter(self, event=None):
        if self._busy or self.input_mode:
            return
        if self.focus == "main":
            self._activate_main()
        else:
            self._activate_qr()
        return "break"

    def _on_any_key(self, event):
        if self._busy or self.input_mode:
            return
        # Ignore modifier-only / navigation keys
        if event.keysym in (
            "Up", "Down", "Left", "Right", "Tab", "Return", "Escape",
            "Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R",
            "Caps_Lock", "Num_Lock", "Scroll_Lock",
        ):
            return
        if event.state & 0x4:  # Control held
            return
        char = event.char
        if char and 32 <= ord(char) <= 126:
            self._show_input(char)
            return "break"

    def _show_input(self, initial: str = "") -> None:
        self.input_mode = True
        self.input_buffer = initial
        if self._input_frame is not None and self._input_entry is not None:
            self._input_frame.pack(fill=tk.X, pady=(4, 0))
            self._input_entry.delete(0, tk.END)
            if self._should_mask_input():
                self._input_entry.configure(show="*")
            else:
                self._input_entry.configure(show="")
            self._input_entry.insert(0, initial)
            self._input_entry.focus_set()
            self._input_entry.icursor(tk.END)
        if self._status_var is not None:
            self._status_var.set(" Type and press Enter to submit, Escape to cancel ")

    def _hide_input(self) -> None:
        self.input_mode = False
        self.input_buffer = ""
        if self._input_frame is not None:
            self._input_frame.pack_forget()
        if self._options_list is not None and self.focus == "main":
            self._options_list.focus_set()
        elif self._qr_list is not None and self.focus == "qr":
            self._qr_list.focus_set()

    def _on_input_submit(self, event=None):
        if not self.input_mode or self._input_entry is None:
            return
        text = self._input_entry.get().strip()
        self._hide_input()
        if text:
            if self._should_mask_input():
                self._sensitive = text
            self._start_step(text)
        return "break"

    def _on_input_cancel(self, event=None):
        self._hide_input()
        return "break"