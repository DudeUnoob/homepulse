# sysmon UI v2: design spec

Goal: turn the dashboard into an analytics-grade console in the spirit of Stripe's Payments analytics
(reference: `.gstack/browse-reports/stripe/overview.png`): calm, neutral, exact. One question per view,
metrics you can click to drive one big chart, and every number compared with the period before it.
It is read mostly on a phone, often at a glance, so the first screen must answer "is the machine OK?".

Constraints carried from DESIGN.md: no CDN or npm, stdlib-only backend, plain HTML/CSS/JS, the server
footprint unchanged. Fonts are vendored at `web/fonts/geist.woff2` and `web/fonts/geist-mono.woff2`
(variable weight, latin).

## What we take from which reference

- **Stripe analytics:** underline tabs, a "Key metrics" row of selectable metric cards (label, value,
  delta vs previous period) where the selected card gets an accent border and drives the big chart below;
  the chart draws the current period as a solid 2px line and the previous period as a dotted grey line;
  y-axis labels on the right, 3-4 faint gridlines, x labels only at the ends; a small legend
  ("This period", "Previous period"); generous white space; tabular figures.
- **tasteskill (system layer only):** one system (one radius family, one card recipe, one button pair,
  one hairline, one link look), spacing scale 4/8/12/16/24/32/48/64, interface 90-95% neutral with one
  accent, near-black warm ink never #000, text 16px for reading and 13px minimum anywhere, labels 13px
  weight 500 in sentence case (no tracked capitals), muted text at 4.5:1 or more, **never violet or
  lavender** (so not Stripe's purple), hover answers (cards lift 2px, buttons step and press), nothing
  fades in on scroll, everything rests under `prefers-reduced-motion`.
  Not used: its marketing-site page plan (hero, one section per screen, photographs, moments) and its
  gate, which check a company website, not an app console.
- **dataviz skill:** colour assigned by job, status colours reserved and always paired with an icon and a
  label, one axis per chart, 2px lines, crosshair + tooltip on every line chart, text in text inks, a
  table view behind every chart, dark mode selected (its own steps), not flipped.

## Tokens

```
--font: "Geist", system-ui, sans-serif;  --mono: "Geist Mono", ui-monospace, monospace;
font-variant-numeric: tabular-nums on every number.

Light (default)                      Dark (prefers-color-scheme, plus [data-theme=dark])
--bg        #f6f7f9                  #0e0f11
--surface   #ffffff                  #16181b
--ink       #1a1b1f                  #eceef1
--muted     #5d6470  (4.5:1+)        #9aa1ad
--faint     #8a919c  (axis labels)   #6b7280
--line      #e3e6ea  (hairline)      #26292e
--accent    #257de0  (blue)          #338ced
--prev      #b4bcc8  (previous-period line)  #4a5160

Status (fixed, never a series colour; always with icon + word):
--good #0a8a1f light / #0aac23 dark, --warn #b26b00 light text on #fff4e0 / #fbb315 dark,
--bad #c9302c light / #eb6263 dark.
Delta colouring: a change is good or bad *for that metric* (CPU up is bad, free space up is good).
Radius: 6 controls, 10 cards, 14 panels. Shadow: none; borders 1px --line. Selected card: 1.5px --accent border.
```

## Layout

Max width 1200, side gutter 24 desktop / 16 phone. Sticky top bar is the only sticky thing.

**Top bar (56px):** left: logo mark + hostname `homelab` and, muted, `homepulse`. Right: the
live indicator (a 6px dot + "Live", or "Reconnecting…" in --warn), then the range control.

**Range control:** segmented control `1h · 24h · 7d · 30d` and a "Compare" toggle (on by default) that
shows/hides the previous period. It applies to every chart on every tab. Remember the choice in
localStorage (try/catch).

**Health header** (always above the tabs): one sentence verdict with a status icon, big (22-24px):
- all clear: "All systems normal" (good)
- otherwise: "1 issue needs attention" (bad or warn), and beneath it each firing alert as a row: icon,
  title, detail, "since 17:47" relative ("for 2h 10m"). Pending alerts show in --warn as "Watching: …".
Under it, a quiet meta line: `Up 4h 25m · Monitor 1h 02m · Availability 99.8% (24h) · 100% (7d) · 100% (30d)`.

**Tabs** (Stripe underline style, horizontally scrollable on phone, no wrapping):
`Overview · Processes · Storage · Network · Logs & alerts · System`. Deep-link with `#processes` etc.

### Overview

1. **Key metrics:** a grid of selectable metric cards (4 columns desktop, 2 on phone). Each card: label,
   value (28px), delta vs previous period average (e.g. `+2.4 pts` or `−12%`) coloured by good/bad for that
   metric with an arrow glyph, and a tiny sparkline of the current range at the bottom.
   Cards: CPU, Memory, Swap, Load (1m), Network (rx+tx), Disk I/O (r+w), Windows C: free, Linux free.
   C: shows a red `Low` badge while its alert fires. Clicking (or Enter/Space) selects; `aria-pressed`.
2. **Big chart** for the selected metric, 320px tall desktop, 220 phone: current solid --accent 2px line with a very soft area
   fill (accent at 8%), previous period dotted --prev aligned to the same x positions; right-side y labels,
   end x labels; crosshair + tooltip showing time, this value, previous value. For "free space" metrics draw a
   dashed --bad threshold line at 10% with a direct label "Alert at 10%". Below it the legend and a "View as table"
   link that swaps the chart for a table of the points.
3. **Two columns** (stack on phone): **Availability**: a 30-day status bar like a status page, one rounded bar per
   day (up = --good, has down time = --bad proportion, paused = --line hatch, no data = empty outline), hover
   tooltip with the day's up/down/paused minutes, and the three percentages. **Watched services**: rows with
   status dot + word ("Running", "Stopped"), name, PID, "up 3h 20m".
4. **Monitor cost** line at the bottom of Overview: "sysmon itself: 0.1% CPU · 18 MB".

### Processes
Table: Process, PID, User, CPU %, Memory, Command. CPU % and Memory carry an inline 4px bar behind the number
(proportional to the max in view). Sort by clicking headers (CPU default). Command in mono, truncated to one
line with a click-to-expand. Note "Updates every 3 s while you're watching". On phone: Process / CPU / Memory
columns; tap a row to expand the rest.

### Storage
Two capacity cards side by side: Windows C: and Linux. A thick (12px) bar with used/free, big "22.1 GiB free of 237.3 GiB",
the 10% alert marker on the bar, and a free-space history chart (with compare). Then a Disk I/O chart (read and write
as two series: blue and orange, legend + direct labels) and a per-device table.

### Network
Throughput chart (rx and tx as two series, compare off for multi-series), per-interface table (interface, IP if
known, rx/s, tx/s, errors, drops); Tailscale IP highlighted; listening ports table (proto, address, port, process).

### Logs & alerts
Firing and pending alerts at top; alert history as a timeline (fire = red dot, resolve = green dot, time, title,
detail). Journal errors table: time, unit, message (mono), with a search filter and a unit filter chip row (top
units by count). Failed units (system, user) and OOM count.

### System
Key-value grid: hostname, OS, kernel, CPU model, cores, RAM, swap, boot time, WSL uptime, IPs, Tailscale IP,
pending apt updates, logged-in sessions. Then a "Monitor" card: state, sampling now (1 s while viewing,
10 s idle), own CPU and RAM, resource caps (5% CPU, 150 MB), data kept 30 days, and the **Turn off monitor**
button (secondary/danger outline, confirm dialog that says exactly what happens and that turning it back on needs
`sysmon on` in a terminal).

## Backend change (the only one)

`GET /api/history?range=<r>&period=previous` returns the window immediately before the current one, with
timestamps shifted forward by the range length so they align with the current series. For `1h` previous, read
the `minutes` table (one point per minute). Add a test. Everything else in the API stays as is; serve
`/fonts/*.woff2` as `font/woff2` with a long cache header.

## Quality bar

- Every chart has a hover crosshair + tooltip, keyboard focusable cards, visible focus ring (--accent 2px).
- No layout shift as live data streams; numbers update in place, no animation on every tick.
- Correct at 1440, 1024, 768, 390, 320 with no sideways scroll; tap targets 44px on phone.
- Light and dark both designed. Empty and loading states designed (skeleton blocks, "Collecting data — the 24h view
  fills in as minutes pass").
- Copy: sentence case, plain words, units never split from numbers, times in the viewer's locale, relative where it reads better.
- JS split into small modules if it grows past ~400 lines (`web/js/*.js`, ES modules, no build step).
