#!/usr/bin/env python3
import curses, os, sys, subprocess, stat, signal, locale
from pathlib import Path
from pygments import highlight
from pygments.lexers import get_lexer_for_filename, TextLexer
from pygments.formatters import Terminal256Formatter
from pygments.util import ClassNotFound

locale.setlocale(locale.LC_ALL, "")
ENC = "utf-8"
PREVIEW_BYTES = 200_000

class Node:
    __slots__ = ("path","is_dir","expanded","depth","children","loaded")
    def __init__(self, path: Path, depth=0):
        self.path = path
        self.is_dir = path.is_dir()
        self.expanded = False
        self.depth = depth
        self.children = []
        self.loaded = False

    def load_children(self):
        if not self.is_dir or self.loaded:
            return
        try:
            entries = sorted(self.path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except PermissionError:
            entries = []
        self.children = [Node(e, self.depth+1) for e in entries]
        self.loaded = True

def build_visible(root: Node):
    out = []
    stack = [root]
    while stack:
        node = stack.pop()
        out.append(node)
        if node.is_dir and node.expanded:
            for child in reversed(node.children):
                stack.append(child)
    return out

def toggle_expand(node: Node):
    if not node.is_dir:
        return
    if not node.loaded:
        node.load_children()
    node.expanded = not node.expanded

def read_preview(path: Path):
    try:
        st = path.stat()
        if stat.S_ISDIR(st.st_mode):
            return "[directory]"
        # Heuristic: treat small files as text; otherwise still try
        with open(path, "rb") as f:
            data = f.read(PREVIEW_BYTES)
        try:
            text = data.decode(ENC, errors="replace")
            # TODO: Add proper curses-based syntax highlighting
            # For now, return plain text (pygments ANSI codes don't work with curses)
            return text
        except Exception:
            return "<binary or unknown encoding>"
    except Exception as e:
        return f"<error: {e}>"

def open_external(path: Path):
    editor = os.environ.get("EDITOR")
    if editor:
        try:
            subprocess.run([editor, str(path)])
            return
        except Exception:
            pass
    # fallback to less
    subprocess.run(["less", "-R", str(path)])

def draw(stdscr, left_w, nodes, cursor_idx, preview_text):
    h, w = stdscr.getmaxyx()
    stdscr.erase()
    # left pane
    max_rows = h - 1
    for i, n in enumerate(nodes[:max_rows]):
        sel = (i == cursor_idx)
        prefix = "  " * n.depth
        marker = ""
        if n.is_dir:
            marker = "▾ " if n.expanded else "▸ "
        name = n.path.name or str(n.path)
        line = prefix + marker + name
        if sel:
            stdscr.attron(curses.A_REVERSE)
        stdscr.addnstr(i, 0, line, left_w-1)
        if sel:
            stdscr.attroff(curses.A_REVERSE)

    # vertical divider
    for y in range(h - 1):
        if left_w < w:
            stdscr.addch(y, left_w, "│")

    # right pane
    if left_w + 1 < w:
        rcol = left_w + 1
        # render preview text
        lines = preview_text.splitlines() if preview_text else []
        for i in range(min(len(lines), h - 2)):
            # Remove null bytes that curses can't handle
            safe_line = lines[i].replace('\0', '�')
            stdscr.addnstr(i, rcol, safe_line, w - rcol - 1)

    # status line
    status = " ↑/↓ move  ← collapse  → expand  Enter open  q quit "
    stdscr.addnstr(h-1, 0, status.ljust(w-1), w-1, curses.A_REVERSE)

    stdscr.refresh()

def main(stdscr):
    curses.curs_set(0)
    stdscr.keypad(True)
    curses.use_default_colors()
    signal.signal(signal.SIGWINCH, lambda *_: None)

    start = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    start = start.resolve()
    root = Node(start, depth=0)
    root.load_children()
    root.expanded = True

    visible = build_visible(root)
    cursor = 0
    left_w = max(30, min(60, stdscr.getmaxyx()[1] // 2))

    preview_cache = {}
    focused_path = visible[cursor].path if visible else start
    preview = read_preview(focused_path) if focused_path.is_file() else f"[{focused_path.name}/]"

    while True:
        h, w = stdscr.getmaxyx()
        left_w = max(20, min(30, w // 4))
        # Ensure cursor within bounds
        visible = build_visible(root)
        if not visible:
            stdscr.addstr(0,0,"Empty")
            stdscr.refresh()
            break
        cursor = max(0, min(cursor, len(visible)-1))

        focused = visible[cursor]
        fpath = focused.path
        if fpath not in preview_cache:
            preview_cache[fpath] = read_preview(fpath) if fpath.is_file() else f"[{fpath.name}/]"
        preview = preview_cache[fpath]

        draw(stdscr, left_w, visible, cursor, preview)

        ch = stdscr.getch()
        if ch in (ord('q'), 27):  # q or ESC
            break
        elif ch in (curses.KEY_DOWN, ord('j')):
            cursor = min(cursor+1, len(visible)-1)
        elif ch in (curses.KEY_UP, ord('k')):
            cursor = max(cursor-1, 0)
        elif ch in (curses.KEY_RIGHT, ord('l'), ord(' ')):
            if focused.is_dir:
                if not focused.expanded:
                    toggle_expand(focused)
                else:
                    # move into first child if already expanded
                    idx = cursor
                    if idx+1 < len(visible) and visible[idx+1].depth == focused.depth+1:
                        cursor = idx+1
        elif ch in (curses.KEY_LEFT, ord('h')):
            if focused.is_dir and focused.expanded:
                toggle_expand(focused)
            else:
                # move to parent
                cur_depth = focused.depth
                i = cursor - 1
                while i >= 0 and visible[i].depth >= cur_depth:
                    i -= 1
                if i >= 0:
                    cursor = i
        elif ch in (curses.KEY_ENTER, 10, 13):
            curses.endwin()
            open_external(focused.path)
            stdscr = curses.initscr()
            stdscr.keypad(True)
            curses.curs_set(0)
        elif ch == ord('r'):
            # reload current dir
            if focused.is_dir:
                focused.loaded = False
                focused.children = []
                focused.load_children()

if __name__ == "__main__":
    curses.wrapper(main)

