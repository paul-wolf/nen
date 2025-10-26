# nen

A fast terminal-based file browser and code navigation tool.


* Add search
* Add observe fs and update view
* Add call up $EDITOR
* Refresh view when resizing window 

## Features

- Tree-based file navigation with emacs keybindings
- Syntax highlighting for Python files (tree-sitter)
- Jump-to-definition with semantic analysis (Jedi)
- Fuzzy file search with background indexing
- State persistence (remembers last viewed file)
- Viewer mode with cursor navigation

## Usage

```bash
nen [directory]
```

If no directory is provided, opens in current working directory.

## Key Bindings

### Navigation Mode
- `Ctrl-n/Ctrl-p` or `↑/↓` - Move up/down
- `→` - Expand folder or enter viewer
- `←` - Collapse folder or go to parent
- `p` - Fuzzy file search
- `Enter` - Open file in external editor
- `q` - Quit

### Viewer Mode
- `Ctrl-n/Ctrl-p` or `↑/↓` - Move cursor
- `Ctrl-f/Ctrl-b` or `→/←` - Move character
- `Ctrl-a/Ctrl-e` - Beginning/end of line
- `Ctrl-v/Meta-v` - Page down/up
- `d` - Jump to definition
- `b` - Jump back
- `←` (at column 0) - Exit viewer mode
- `q` - Quit

### Search Mode
- Type to search
- `↑/↓` - Navigate results
- `Enter` - Select file
- `ESC` - Cancel search
