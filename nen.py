#!/usr/bin/env python3
import curses, os, sys, subprocess, stat, signal, locale, json, threading
from pathlib import Path
from tree_sitter import Language, Parser
import tree_sitter_python
import jedi
from thefuzz import fuzz
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

locale.setlocale(locale.LC_ALL, "")
ENC = "utf-8"
PREVIEW_BYTES = 200_000
STATE_FILE = Path.home() / ".cache" / "nen" / "state.json"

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

def save_state(root_path, focused_path):
    """Save current state to disk"""
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "root": str(root_path),
            "last_file": str(focused_path) if focused_path else None
        }
        with open(STATE_FILE, "w") as f:
            json.dump(state, f)
    except Exception:
        pass  # Silently ignore save errors

def load_state(root_path):
    """Load last viewed file for this root, if any"""
    try:
        if not STATE_FILE.exists():
            return None
        with open(STATE_FILE, "r") as f:
            state = json.load(f)
        # Only restore if we're in the same root directory
        if state.get("root") == str(root_path):
            last_file = state.get("last_file")
            if last_file:
                last_path = Path(last_file)
                # Check if the file still exists and is under root
                if last_path.exists() and last_path.is_relative_to(root_path):
                    return last_path
    except Exception:
        pass
    return None

def find_node_in_tree(root, target_path):
    """Find a node by path, expanding directories as needed. Returns (node, cursor_index) or (None, 0)"""
    # Expand all parent directories leading to target
    current = root
    parts = target_path.relative_to(root.path).parts if target_path != root.path else []

    for part in parts:
        if not current.is_dir:
            return None, 0
        if not current.loaded:
            current.load_children()
        current.expanded = True

        # Find child with this name
        found = None
        for child in current.children:
            if child.path.name == part:
                found = child
                break
        if not found:
            return None, 0
        current = found

    # Now find the cursor index in the visible list
    visible = build_visible(root)
    for i, node in enumerate(visible):
        if node.path == target_path:
            return node, i

    return None, 0

def get_word_under_cursor(line_text, col):
    """Extract the word/identifier under the cursor position"""
    if not line_text or col >= len(line_text):
        return None

    # Check if we're on a valid identifier character
    if not (line_text[col].isalnum() or line_text[col] == '_'):
        return None

    # Find start of word
    start = col
    while start > 0 and (line_text[start - 1].isalnum() or line_text[start - 1] == '_'):
        start -= 1

    # Find end of word
    end = col
    while end < len(line_text) and (line_text[end].isalnum() or line_text[end] == '_'):
        end += 1

    return line_text[start:end]

def find_matches_in_text(text, pattern, case_sensitive=False):
    """Find all occurrences of pattern in text. Returns list of (line_num, col) tuples."""
    if not pattern:
        return []

    matches = []
    lines = text.splitlines() if text else []

    search_pattern = pattern if case_sensitive else pattern.lower()

    for line_num, line in enumerate(lines):
        search_line = line if case_sensitive else line.lower()
        col = 0
        while True:
            pos = search_line.find(search_pattern, col)
            if pos == -1:
                break
            matches.append((line_num, pos))
            col = pos + 1  # Continue searching after this match

    return matches

def jump_to_definition(file_path, line_num, col_num):
    """Use jedi to find definition. Returns (target_path, target_line, target_col) or None"""
    try:
        # Read the file content for Jedi
        with open(file_path, 'r') as f:
            source = f.read()

        script = jedi.Script(source, path=file_path)
        # Jedi uses 1-based line numbers
        definitions = script.goto(line_num + 1, col_num)

        if definitions:
            defn = definitions[0]
            if defn.module_path:
                return (Path(defn.module_path), defn.line - 1 if defn.line else 0, defn.column or 0)
    except Exception:
        pass
    return None

class BackgroundFileCollector:
    """Collect files in background thread"""
    def __init__(self, root_path):
        self.root_path = root_path
        self.files = []
        self.is_collecting = True
        self.lock = threading.Lock()
        self.thread = threading.Thread(target=self._collect, daemon=True)
        self.thread.start()

    def _collect(self):
        """Background collection worker"""
        # Directories to skip
        ignore_dirs = {
            '.git', '.svn', '.hg',
            'node_modules', '__pycache__', '.pytest_cache',
            'venv', '.venv', 'env', '.env', 'virtualenv',
            '.tox', '.mypy_cache', '.cache',
            'build', 'dist', '.eggs', '*.egg-info',
            '.idea', '.vscode',
            'target',  # Rust/Java
        }

        def should_skip(path):
            """Check if any part of the path matches ignore patterns"""
            parts = path.parts
            return any(part in ignore_dirs or part.startswith('.') and part not in {'.', '..'}
                      for part in parts)

        try:
            for item in self.root_path.rglob('*'):
                if item.is_file() and not should_skip(item.relative_to(self.root_path)):
                    with self.lock:
                        self.files.append(item)
        except Exception:
            pass
        finally:
            self.is_collecting = False

    def get_files(self):
        """Get current list of collected files (thread-safe)"""
        with self.lock:
            return self.files.copy()

    def is_done(self):
        """Check if collection is complete"""
        return not self.is_collecting

class FileSystemWatcher:
    """Watch filesystem for changes and queue events"""
    def __init__(self, root_path):
        self.root_path = root_path
        self.events = []
        self.lock = threading.Lock()
        self.observer = Observer()
        self.handler = self._create_handler()
        self.observer.schedule(self.handler, str(root_path), recursive=True)
        self.observer.start()

    def _create_handler(self):
        """Create an event handler that queues filesystem events"""
        watcher = self

        class Handler(FileSystemEventHandler):
            def on_any_event(self, event):
                # Skip directory events for now - we'll handle via file events
                if event.is_directory:
                    return

                with watcher.lock:
                    watcher.events.append({
                        'type': event.event_type,
                        'src_path': Path(event.src_path),
                        'dest_path': Path(event.dest_path) if hasattr(event, 'dest_path') else None
                    })

        return Handler()

    def get_events(self):
        """Get and clear pending events (thread-safe)"""
        with self.lock:
            events = self.events.copy()
            self.events.clear()
            return events

    def stop(self):
        """Stop watching"""
        self.observer.stop()
        self.observer.join()

def fuzzy_search_files(query, files, root_path, limit=20):
    """Fast substring search for files"""
    if not query:
        return []

    query_lower = query.lower()
    scored = []

    for f in files:
        # Get relative path for display
        try:
            rel_path = f.relative_to(root_path)
        except:
            rel_path = f

        rel_str = str(rel_path)
        rel_lower = rel_str.lower()
        name_lower = f.name.lower()

        # Simple scoring: prioritize filename matches over path matches
        if query_lower in name_lower:
            # Exact substring in filename
            score = 100 + (100 - name_lower.index(query_lower))  # Earlier match = higher score
            scored.append((score, f, rel_str))
        elif query_lower in rel_lower:
            # Substring in full path
            score = 50
            scored.append((score, f, rel_str))

    # Sort by score descending
    scored.sort(reverse=True, key=lambda x: x[0])
    return scored[:limit]

def copy_to_clipboard(text):
    """Copy text to clipboard using pbcopy (macOS)"""
    try:
        process = subprocess.Popen(['pbcopy'], stdin=subprocess.PIPE, close_fds=True)
        process.communicate(input=text.encode('utf-8'))
        return True
    except Exception:
        return False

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

def draw_file_search_popup(stdscr, query, matches, selected_idx):
    """Draw the file search popup overlay"""
    h, w = stdscr.getmaxyx()

    # Popup dimensions
    popup_height = min(15, h - 4)
    popup_width = min(80, w - 4)
    popup_y = 2
    popup_x = (w - popup_width) // 2

    # Draw popup background box
    for y in range(popup_y, popup_y + popup_height):
        stdscr.addstr(y, popup_x, " " * popup_width, curses.A_REVERSE)

    # Draw border
    stdscr.addstr(popup_y, popup_x, "┌" + "─" * (popup_width - 2) + "┐", curses.A_REVERSE)
    stdscr.addstr(popup_y + popup_height - 1, popup_x, "└" + "─" * (popup_width - 2) + "┘", curses.A_REVERSE)

    # Draw title and search query
    title = " Find File "
    stdscr.addstr(popup_y, popup_x + (popup_width - len(title)) // 2, title, curses.A_REVERSE | curses.A_BOLD)

    query_line = f"> {query}_"
    stdscr.addstr(popup_y + 1, popup_x + 2, query_line[:popup_width - 4], curses.A_REVERSE)

    # Draw separator
    stdscr.addstr(popup_y + 2, popup_x, "├" + "─" * (popup_width - 2) + "┤", curses.A_REVERSE)

    # Draw matches
    max_results = popup_height - 4
    for i, (score, path, rel_str) in enumerate(matches[:max_results]):
        y = popup_y + 3 + i
        if i == selected_idx:
            stdscr.addstr(y, popup_x + 2, f"▸ {rel_str}"[:popup_width - 4], curses.A_REVERSE | curses.A_BOLD)
        else:
            stdscr.addstr(y, popup_x + 2, f"  {rel_str}"[:popup_width - 4], curses.A_REVERSE)

    # Show count
    if matches:
        count_text = f" {len(matches)} matches "
        stdscr.addstr(popup_y + popup_height - 1, popup_x + popup_width - len(count_text) - 1, count_text, curses.A_REVERSE)

def draw_file_content_search_input(stdscr, query):
    """Draw the search input at the bottom of the screen"""
    h, w = stdscr.getmaxyx()
    search_line = f"/{query}_"
    stdscr.addnstr(h - 1, 0, search_line[:w-1].ljust(w-1), w-1, curses.A_REVERSE)
    stdscr.refresh()

def draw(stdscr, left_w, nodes, cursor_idx, preview_data, viewer_mode=False, viewer_cursor_line=0, viewer_cursor_col=0, viewer_scroll_offset=0, jump_stack=None, file_search_matches=None, file_search_current_idx=-1, file_search_query="", focused_path=None, nav_scroll_offset=0):
    h, w = stdscr.getmaxyx()
    stdscr.erase()
    file_search_matches = file_search_matches or []

    # Draw header row at top
    header_text = f" {focused_path}" if focused_path else " nen"
    stdscr.addnstr(0, 0, header_text[:w-1].ljust(w-1), w-1, curses.A_REVERSE)

    # left pane - starts at row 1
    max_rows = h - 2  # Reserve space for header (row 0) and status bar (row h-1)
    display_end = min(nav_scroll_offset + max_rows, len(nodes))
    for i in range(nav_scroll_offset, display_end):
        n = nodes[i]
        screen_row = i - nav_scroll_offset + 1  # +1 to start below header
        sel = (i == cursor_idx)
        prefix = "  " * n.depth
        marker = ""
        if n.is_dir:
            marker = "▾ " if n.expanded else "▸ "
        name = n.path.name or str(n.path)
        line = prefix + marker + name
        if sel and not viewer_mode:  # Only highlight in navigation mode
            stdscr.attron(curses.A_REVERSE)
        stdscr.addnstr(screen_row, 0, line, left_w-1)
        if sel and not viewer_mode:
            stdscr.attroff(curses.A_REVERSE)

    # vertical divider - starts at row 1
    for y in range(1, h - 1):  # Skip header row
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
        visible_lines = h - 3  # Reserve space for header and status bar

        # Apply scroll offset
        display_start = viewer_scroll_offset
        display_end = min(viewer_scroll_offset + visible_lines, len(lines))

        for i in range(display_start, display_end):
            screen_row = i - viewer_scroll_offset + 1  # +1 to start below header
            try:
                render_highlighted_line(stdscr, screen_row, rcol, lines[i], w - rcol - 1, tree, i, source_bytes)
            except Exception:
                # Fallback to plain rendering on error
                safe_line = lines[i].replace('\0', '�')
                stdscr.addnstr(screen_row, rcol, safe_line, w - rcol - 1)

            # Highlight search matches on this line
            if file_search_query:
                for match_idx, (match_line, match_col) in enumerate(file_search_matches):
                    if match_line == i:
                        match_screen_col = rcol + match_col
                        match_len = len(file_search_query)
                        # Ensure we don't go off screen
                        if match_screen_col + match_len <= w:
                            # Highlight current match differently
                            attr = curses.A_REVERSE | curses.A_BOLD if match_idx == file_search_current_idx else curses.A_UNDERLINE
                            try:
                                stdscr.chgat(screen_row, match_screen_col, match_len, attr)
                            except:
                                pass

        # Show cursor in viewer mode
        if viewer_mode and viewer_cursor_line >= display_start and viewer_cursor_line < display_end:
            cursor_screen_row = viewer_cursor_line - viewer_scroll_offset + 1  # +1 for header
            cursor_screen_col = rcol + viewer_cursor_col
            if cursor_screen_col < w:
                try:
                    stdscr.chgat(cursor_screen_row, cursor_screen_col, 1, curses.A_REVERSE)
                except:
                    pass

    # status line
    if viewer_mode:
        jump_info = f" [{len(jump_stack)}]" if jump_stack and len(jump_stack) > 0 else ""
        # Get current line count for position display
        preview_text = preview_data.get("text", "") if isinstance(preview_data, dict) else preview_data
        total_lines = len(preview_text.splitlines()) if preview_text else 0
        pos_info = f" L{viewer_cursor_line + 1}:{viewer_cursor_col + 1}/{total_lines} "

        # Add search info to status
        if file_search_query:
            match_info = f" /{file_search_query}/ [{file_search_current_idx + 1}/{len(file_search_matches)}] " if file_search_matches else f" /{file_search_query}/ [0/0] "
            status_left = f" / search  * word  n/N next/prev  y copy  d jump  b back{jump_info}  ← exit  q quit "
            # Right-align position and search info
            status = status_left + match_info + pos_info.rjust(w - len(status_left) - len(match_info) - 1)
        else:
            status_left = f" / search  * word  ^n/^p move  ^a/^e line  ^v page  y copy  d jump  b back{jump_info}  ← exit  q quit "
            # Right-align position info
            status = status_left + pos_info.rjust(w - len(status_left) - 1)
    else:
        status = " ^n/^p move  → expand  ← collapse  p find  y copy  Enter open  q quit "
    stdscr.addnstr(h-1, 0, status[:w-1].ljust(w-1), w-1, curses.A_REVERSE)

    stdscr.refresh()

def main(stdscr):
    curses.curs_set(0)
    stdscr.keypad(True)
    # Enable mouse support
    print('\033[?1000h\033[?1002h\033[?1015h\033[?1006h', end='', flush=True)  # Enable SGR mouse mode
    curses.mousemask(-1)  # Enable all mouse events in curses too
    init_colors()  # Initialize color pairs for syntax highlighting
    signal.signal(signal.SIGWINCH, lambda *_: None)

    start = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    start = start.resolve()
    root = Node(start, depth=0)
    root.load_children()
    root.expanded = True

    # Try to restore last viewed file
    last_file = load_state(start)
    cursor = 0
    if last_file:
        _, cursor = find_node_in_tree(root, last_file)

    visible = build_visible(root)
    left_w = max(30, min(60, stdscr.getmaxyx()[1] // 2))

    # Start background file collection for search
    file_collector = BackgroundFileCollector(start)

    # Start filesystem watcher
    fs_watcher = FileSystemWatcher(start)

    # Viewer mode state
    viewer_mode = False  # False = navigation mode, True = viewer mode
    viewer_cursor_line = 0  # Line number in the file
    viewer_cursor_col = 0   # Column in the file
    viewer_scroll_offset = 0  # Top line being displayed

    # Navigation mode scroll offset (for left pane)
    # Initialize based on cursor position from loaded state
    h, _ = stdscr.getmaxyx()
    visible_rows = h - 2
    if cursor >= visible_rows:
        nav_scroll_offset = cursor - visible_rows + 1
    else:
        nav_scroll_offset = 0

    # Jump stack for jump-to-definition and jump-back
    # Each entry: (file_path, line, col, nav_cursor_pos)
    jump_stack = []

    # File search mode state (for finding files)
    search_mode = False
    search_query = ""
    search_matches = []
    search_selected = 0

    # In-file search state (for searching within file content)
    file_search_mode = False
    file_search_query = ""
    file_search_matches = []  # List of (line_num, col) tuples
    file_search_current_idx = -1  # Current match index

    preview_cache = {}
    focused_path = visible[cursor].path if visible else start
    preview = read_preview(focused_path) if focused_path.is_file() else {"text": f"[{focused_path.name}/]", "tree": None}

    while True:
        h, w = stdscr.getmaxyx()
        left_w = max(20, min(30, w // 4))

        # Process filesystem events
        fs_events = fs_watcher.get_events()
        for event in fs_events:
            event_type = event['type']
            src_path = event['src_path']

            # Invalidate preview cache for affected files
            if event_type in ('modified', 'created'):
                if src_path in preview_cache:
                    del preview_cache[src_path]
            elif event_type == 'deleted':
                if src_path in preview_cache:
                    del preview_cache[src_path]
            elif event_type == 'moved':
                dest_path = event['dest_path']
                if src_path in preview_cache:
                    del preview_cache[src_path]
                if dest_path and dest_path in preview_cache:
                    del preview_cache[dest_path]

            # Reload parent directory to update tree
            try:
                parent = src_path.parent
                # Find the parent node in the tree
                def find_and_reload_node(node, target_path):
                    if node.path == target_path and node.is_dir:
                        node.loaded = False
                        node.children = []
                        node.load_children()
                        return True
                    if node.is_dir and node.expanded:
                        for child in node.children:
                            if find_and_reload_node(child, target_path):
                                return True
                    return False

                find_and_reload_node(root, parent)
            except Exception:
                pass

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

        # Save state whenever we're viewing a file
        if fpath.is_file():
            save_state(start, fpath)

        draw(stdscr, left_w, visible, cursor, preview, viewer_mode, viewer_cursor_line, viewer_cursor_col, viewer_scroll_offset, jump_stack, file_search_matches, file_search_current_idx, file_search_query, fpath, nav_scroll_offset)

        # Draw search popup if in file search mode
        if search_mode:
            draw_file_search_popup(stdscr, search_query, search_matches, search_selected)
            stdscr.refresh()

        # Draw file content search input if in that mode
        if file_search_mode:
            draw_file_content_search_input(stdscr, file_search_query)

        ch = stdscr.getch()

        # Handle window resize
        if ch == curses.KEY_RESIZE:
            continue

        # Handle file content search mode (typing search query)
        if file_search_mode:
            if ch == 27:  # ESC - exit search mode
                file_search_mode = False
            elif ch in (curses.KEY_ENTER, 10, 13):  # Enter - finish entering query
                file_search_mode = False
            elif ch == curses.KEY_BACKSPACE or ch == 127:  # Backspace
                if file_search_query:
                    file_search_query = file_search_query[:-1]
                    preview_text = preview.get("text", "") if isinstance(preview, dict) else preview
                    file_search_matches = find_matches_in_text(preview_text, file_search_query)
                    file_search_current_idx = 0 if file_search_matches else -1
                    # Jump to first match
                    if file_search_matches:
                        match_line, match_col = file_search_matches[0]
                        viewer_cursor_line = match_line
                        viewer_cursor_col = match_col
                        # Ensure visible
                        if viewer_cursor_line < viewer_scroll_offset:
                            viewer_scroll_offset = viewer_cursor_line
                        elif viewer_cursor_line >= viewer_scroll_offset + (h - 3):
                            viewer_scroll_offset = viewer_cursor_line - (h - 3) + 1
                else:
                    file_search_mode = False
            elif 32 <= ch <= 126:  # Printable characters
                file_search_query += chr(ch)
                preview_text = preview.get("text", "") if isinstance(preview, dict) else preview
                file_search_matches = find_matches_in_text(preview_text, file_search_query)
                file_search_current_idx = 0 if file_search_matches else -1
                # Jump to first match
                if file_search_matches:
                    match_line, match_col = file_search_matches[0]
                    viewer_cursor_line = match_line
                    viewer_cursor_col = match_col
                    # Ensure visible
                    if viewer_cursor_line < viewer_scroll_offset:
                        viewer_scroll_offset = viewer_cursor_line
                    elif viewer_cursor_line >= viewer_scroll_offset + (h - 3):
                        viewer_scroll_offset = viewer_cursor_line - (h - 3) + 1
            continue

        # Handle file search mode (for finding files)
        if search_mode:
            if ch == 27:  # ESC - exit search
                search_mode = False
                search_query = ""
                search_matches = []
                search_selected = 0
            elif ch in (curses.KEY_ENTER, 10, 13):  # Enter - select file
                if search_matches and search_selected < len(search_matches):
                    selected_path = search_matches[search_selected][1]
                    _, cursor = find_node_in_tree(root, selected_path)
                    visible = build_visible(root)
                    # Scroll so cursor is visible
                    visible_rows = h - 2
                    if cursor >= nav_scroll_offset + visible_rows:
                        nav_scroll_offset = cursor - visible_rows + 1
                    elif cursor < nav_scroll_offset:
                        nav_scroll_offset = cursor
                    search_mode = False
                    search_query = ""
                    search_matches = []
                    search_selected = 0
            elif ch in (curses.KEY_UP, 16):  # Up / Ctrl-p
                search_selected = max(0, search_selected - 1)
            elif ch in (curses.KEY_DOWN, 14):  # Down / Ctrl-n
                search_selected = min(len(search_matches) - 1, search_selected + 1)
            elif ch == curses.KEY_BACKSPACE or ch == 127:  # Backspace
                if search_query:
                    search_query = search_query[:-1]
                    search_matches = fuzzy_search_files(search_query, file_collector.get_files(), start)
                    search_selected = 0
            elif 32 <= ch <= 126:  # Printable characters
                search_query += chr(ch)
                search_matches = fuzzy_search_files(search_query, file_collector.get_files(), start)
                search_selected = 0
            continue

        # Handle quit - only 'q', not ESC (ESC is used for Meta keys)
        if ch == ord('q'):
            break

        # Handle mouse events
        if ch == curses.KEY_MOUSE:
            try:
                _, mx, my, _, bstate = curses.getmouse()

                # Scroll wheel up
                if bstate & curses.BUTTON4_PRESSED:
                    if viewer_mode:
                        viewer_scroll_offset = max(0, viewer_scroll_offset - 3)
                        viewer_cursor_line = max(0, viewer_cursor_line - 3)
                    else:
                        nav_scroll_offset = max(0, nav_scroll_offset - 3)
                        cursor = max(cursor - 3, 0)
                        if cursor < nav_scroll_offset:
                            nav_scroll_offset = cursor
                # Scroll wheel down
                elif bstate & curses.BUTTON5_PRESSED:
                    if viewer_mode:
                        preview_text = preview.get("text", "") if isinstance(preview, dict) else preview
                        lines = preview_text.splitlines() if preview_text else []
                        max_line = max(0, len(lines) - 1)
                        viewer_scroll_offset = min(max_line, viewer_scroll_offset + 3)
                        viewer_cursor_line = min(max_line, viewer_cursor_line + 3)
                    else:
                        visible_rows = h - 2
                        max_scroll = max(0, len(visible) - visible_rows)
                        nav_scroll_offset = min(max_scroll, nav_scroll_offset + 3)
                        cursor = min(cursor + 3, len(visible) - 1)
                        if cursor >= nav_scroll_offset + visible_rows:
                            nav_scroll_offset = cursor - visible_rows + 1
                # Left click
                elif bstate & curses.BUTTON1_CLICKED:
                    # Click in left pane (navigation) - account for header at row 0 and scroll offset
                    clicked_idx = nav_scroll_offset + my - 1  # -1 for header row
                    if mx < left_w and my > 0 and clicked_idx < len(visible):
                        cursor = clicked_idx
                        viewer_cursor_line = 0
                        viewer_cursor_col = 0
                        viewer_scroll_offset = 0
                    # Click in right pane (viewer)
                    elif mx > left_w and viewer_mode and my > 0:  # Skip header row
                        rcol = left_w + 1
                        if mx >= rcol:
                            # Move cursor to clicked position
                            clicked_line = (my - 1) + viewer_scroll_offset  # -1 for header
                            preview_text = preview.get("text", "") if isinstance(preview, dict) else preview
                            lines = preview_text.splitlines() if preview_text else []
                            if clicked_line < len(lines):
                                viewer_cursor_line = clicked_line
                                viewer_cursor_col = min(mx - rcol, max(0, len(lines[clicked_line]) - 1))
                # Double click in right pane to enter viewer mode
                elif bstate & curses.BUTTON1_DOUBLE_CLICKED:
                    if mx > left_w and not viewer_mode and focused.path.is_file():
                        viewer_mode = True
                        viewer_cursor_line = 0
                        viewer_cursor_col = 0
                        viewer_scroll_offset = 0
            except:
                pass  # Ignore mouse errors
            continue

        # Handle viewer mode navigation
        if viewer_mode:
            preview_text = preview.get("text", "") if isinstance(preview, dict) else preview
            lines = preview_text.splitlines() if preview_text else []
            max_line = max(0, len(lines) - 1)
            visible_lines = h - 3  # Account for header and status bar

            # Down: j, down-arrow, Ctrl-n
            if ch in (curses.KEY_DOWN, ord('j'), 14):  # 14 = Ctrl-n
                viewer_cursor_line = min(viewer_cursor_line + 1, max_line)
                # Auto-scroll if cursor goes off screen
                if viewer_cursor_line >= viewer_scroll_offset + visible_lines:
                    viewer_scroll_offset = viewer_cursor_line - visible_lines + 1
            # Up: k, up-arrow, Ctrl-p
            elif ch in (curses.KEY_UP, ord('k'), 16):  # 16 = Ctrl-p
                viewer_cursor_line = max(viewer_cursor_line - 1, 0)
                # Auto-scroll if cursor goes off screen
                if viewer_cursor_line < viewer_scroll_offset:
                    viewer_scroll_offset = viewer_cursor_line
            # Right: l, right-arrow, Ctrl-f
            elif ch in (curses.KEY_RIGHT, ord('l'), 6):  # 6 = Ctrl-f
                # Move cursor right
                if viewer_cursor_line < len(lines):
                    line_len = len(lines[viewer_cursor_line])
                    viewer_cursor_col = min(viewer_cursor_col + 1, max(0, line_len - 1))
            # Left: h, left-arrow, Ctrl-b
            elif ch in (curses.KEY_LEFT, ord('h'), 2):  # 2 = Ctrl-b
                if viewer_cursor_col > 0:
                    viewer_cursor_col = max(viewer_cursor_col - 1, 0)
                else:
                    # Exit viewer mode on left arrow at column 0
                    viewer_mode = False
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
                    # Clear search state
                    file_search_mode = False
                    file_search_query = ""
                    file_search_matches = []
                    file_search_current_idx = -1
            # Ctrl-a: beginning of line
            elif ch == 1:  # Ctrl-a
                viewer_cursor_col = 0
            # Ctrl-e: end of line
            elif ch == 5:  # Ctrl-e
                if viewer_cursor_line < len(lines):
                    viewer_cursor_col = max(0, len(lines[viewer_cursor_line]) - 1)
            # Ctrl-v: page down
            elif ch == 22:  # Ctrl-v
                viewer_cursor_line = min(viewer_cursor_line + visible_lines, max_line)
                viewer_scroll_offset = min(viewer_scroll_offset + visible_lines, max(0, max_line - visible_lines + 1))
            # b: Jump back
            elif ch == ord('b'):
                if jump_stack:
                    prev_path, prev_line, prev_col, prev_nav_cursor = jump_stack.pop()
                    # Navigate to the file
                    if prev_path != fpath:
                        _, cursor = find_node_in_tree(root, prev_path)
                        visible = build_visible(root)
                        # Scroll so cursor is visible
                        visible_rows = h - 2
                        if cursor >= nav_scroll_offset + visible_rows:
                            nav_scroll_offset = cursor - visible_rows + 1
                        elif cursor < nav_scroll_offset:
                            nav_scroll_offset = cursor
                        focused = visible[cursor]
                        fpath = focused.path
                        if fpath not in preview_cache:
                            preview_cache[fpath] = read_preview(fpath)
                        preview = preview_cache[fpath]
                    # Position viewer cursor
                    viewer_cursor_line = prev_line
                    viewer_cursor_col = prev_col
                    # Ensure visible
                    if viewer_cursor_line < viewer_scroll_offset:
                        viewer_scroll_offset = viewer_cursor_line
                    elif viewer_cursor_line >= viewer_scroll_offset + visible_lines:
                        viewer_scroll_offset = viewer_cursor_line - visible_lines + 1
            # /: Start search
            elif ch == ord('/'):
                file_search_mode = True
                file_search_query = ""
                file_search_matches = []
                file_search_current_idx = -1
            # *: Search for word under cursor
            elif ch == ord('*'):
                if viewer_cursor_line < len(lines):
                    word = get_word_under_cursor(lines[viewer_cursor_line], viewer_cursor_col)
                    if word:
                        preview_text = preview.get("text", "") if isinstance(preview, dict) else preview
                        file_search_query = word
                        file_search_matches = find_matches_in_text(preview_text, word)
                        # Find the next match after current cursor position
                        file_search_current_idx = -1
                        for i, (match_line, match_col) in enumerate(file_search_matches):
                            if match_line > viewer_cursor_line or (match_line == viewer_cursor_line and match_col >= viewer_cursor_col):
                                file_search_current_idx = i
                                break
                        # If no match found after cursor, wrap to first match
                        if file_search_current_idx == -1 and file_search_matches:
                            file_search_current_idx = 0
                        # Jump to match
                        if file_search_matches and file_search_current_idx >= 0:
                            match_line, match_col = file_search_matches[file_search_current_idx]
                            viewer_cursor_line = match_line
                            viewer_cursor_col = match_col
                            # Ensure visible
                            if viewer_cursor_line < viewer_scroll_offset:
                                viewer_scroll_offset = viewer_cursor_line
                            elif viewer_cursor_line >= viewer_scroll_offset + visible_lines:
                                viewer_scroll_offset = viewer_cursor_line - visible_lines + 1
            # n: Next match
            elif ch == ord('n'):
                if file_search_matches and file_search_current_idx >= 0:
                    file_search_current_idx = (file_search_current_idx + 1) % len(file_search_matches)
                    match_line, match_col = file_search_matches[file_search_current_idx]
                    viewer_cursor_line = match_line
                    viewer_cursor_col = match_col
                    # Ensure visible
                    if viewer_cursor_line < viewer_scroll_offset:
                        viewer_scroll_offset = viewer_cursor_line
                    elif viewer_cursor_line >= viewer_scroll_offset + visible_lines:
                        viewer_scroll_offset = viewer_cursor_line - visible_lines + 1
            # N: Previous match
            elif ch == ord('N'):
                if file_search_matches and file_search_current_idx >= 0:
                    file_search_current_idx = (file_search_current_idx - 1) % len(file_search_matches)
                    match_line, match_col = file_search_matches[file_search_current_idx]
                    viewer_cursor_line = match_line
                    viewer_cursor_col = match_col
                    # Ensure visible
                    if viewer_cursor_line < viewer_scroll_offset:
                        viewer_scroll_offset = viewer_cursor_line
                    elif viewer_cursor_line >= viewer_scroll_offset + visible_lines:
                        viewer_scroll_offset = viewer_cursor_line - visible_lines + 1
            # y: Copy full path to clipboard
            elif ch == ord('y'):
                copy_to_clipboard(str(fpath))
            # d: Jump to definition
            elif ch == ord('d') and fpath.suffix == '.py':
                # Get word under cursor
                if viewer_cursor_line < len(lines):
                    word = get_word_under_cursor(lines[viewer_cursor_line], viewer_cursor_col)
                    if word:
                        # Try to jump to definition
                        result = jump_to_definition(fpath, viewer_cursor_line, viewer_cursor_col)
                        if result:
                            target_path, target_line, target_col = result
                            # Push current position onto jump stack
                            jump_stack.append((fpath, viewer_cursor_line, viewer_cursor_col, cursor))
                            # Navigate to target
                            if target_path != fpath:
                                _, cursor = find_node_in_tree(root, target_path)
                                visible = build_visible(root)
                                # Scroll so cursor is visible
                                visible_rows = h - 2
                                if cursor >= nav_scroll_offset + visible_rows:
                                    nav_scroll_offset = cursor - visible_rows + 1
                                elif cursor < nav_scroll_offset:
                                    nav_scroll_offset = cursor
                                focused = visible[cursor]
                                fpath = focused.path
                                if fpath not in preview_cache:
                                    preview_cache[fpath] = read_preview(fpath)
                                preview = preview_cache[fpath]
                            # Position viewer cursor
                            viewer_cursor_line = target_line
                            viewer_cursor_col = target_col
                            # Ensure visible
                            if viewer_cursor_line < viewer_scroll_offset:
                                viewer_scroll_offset = viewer_cursor_line
                            elif viewer_cursor_line >= viewer_scroll_offset + visible_lines:
                                viewer_scroll_offset = viewer_cursor_line - visible_lines + 1
            # ESC starts Meta key sequences
            elif ch == 27:  # ESC - need to check next char
                stdscr.nodelay(True)
                next_ch = stdscr.getch()
                stdscr.nodelay(False)
                if next_ch == ord('v'):  # Meta-v: page up
                    viewer_cursor_line = max(viewer_cursor_line - visible_lines, 0)
                    viewer_scroll_offset = max(viewer_scroll_offset - visible_lines, 0)
                elif next_ch == ord('<'):  # Meta-<: beginning of buffer
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
                elif next_ch == ord('>'):  # Meta->: end of buffer
                    viewer_cursor_line = max_line
                    viewer_cursor_col = 0
                    viewer_scroll_offset = max(0, max_line - visible_lines + 1)
                elif next_ch == -1:  # Just ESC alone, exit viewer mode
                    viewer_mode = False
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
                    # Clear search state
                    file_search_mode = False
                    file_search_query = ""
                    file_search_matches = []
                    file_search_current_idx = -1

        # Handle navigation mode
        else:
            # p: Enter file search mode
            if ch == ord('p'):
                search_mode = True
                search_query = ""
                search_matches = []
                search_selected = 0
            # y: Copy full path to clipboard
            elif ch == ord('y'):
                copy_to_clipboard(str(focused.path))
            # Down: j, down-arrow, Ctrl-n
            elif ch in (curses.KEY_DOWN, ord('j'), 14):  # 14 = Ctrl-n
                cursor = min(cursor+1, len(visible)-1)
                # Auto-scroll if cursor goes off screen
                visible_rows = h - 2
                if cursor >= nav_scroll_offset + visible_rows:
                    nav_scroll_offset = cursor - visible_rows + 1
                # Reset viewer state when changing files
                viewer_cursor_line = 0
                viewer_cursor_col = 0
                viewer_scroll_offset = 0
                # Clear search state
                file_search_mode = False
                file_search_query = ""
                file_search_matches = []
                file_search_current_idx = -1
            # Up: k, up-arrow, Ctrl-p
            elif ch in (curses.KEY_UP, ord('k'), 16):  # 16 = Ctrl-p
                cursor = max(cursor-1, 0)
                # Auto-scroll if cursor goes off screen
                if cursor < nav_scroll_offset:
                    nav_scroll_offset = cursor
                # Reset viewer state when changing files
                viewer_cursor_line = 0
                viewer_cursor_col = 0
                viewer_scroll_offset = 0
                # Clear search state
                file_search_mode = False
                file_search_query = ""
                file_search_matches = []
                file_search_current_idx = -1
            # Right: l, right-arrow, Ctrl-f, space
            elif ch in (curses.KEY_RIGHT, ord('l'), ord(' '), 6):  # 6 = Ctrl-f
                if focused.is_dir:
                    if not focused.expanded:
                        toggle_expand(focused)
                    else:
                        # move into first child if already expanded
                        idx = cursor
                        if idx+1 < len(visible) and visible[idx+1].depth == focused.depth+1:
                            cursor = idx+1
                            # Auto-scroll if cursor goes off screen
                            visible_rows = h - 2
                            if cursor >= nav_scroll_offset + visible_rows:
                                nav_scroll_offset = cursor - visible_rows + 1
                elif focused.path.is_file():
                    # Enter viewer mode for files
                    viewer_mode = True
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
            # Left: h, left-arrow, Ctrl-b
            elif ch in (curses.KEY_LEFT, ord('h'), 2):  # 2 = Ctrl-b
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
                        # Auto-scroll if cursor goes off screen
                        if cursor < nav_scroll_offset:
                            nav_scroll_offset = cursor
                        # Clear search state
                        file_search_mode = False
                        file_search_query = ""
                        file_search_matches = []
                        file_search_current_idx = -1
            # Ctrl-v: page down
            elif ch == 22:  # Ctrl-v
                visible_rows = h - 2
                cursor = min(cursor + visible_rows, len(visible) - 1)
                # Scroll so cursor is visible
                if cursor >= nav_scroll_offset + visible_rows:
                    nav_scroll_offset = cursor - visible_rows + 1
                viewer_cursor_line = 0
                viewer_cursor_col = 0
                viewer_scroll_offset = 0
                # Clear search state
                file_search_mode = False
                file_search_query = ""
                file_search_matches = []
                file_search_current_idx = -1
            # ESC starts Meta key sequences
            elif ch == 27:  # ESC - check next char
                stdscr.nodelay(True)
                next_ch = stdscr.getch()
                stdscr.nodelay(False)
                if next_ch == ord('v'):  # Meta-v: page up
                    visible_rows = h - 2
                    cursor = max(cursor - visible_rows, 0)
                    # Scroll so cursor is visible
                    if cursor < nav_scroll_offset:
                        nav_scroll_offset = cursor
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
                    # Clear search state
                    file_search_mode = False
                    file_search_query = ""
                    file_search_matches = []
                    file_search_current_idx = -1
                elif next_ch == ord('<'):  # Meta-<: beginning
                    cursor = 0
                    nav_scroll_offset = 0
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
                    # Clear search state
                    file_search_mode = False
                    file_search_query = ""
                    file_search_matches = []
                    file_search_current_idx = -1
                elif next_ch == ord('>'):  # Meta->: end
                    cursor = len(visible) - 1
                    visible_rows = h - 2
                    nav_scroll_offset = max(0, len(visible) - visible_rows)
                    viewer_cursor_line = 0
                    viewer_cursor_col = 0
                    viewer_scroll_offset = 0
                    # Clear search state
                    file_search_mode = False
                    file_search_query = ""
                    file_search_matches = []
                    file_search_current_idx = -1
                # else: ESC alone does nothing in nav mode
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

    # Cleanup
    fs_watcher.stop()

def main_wrapper():
    """Entry point for installed script"""
    curses.wrapper(main)

if __name__ == "__main__":
    main_wrapper()

