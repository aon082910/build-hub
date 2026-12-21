# Build-Hub design rules

Read this before you change `buildhub/web/static/app.css` or the templates in `buildhub/web/templates/`. It is short on purpose. If a change needs something this file does not cover, add the rule here first, then build it.

## Reference

**Octopart** (octopart.com: the search results page and a part's page). Octopart does the job Build-Hub does: one search across many distributors, each part shown with a table of offers, stock and price breaks. Values below come from Octopart's live search page for "esp32" (its Tailwind styles and a 1920px screenshot), read on 2026-12-20. Build-Hub should feel like that:

- A white header with a 1px rule under it: the name on the left, one long search box with a square teal search button, a few plain text links on the right.
- A light gray page (`#f3f4f6`). Content sits in white boxes with a 1px gray border and square-ish 4px corners.
- Each result is a white box with a 4px teal rule across its top. The part name is a large teal link, the price sits next to it, the description is small gray text under it.
- Offer tables are the heart of the page: a plain header row, zebra rows (white and light gray), numbers right-aligned, prices as teal links.
- One brand color, our own teal `#0b6e7c`, for the main button, links and the current item. Text is near-black `#303336`.
- Secondary buttons are white with a gray border and dark text, like "Datasheet" and "Add to BOM".
- Tabs are text with a 2px underline under the current one ("Price & Availability").

What we change on purpose:

- No Inter webfont. Build-Hub loads nothing from outside the box, so it asks for `Inter` first (installed on some machines) and falls back to system fonts.
- Octopart's input border (`#d0d5dd`, 1.5:1) fails WCAG AA for controls (3:1). Inputs use `--control` (`#8c96a2`, 3:1), the same gray as Octopart's secondary button border.
- Build-Hub keeps a dark mode (it follows the system setting). Octopart has none; the dark values below keep the same roles.
- Search results stay a grid of cards on wide screens (Build-Hub matches photos across sites, so the picture matters), but each card gets a teal top rule and white box.
- No Octopart logo, main color, name or wording. Build-Hub keeps its own name and mark.

## Colors

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#f3f4f6` | `#16181b` | Page background. |
| `--panel` | `#ffffff` | `#1e2124` | Boxes, cards, tables, header. |
| `--zebra` | `#f6f7f9` | `#23272b` | Every second table row, table header row, quiet fills. |
| `--line` | `#e1e4e8` | `#30353a` | Box borders, rules between rows. Not for controls. |
| `--control` | `#8c96a2` | `#757d87` | Borders of inputs, selects and secondary buttons. 3:1 or more. |
| `--ink` | `#303336` | `#e6e8eb` | Body text and titles. |
| `--ink-soft` | `#5f6670` | `#9aa3ad` | Help text, descriptions, meta, table header text. 5.3:1 on gray. |
| `--accent` | `#0b6e7c` | `#0f7683` | Main button, search button, current-tab underline, result top rule. White text on it 5:1. |
| `--accent-ink` | `#ffffff` | `#ffffff` | Text on `--accent`. |
| `--link` | `#0b6e7c` | `#55c2d0` | Links, part names, prices in offer tables. |
| `--ok-bg` / `--ok-ink` | `#e7f4ee` / `#2f6b50` | `#163126` / `#5fbf8f` | Good: best price, in stock, savings. Octopart's green `#3a7e60`, darkened for text on the tint. |
| `--warn-bg` / `--warn-ink` | `#fff4e0` / `#8a5300` | `#33260e` / `#f0bf6a` | Needs a forwarding agent, missing line. |
| `--best` | `#eef6f1` | `#17271f` | Background of the cheapest offer row. |

## Fonts

- One family: `Inter, "Helvetica Neue", -apple-system, "Segoe UI", Roboto, Arial, sans-serif`, 14px body, line height 1.5.
- Page titles (`h1`): 22px, weight 600. The home page title is 28px.
- Part names on result cards: 14px weight 600 in `--link`. On the part page: 22px weight 600 in `--ink`.
- Section titles (`h2`, `.section-head`): 16px, weight 600.
- Table header text: 12.5px, weight 500, normal case, `--ink-soft`. (Octopart's headers are not capitals.)
- Numbers: tabular figures, right-aligned.
- Code and parts lists: `ui-monospace, SFMono-Regular, Consolas, monospace`.

## Spacing and shape

- Base unit 4px. Page side padding 20px. Boxes 16px inside, 16px apart.
- Corners: 4px on boxes, cards, inputs and buttons. Pills (chips, tags, facets) are 999px.
- No shadows, except the open Categories menu (one small shadow so it lifts off the page).
- Header 60px tall.

## Panels

- A box (`.panel`, `.catcard`, `.stat`, `.sidebar`, `.pricebox`) is `--panel` with a 1px `--line` border and 4px corners.
- A result card (`.card`) and the part's price box get a 4px `--accent` rule across the top, like Octopart's result boxes. Hover deepens the card border to `--control`; no shadow.
- Stat tiles: the number 20px weight 600, the label 12.5px `--ink-soft`.

## Tables

- `.table` sits in a white box with a 1px `--line` border and 4px corners.
- Header row: `--panel` background, 12.5px weight 500 `--ink-soft`, normal case, a 1px `--line` rule under it.
- Body rows: 10px 12px padding, no rules between rows, zebra (`--panel` then `--zebra`). The cheapest row uses `--best`. Rows that need an agent or are missing use `--warn-bg`.
- Prices and quantities right-aligned with tabular figures. Prices in offer tables are `--link`.

## Forms and buttons

- Inputs and selects: `--panel` background, 1px `--control` border, 4px corners, 8px 10px padding, 14px text. Focus: 2px `--accent` outline.
- The header search: one long input joined to a square `--accent` button with the word "Search".
- Main button (`.btn-primary`, the search button, "Price it", "Apply filters"): `--accent` with white text, 4px corners, weight 600. One per view.
- In tables, only the cheapest row (`.row-best`) keeps a teal button ("Buy"). The same button on other rows, and repeated row actions like "Merge", look secondary with `--link` text.
- Secondary button (`.btn`): `--panel`, 1px `--control` border, `--ink` text, weight 500. Hover: `--zebra` background.
- Quiet button (`.btn-quiet`): no border, `--link` text.

## Tags

- Chips and tags are small pills: 12px, 2px 8px padding, tinted background with matching text: `--ok-bg/--ok-ink`, `--warn-bg/--warn-ink`, `--zebra/--ink-soft` for neutral.
- Facets are pills with a 1px `--line` border; the chosen one has a `--accent` border and `--link` text.

## Words in the UI

- Keep the current words: "Search", "Image search", "Bulk", "Admin", "Account", "Price it". Sentence case everywhere, no capitals for effect.
- Name sources by their own names (AliExpress, LCSC). Never say "Octopart".

## Do not

- Do not load webfonts, icon fonts or scripts from outside the container.
- Do not add shadows to boxes or cards.
- Do not use uppercase table headers.
- Do not use `--line` for control borders; it is too light for a control.
- Do not add a second brand color. Green and amber are for states only.
