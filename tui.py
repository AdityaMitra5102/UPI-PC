"""
Proper arrow-key navigable TUI using curses (works on Windows with windows-curses).

Install on Windows:
    pip install windows-curses
"""

import curses
import re
import threading
import time
from collections import deque
from typing import Callable, Dict, Tuple, Optional, List


class TUI:
    # Accept regular Enter, KEY_ENTER and the code often sent by the numpad Enter on Windows
    ENTER_KEYS = (curses.KEY_ENTER, 10, 13, 459)
    SPINNER = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
    # Ctrl+Q
    QUIT_KEY = 17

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
        self._stdscr: Optional["curses._CursesWindow"] = None

        # Holds the PIN/password for the duration of the next run_step only
        self._sensitive: Optional[str] = None

        # Spinner / background step state
        self._busy = False
        self._spinner_idx = 0
        self._step_result: Optional[Tuple[str, Dict[str, str]]] = None
        self._step_error: Optional[Exception] = None
        self._was_sensitive_step = False
        self._is_first_step = True          # used to detect the init step
        self.enable_logs = True

    def disable_logging(self) -> None:
        self.log("Logging disabled")
        self.enable_logs = False

    def enable_logging(self) -> None:
        self.enable_logs = True
        self.log("Logging enabled")

    def log(self, msg: str) -> None:
        """Append a debug line. The log panel is refreshed immediately
        even if run_step is still running.
        If a sensitive value is active, it is replaced with asterisks.
        """
        if not self.enable_logs:
            return
        if self._sensitive:
            msg = msg.replace(self._sensitive, "*" * len(self._sensitive))
        self.logs.append(str(msg))
        if self._stdscr is not None:
            try:
                self._draw_logs_only(self._stdscr)
            except Exception:
                pass

    def run(self) -> None:
        curses.wrapper(self._main)

    # ------------------------------------------------------------------
    def _quit(self) -> None:
        """Graceful shutdown: call on_exit (if provided) then exit."""
        self.log("Quit requested")
        if self.on_exit is not None:
            try:
                self.on_exit()
            except Exception as e:
                try:
                    self.log(f"on_exit error: {e}")
                except Exception:
                    pass
        raise SystemExit

    # ------------------------------------------------------------------
    def _main(self, stdscr: "curses._CursesWindow") -> None:
        self._stdscr = stdscr
        curses.curs_set(0)
        stdscr.nodelay(False)
        stdscr.keypad(True)
        curses.use_default_colors()

        curses.init_pair(1, curses.COLOR_BLACK, curses.COLOR_CYAN)   # selected
        curses.init_pair(2, curses.COLOR_WHITE, curses.COLOR_BLUE)   # borders
        curses.init_pair(3, curses.COLOR_GREEN, -1)                  # logs
        curses.init_pair(4, curses.COLOR_YELLOW, -1)                 # input
        curses.init_pair(5, curses.COLOR_BLACK, curses.COLOR_GREEN)  # QR selected
        curses.init_pair(6, curses.COLOR_MAGENTA, -1)                # title
        curses.init_pair(7, curses.COLOR_CYAN, -1)                   # spinner

        # Show UI immediately, then run init
        self._draw(stdscr)
        stdscr.refresh()
        self._start_step("init")

        while True:
            if self._busy:
                # Animate spinner while the step is running
                self._spinner_idx = (self._spinner_idx + 1) % len(self.SPINNER)
                self._draw(stdscr)
                # Non-blocking check so the spinner keeps moving
                stdscr.nodelay(True)
                key = stdscr.getch()
                stdscr.nodelay(False)
                if key == self.QUIT_KEY:
                    self._quit()
                # Check whether the worker finished
                if self._step_result is not None or self._step_error is not None:
                    self._finish_step()
                time.sleep(0.08)
                continue

            self._draw(stdscr)
            key = stdscr.getch()

            if self.input_mode:
                self._handle_input_mode(key)
            else:
                self._handle_nav_mode(key)

    # ------------------------------------------------------------------
    def _start_step(self, cmd: str) -> None:
        """Launch run_step in a background thread and show a spinner."""
        self._busy = True
        self._step_result = None
        self._step_error = None
        self._was_sensitive_step = bool(self._sensitive)

        # Extend timeout just before a PIN/password step
        if self._was_sensitive_step and self.extend_timeout is not None:
            try:
                self.extend_timeout()
                self.log("extend_timeout() called")
            except Exception as e:
                self.log(f"extend_timeout error: {e}")

        self.log(f"→ run_step({cmd!r})")

        def worker():
            try:
                result = self.run_step(cmd)
                self._step_result = result
            except SystemExit:
                self._step_error = SystemExit()
            except Exception as e:
                self._step_error = e

        t = threading.Thread(target=worker, daemon=True)
        t.start()

    def _finish_step(self) -> None:
        """Called on the main thread once the background step completes."""
        self._busy = False
        if isinstance(self._step_error, SystemExit):
            self._quit()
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

        # decrease_timeout after init, and after any PIN/password step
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

    # ------------------------------------------------------------------
    def _should_mask_input(self) -> bool:
        """True only when the whole words 'pin' or 'password' appear
        (bounded by spaces / punctuation), not as substrings of other words."""
        return bool(re.search(r"\b(pin|password)\b", self.message, re.IGNORECASE))

    # ------------------------------------------------------------------
    def _handle_nav_mode(self, key: int) -> None:
        # Tab / Shift-Tab or Left/Right to switch focus (only when QR panel exists)
        if self.read_qr is not None and key in (9, curses.KEY_BTAB, curses.KEY_LEFT, curses.KEY_RIGHT):
            self.focus = "qr" if self.focus == "main" else "main"
            return

        if self.focus == "main":
            self._nav_main(key)
        else:
            self._nav_qr(key)

    def _nav_main(self, key: int) -> None:
        if key in (curses.KEY_UP, ord('k')):
            if self.values:
                self.selected = (self.selected - 1) % len(self.values)
        elif key in (curses.KEY_DOWN, ord('j')):
            if self.values:
                self.selected = (self.selected + 1) % len(self.values)
        elif key in self.ENTER_KEYS:
            if self.keys:
                chosen = self.keys[self.selected]
                self._start_step(chosen)
        elif key == 27:
            pass
        elif key == self.QUIT_KEY:
            self._quit()
        else:
            if 32 <= key <= 126:
                self.input_mode = True
                self.input_buffer = chr(key)
                curses.curs_set(1)

    def _nav_qr(self, key: int) -> None:
        total = 1 + len(self.qr_items)   # 0 = "Read from screen"
        if key in (curses.KEY_UP, ord('k')):
            if total:
                self.qr_selected = (self.qr_selected - 1) % total
        elif key in (curses.KEY_DOWN, ord('j')):
            if total:
                self.qr_selected = (self.qr_selected + 1) % total
        elif key in self.ENTER_KEYS:
            if self.qr_selected == 0:
                # Read from screen
                self.log("Calling read_qr()…")
                try:
                    results = self.read_qr() or []
                    self.qr_items.extend(results)
                    self.log(f"read_qr returned {len(results)} item(s)")
                except Exception as e:
                    self.log(f"read_qr error: {e}")
            else:
                # Use the selected string as run_step argument
                text = self.qr_items[self.qr_selected - 1]
                self._start_step(text)
        elif key == 27:
            pass
        elif key == self.QUIT_KEY:
            self._quit()
        else:
            if 32 <= key <= 126:
                self.input_mode = True
                self.input_buffer = chr(key)
                curses.curs_set(1)

    def _handle_input_mode(self, key: int) -> None:
        if key in self.ENTER_KEYS:
            text = self.input_buffer.strip()
            self.input_mode = False
            curses.curs_set(0)
            if text:
                # If this was a PIN/password step, remember it for log masking
                if self._should_mask_input():
                    self._sensitive = text
                self._start_step(text)
        elif key == 27:
            self.input_mode = False
            self.input_buffer = ""
            curses.curs_set(0)
        elif key == self.QUIT_KEY:
            self._quit()
        elif key in (curses.KEY_BACKSPACE, 8, 127):
            self.input_buffer = self.input_buffer[:-1]
        elif 32 <= key <= 126:
            self.input_buffer += chr(key)

    # ------------------------------------------------------------------
    def _title_height(self, width: int) -> int:
        """How many rows the title will occupy (0 if no title)."""
        if not self.title:
            return 0
        lines = self._wrap(self.title, width - 4)
        return min(len(lines), 4) + 1          # +1 for a blank separator line

    def _draw_title(self, stdscr, width: int) -> int:
        """Draw the optional title at the very top. Returns the y offset
        where the rest of the UI should start."""
        if not self.title:
            return 0

        lines = self._wrap(self.title, width - 4)[:4]
        for i, line in enumerate(lines):
            try:
                # ✦ symbol to mark it as the title
                stdscr.addstr(i, 1, f"✦ {line}"[: width - 2],
                              curses.color_pair(6) | curses.A_BOLD)
            except curses.error:
                pass
        # separator line
        try:
            stdscr.hline(len(lines), 0, curses.ACS_HLINE, width)
        except curses.error:
            pass
        return len(lines) + 1

    # ------------------------------------------------------------------
    def _get_wrapped_logs(self, width: int, max_lines: int) -> List[str]:
        if width < 8:
            return []
        wrapped: List[str] = []
        for entry in self.logs:
            lines = self._wrap(entry, width)
            wrapped.extend(lines)
        return wrapped[-max_lines:] if wrapped else []

    def _draw_logs_only(self, stdscr: "curses._CursesWindow") -> None:
        h, w = stdscr.getmaxyx()
        title_h = self._title_height(w)
        split = max(40, int(w * 0.68))
        log_w = w - split - 1
        content_width = max(8, log_w - 4)
        max_lines = h - 5 - title_h

        for y in range(title_h + 1, h - 3):
            try:
                stdscr.move(y, split + 2)
                stdscr.clrtoeol()
            except curses.error:
                pass

        self._box(stdscr, title_h, split + 1, h - 3 - title_h, log_w - 1, " Logs ")

        log_lines = self._get_wrapped_logs(content_width, max_lines)
        for i, line in enumerate(log_lines):
            try:
                stdscr.addstr(title_h + 1 + i, split + 3, line[:content_width], curses.color_pair(3))
            except curses.error:
                pass
        stdscr.refresh()

    def _draw(self, stdscr: "curses._CursesWindow") -> None:
        stdscr.erase()
        h, w = stdscr.getmaxyx()

        # Title (optional)
        title_h = self._draw_title(stdscr, w)

        split = max(40, int(w * 0.68))
        log_w = w - split - 1
        content_width = max(8, log_w - 4)
        usable_h = h - 3 - title_h          # space left for panels + bottom bar

        # ---------- left side ----------
        if self.read_qr is None:
            self._draw_main_panel(stdscr, title_h, 0, usable_h, split)
        else:
            main_h = max(8, usable_h // 2)
            qr_h = usable_h - main_h - 1
            self._draw_main_panel(stdscr, title_h, 0, main_h, split)
            self._draw_qr_panel(stdscr, title_h + main_h + 1, 0, qr_h, split)

        # ---------- right side (logs) ----------
        self._box(stdscr, title_h, split + 1, usable_h, log_w - 1, " Logs ")
        log_lines = self._get_wrapped_logs(content_width, usable_h - 2)
        for i, line in enumerate(log_lines):
            try:
                stdscr.addstr(title_h + 1 + i, split + 3, line[:content_width], curses.color_pair(3))
            except curses.error:
                pass

        # ---------- bottom bar ----------
        bar_y = h - 2
        stdscr.hline(bar_y - 1, 0, curses.ACS_HLINE, w)
        if self._busy:
            spin = self.SPINNER[self._spinner_idx]
            prompt = f" {spin}  Working…  (Ctrl+Q to quit) "
            stdscr.addstr(bar_y, 0, prompt[: w - 1], curses.color_pair(7) | curses.A_BOLD)
        elif self.input_mode:
            if self._should_mask_input():
                display = "*" * len(self.input_buffer)
            else:
                display = self.input_buffer
            prompt = f" Input: {display}"
            stdscr.addstr(bar_y, 0, prompt[: w - 1], curses.color_pair(4) | curses.A_BOLD)
            try:
                stdscr.move(bar_y, min(len(prompt), w - 2))
            except curses.error:
                pass
        else:
            if self.read_qr is not None:
                help_txt = " ↑↓ navigate  Tab focus  Enter select  type free-input  Ctrl+Q quit "
            else:
                help_txt = " ↑↓ navigate   Enter select   type to free-input   Ctrl+Q quit "
            stdscr.addstr(bar_y, 0, help_txt[: w - 1], curses.color_pair(2))

        stdscr.refresh()

    def _draw_main_panel(self, stdscr, y, x, height, width) -> None:
        title = " Main " + ("[FOCUSED]" if self.focus == "main" and self.read_qr else "")
        self._box(stdscr, y, x, height, width, title)

        # Leave at least a few rows for the options list
        max_msg_rows = max(1, height - 3 - max(1, len(self.values)))
        msg_lines = self._wrap(self.message, width - 4)[:max_msg_rows]

        for i, line in enumerate(msg_lines):
            try:
                stdscr.addstr(y + 1 + i, x + 2, line[: width - 4])
            except curses.error:
                pass

        list_top = y + 1 + len(msg_lines) + (1 if msg_lines else 0)
        for i, val in enumerate(self.values):
            row = list_top + i
            if row >= y + height:
                break
            is_sel = (self.focus == "main" and i == self.selected)
            attr = curses.color_pair(1) | curses.A_BOLD if is_sel else curses.A_NORMAL
            prefix = "▶ " if is_sel else "  "
            try:
                stdscr.addstr(row, x + 2, f"{prefix}{val}"[: width - 4], attr)
            except curses.error:
                pass

    def _draw_qr_panel(self, stdscr, y, x, height, width) -> None:
        title = " QR / Screen " + ("[FOCUSED]" if self.focus == "qr" else "")
        self._box(stdscr, y, x, height, width, title)

        items = ["Read from screen"] + self.qr_items
        for i, text in enumerate(items):
            row = y + 1 + i
            if row >= y + height:
                break
            is_sel = (self.focus == "qr" and i == self.qr_selected)
            attr = curses.color_pair(5) | curses.A_BOLD if is_sel else curses.A_NORMAL
            prefix = "▶ " if is_sel else "  "
            try:
                stdscr.addstr(row, x + 2, f"{prefix}{text}"[: width - 4], attr)
            except curses.error:
                pass

    # ------------------------------------------------------------------
    @staticmethod
    def _box(win, y, x, height, width, title: str = "") -> None:
        try:
            win.attron(curses.color_pair(2))
            win.hline(y, x + 1, curses.ACS_HLINE, width - 1)
            win.hline(y + height, x + 1, curses.ACS_HLINE, width - 1)
            win.vline(y + 1, x, curses.ACS_VLINE, height - 1)
            win.vline(y + 1, x + width, curses.ACS_VLINE, height - 1)
            win.addch(y, x, curses.ACS_ULCORNER)
            win.addch(y, x + width, curses.ACS_URCORNER)
            win.addch(y + height, x, curses.ACS_LLCORNER)
            win.addch(y + height, x + width, curses.ACS_LRCORNER)
            if title:
                win.addstr(y, x + 2, title[: width - 3])
            win.attroff(curses.color_pair(2))
        except curses.error:
            pass

    @staticmethod
    def _wrap(text: str, width: int) -> list[str]:
        if width < 8:
            return [text]
        result = []
        for paragraph in text.splitlines() or [""]:
            if not paragraph:
                result.append("")
                continue
            words = paragraph.split()
            cur = ""
            for word in words:
                while len(word) > width:
                    if cur:
                        result.append(cur)
                        cur = ""
                    result.append(word[:width])
                    word = word[width:]
                if not cur:
                    cur = word
                elif len(cur) + 1 + len(word) <= width:
                    cur += " " + word
                else:
                    result.append(cur)
                    cur = word
            if cur:
                result.append(cur)
        return result or [""]