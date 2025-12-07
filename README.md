# nen

A fast terminal-based file browser and code navigation tool. nen is inspired by nnn but less feature rich and has a different focus. If you want a general terminal based file browser, https://github.com/jarun/nnn is the way to go. If you want a tool that is a little bit like a terminal based, read-only version of vscode, nen might work for you. 

nen has a split view, tree on the left, current file on the right. It prioritises Python at this time.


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
