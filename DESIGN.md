# DESIGN.md - VIKI (by King AI) Design System

## 1. Visual Identity & Brand Palette (King AI Royal Emerald & Crown Gold)
- **Product Identity**: **VIKI** (by **King AI**) - Royal Emerald Green & Metallic Crown Gold AI Cockpit & Workspace.
- **Default Theme**: **Light Mode (`data-theme="light"`)** on Pearl-Sage Ivory (`#f6faf8`) with crisp pure white cards (`#ffffff`).
- **Dark Theme**: **Royal Emerald-Obsidian (`:root`)** (`#07120f` canvas, `#0d1d18` cards, `#06100d` opaque popups).
- **Layout, UX & Components**: 100% compliant with the 10-point architecture of `ui-ux-javis` (`Be Vietnam Pro` `>= 16px` reading/input floor, `<= 860px` mobile-first drawer & bottom sheets, `44px` touch targets, `(i)` popover/sheet for `> 100`-char explanations, concentric nested radii, Claude-style `24px` chat composer, Zalo-style reactions, Lucide monochrome SVGs, zero em-dashes).

## 2. Core CSS Custom Properties (`style.css`)

| Token | Light Mode (`[data-theme="light"]` - Default) | Dark Mode (`:root`) | Role |
|---|---|---|---|
| `--bg` | `#f6faf8` | `#07120f` | App canvas |
| `--bg2` | `#ffffff` | `#0d1d18` | Cards, topbar, chat composer |
| `--bg3` | `#ecf3ef` | `#142a23` | Secondary pills, table headers, pin tray |
| `--panel-solid` | `#ffffff` | `#06100d` | **100% opaque** popups, modals, bottom sheets |
| `--border` | `#d5e2dc` | `#23453a` | Standard `1px` border |
| `--accent` | `#0d7a58` | `#18b981` | **King Royal Emerald** (active borders, dots, focus) |
| `--accent-ink` | `#085e43` | `#6ee7b7` | Accessible emerald text |
| `--accent-solid` | `#096347` (`--on-accent: #ffffff`) | `#10b981` (`--on-accent: #031a11`) | Primary solid CTA button |
| `--accent2` | `#c67d0a` | `#f5b841` | **King Crown Gold** (secondary highlights & crown ring) |
| `--accent2-ink` | `#925406` | `#fde08d` | Accessible gold text |
| `--accent2-solid` | `#b4690e` (`--on-accent2: #ffffff`) | `#b4690e` (`--on-accent2: #ffffff`) | Secondary solid button (`.s-btn`) |
| `--text` / `--text2` / `--text3` | `#0d241c` / `#3f584f` / `#60786f` | `#ecf7f3` / `#b4cec4` / `#80a196` | Text hierarchy |
