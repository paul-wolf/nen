#!/usr/bin/env python3
import curses, os, sys, subprocess, stat, signal, locale
from pathlib import Path
from tree_sitter import Language, Parser
import tree_sitter_python

locale.setlocale(locale.LC_ALL, "")
ENC = "utf-8"
PREVIEW_BYTES = 200_000

# Tree-sitter setup
PY_LANGUAGE = Language(tree_sitter_python.language())
parser = Parser(PY_LANGUAGE)

# Curses color pairs (initialized in main)
COLOR_KEYWORD = 1
COLOR_STRING = 2
COLOR_COMMENT = 3
COLOR_FUNCTION = 4
COLOR_CLASS = 5
COLOR_NUMBER = 6
COLOR_OPERATOR = 7
COLOR_DEFAULT = 0

# Map tree-sitter node types to color pairs
HIGHLIGHT_MAP = {
    # Keywords
    'import': COLOR_KEYWORD,
    'from': COLOR_KEYWORD,
    'def': COLOR_KEYWORD,
    'class': COLOR_KEYWORD,
    'return': COLOR_KEYWORD,
    'if': COLOR_KEYWORD,
    'else': COLOR_KEYWORD,
    'elif': COLOR_KEYWORD,
    'for': COLOR_KEYWORD,
    'while': COLOR_KEYWORD,
    'try': COLOR_KEYWORD,
    'except': COLOR_KEYWORD,
    'finally': COLOR_KEYWORD,
    'with': COLOR_KEYWORD,
    'as': COLOR_KEYWORD,
    'lambda': COLOR_KEYWORD,
    'yield': COLOR_KEYWORD,
    'await': COLOR_KEYWORD,
    'async': COLOR_KEYWORD,
    'pass': COLOR_KEYWORD,
    'break': COLOR_KEYWORD,
    'continue': COLOR_KEYWORD,
    'raise': COLOR_KEYWORD,
    'assert': COLOR_KEYWORD,
    'del': COLOR_KEYWORD,
    'global': COLOR_KEYWORD,
    'nonlocal': COLOR_KEYWORD,
    'in': COLOR_KEYWORD,
    'is': COLOR_KEYWORD,
    'and': COLOR_KEYWORD,
    'or': COLOR_KEYWORD,
    'not': COLOR_KEYWORD,
    # Strings
    'string': COLOR_STRING,
    'string_content': COLOR_STRING,
    # Comments
    'comment': COLOR_COMMENT,
    # Functions and classes
    'function_definition': COLOR_FUNCTION,
    'class_definition': COLOR_CLASS,
    # Numbers
    'integer': COLOR_NUMBER,
    'float': COLOR_NUMBER,
}

def init_colors():
    """Initialize curses color pairs for syntax highlighting"""
    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(COLOR_KEYWORD, curses.COLOR_MAGENTA, -1)
    curses.init_pair(COLOR_STRING, curses.COLOR_GREEN, -1)
    curses.init_pair(COLOR_COMMENT, curses.COLOR_CYAN, -1)
    curses.init_pair(COLOR_FUNCTION, curses.COLOR_YELLOW, -1)
    curses.init_pair(COLOR_CLASS, curses.COLOR_YELLOW, -1)
    curses.init_pair(COLOR_NUMBER, curses.COLOR_BLUE, -1)
    curses.init_pair(COLOR_OPERATOR, curses.COLOR_RED, -1)

def get_node_color(node_type):
    """Get color pair for a tree-sitter node type"""
    return HIGHLIGHT_MAP.get(node_type, COLOR_DEFAULT)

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
    """Read and parse file for preview. Returns dict with 'text' and optionally 'tree' for syntax highlighting."""
    try:
        st = path.stat()
        if stat.S_ISDIR(st.st_mode):
            return {"text": "[directory]", "tree": None}
        # Heuristic: treat small files as text; otherwise still try
        with open(path, "rb") as f:
            data = f.read(PREVIEW_BYTES)
        try:
            text = data.decode(ENC, errors="replace")
            # Parse with tree-sitter if it's a Python file
            tree = None
            if path.suffix == '.py':
                try:
                    tree = parser.parse(data)
                except Exception:
                    pass  # Fall back to plain text
            return {"text": text, "tree": tree, "source_bytes": data}
        except Exception:
            return {"text": "<binary or unknown encoding>", "tree": None}
    except Exception as e:
        return {"text": f"<error: {e}>", "tree": None}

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

def render_highlighted_line(stdscr, y, x, line_text, max_width, tree, line_num, source_bytes):
    """Render a single line with syntax highlighting from tree-sitter"""
    if not tree or not source_bytes:
        # No syntax highlighting, just render plain
        safe_line = line_text.replace('\0', '�')
        stdscr.addnstr(y, x, safe_line, max_width)
        return

    # Calculate byte range for this line
    lines = source_bytes.split(b'\n')
    if line_num >= len(lines):
        return

    byte_offset = sum(len(l) + 1 for l in lines[:line_num])  # +1 for newline
    line_bytes = lines[line_num]
    line_end = byte_offset + len(line_bytes)

    # Find nodes that intersect with this line
    def find_nodes_in_range(node, start, end):
        """Recursively find all nodes within byte range"""
        results = []
        if node.start_byte < end and node.end_byte > start:
            results.append(node)
            for child in node.children:
                results.extend(find_nodes_in_range(child, start, end))
        return results

    nodes_in_line = find_nodes_in_range(tree.root_node, byte_offset, line_end)

    # Sort by start position
    nodes_in_line.sort(key=lambda n: (n.start_byte, -n.end_byte))

    # Render character by character with appropriate colors
    col = x
    for i, char in enumerate(line_text[:max_width]):
        if char == '\0':
            char = '�'

        # Find the most specific node covering this position
        char_byte_pos = byte_offset + i
        color = COLOR_DEFAULT
        for node in nodes_in_line:
            if node.start_byte <= char_byte_pos < node.end_byte:
                node_color = get_node_color(node.type)
                if node_color != COLOR_DEFAULT:
                    color = node_color

        if color != COLOR_DEFAULT:
            stdscr.addstr(y, col, char, curses.color_pair(color))
        else:
            stdscr.addstr(y, col, char)
        col += 1

def draw(stdscr, left_w, nodes, cursor_idx, preview_data, viewer_mode=False, viewer_cursor_line=0, viewer_cursor_col=0, viewer_scroll_offset=0):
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
        if sel and not viewer_mode:  # Only highlight in navigation mode
            stdscr.attron(curses.A_REVERSE)
        stdscr.addnstr(i, 0, line, left_w-1)
        if sel and not viewer_mode:
            stdscr.attroff(curses.A_REVERSE)

    # vertical divider
    for y in range(h - 1):
        if left_w < w:
            stdscr.addch(y, left_w, "│")

    # right pane
    if left_w + 1 < w:
        rcol = left_w + 1
        preview_text = preview_data.get("text", "") if isinstance(preview_data, dict) else preview_data
        tree = preview_data.get("tree") if isinstance(preview_data, dict) else None
        source_bytes = preview_data.get("source_bytes") if isinstance(preview_data, dict) else None

        # render preview text
        lines = preview_text.splitlines() if preview_text else []
        visible_lines = h - 2  # Reserve space for status bar

        # Apply scroll offset
        display_start = viewer_scroll_offset
        display_end = min(viewer_scroll_offset + visible_lines, len(lines))

        for i in range(display_start, display_end):
            screen_row = i - viewer_scroll_offset
            try:
                render_highlighted_line(stdscr, screen_row, rcol, lines[i], w - rcol - 1, tree, i, source_bytes)
            except Exception:
                # Fallback to plain rendering on error
                safe_line = lines[i].replace('\0', '�')
                stdscr.addnstr(screen_row, rcol, safe_line, w - rcol - 1)

        # Show cursor in viewer mode
        if viewer_mode and viewer_cursor_line >= display_start and viewer_cursor_line < display_end:
            cursor_screen_row = viewer_cursor_line - viewer_scroll_offset
            cursor_screen_col = rcol + viewer_cursor_col
            if cursor_screen_col < w:
                try:
                    stdscr.chgat(cursor_screen_row, cursor_screen_col, 1, curses.A_REVERSE)
                except:
                    pass

    # status line
    if viewer_mode:
        status = " ↑/↓ move  ← exit viewer  q quit "
    else:
        status = " ↑/↓ move  ← collapse  → expand/view  Enter open  q quit "
    stdscr.addnstr(h-1, 0, status.ljust(w-1), w-1, curses.A_REVERSE)

    stdscr.refresh()

def main(stdscr):
    curses.curs_set(0)
    stdscr.keypad(True)
    init_colors()  # Initialize color pairs for syntax highlighting
    signal.signal(signal.SIGWINCH, lambda *_: None)

    start = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    start = start.resolve()
    root = Node(start, depth=0)
    root.load_children()
    root.expanded = True

    visible = build_visible(root)
    cursor = 0
    left_w = max(30, min(60, stdscr.getmaxyx()[1] // 2))

    # Viewer mode state
    viewer_mode = False  # False = navigation mode, True = viewer mode
    viewer_cursor_line = 0  # Line number in the file
    viewer_cursor_col = 0   # Column in the file
    viewer_scroll_offset = 0  # Top line being displayed

    preview_cache = {}
    focused_path = visible[cursor].path if visible else start
    preview = read_preview(focused_path) if focused_path.is_file() else {"text": f"[{focused_path.name}/]", "tree": None}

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
            preview_cache[fpath] = read_preview(fpath) if fpath.is_file() else {"text": f"[{fpath.name}/]", "tree": None}
        preview = preview_cache[fpath]

        draw(stdscr, left_w, visible, cursor, preview, viewer_mode, viewer_cursor_line, viewer_cursor_col, viewer_scroll_offset)

        ch = stdscr.getch()
        if ch in (ord('q'), 27):  # q or ESC
            break

        # Handle viewer mode navigation
        if viewer_mode:
            preview_text = preview.get("text", "") if isinstance(preview, dict) else preview
            lines = preview_text.splitlines() if preview_text else []
            max_line = max(0, len(lines) - 1)

            if ch in (curses.KEY_DOWN, ord('j')):
                viewer_cursor_line = min(viewer_cursor_line + 1, max_line)
                # Auto-scroll if cursor goes off screen
                visible_lines = h - 2
                if viewer_cursor_line >= viewer_scroll_offset + visible_lines:
                    viewer_scroll_offset = viewer_cursor_line - visible_lines + 1
            elif ch in (curses.KEY_UP, ord('k')):
                viewer_cursor_line = max(viewer_cursor_line - 1, 0)
                # Auto-scroll if cursor goes off screen
                if viewer_cursor_line < viewer_scroll_offset:
                    viewer_scroll_offset = viewer_cursor_line
            elif ch in (curses.KEY_RIGHT, ord('l')):
                # Move cursor right
                if viewer_cursor_line < len(lines):
                    line_len = len(lines[viewer_cursor_line])
                    viewer_cursor_col = min(viewer_cursor_col + 1, max(0, line_len - 1))
            elif ch in (curses.KEY_LEFT, ord('h')):
                if viewer_cursor_col > 0:
                    viewer_cursor_col = max(viewer_cursor_col - 1, 0)
                else:
                    # Exit viewer mode on left arrow at column 0
                    viewer_mode = False
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0

        # Handle navigation mode
        else:
            if ch in (curses.KEY_DOWN, ord('j')):
                cursor = min(cursor+1, len(visible)-1)
                # Reset viewer state when changing files
                viewer_cursor_line = 0
                viewer_cursor_col = 0
                viewer_scroll_offset = 0
            elif ch in (curses.KEY_UP, ord('k')):
                cursor = max(cursor-1, 0)
                # Reset viewer state when changing files
                viewer_cursor_line = 0
                viewer_cursor_col = 0
                viewer_scroll_offset = 0
            elif ch in (curses.KEY_RIGHT, ord('l'), ord(' ')):
                if focused.is_dir:
                    if not focused.expanded:
                        toggle_expand(focused)
                    else:
                        # move into first child if already expanded
                        idx = cursor
                        if idx+1 < len(visible) and visible[idx+1].depth == focused.depth+1:
                            cursor = idx+1
                elif focused.path.is_file():
                    # Enter viewer mode for files
                    viewer_mode = True
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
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

