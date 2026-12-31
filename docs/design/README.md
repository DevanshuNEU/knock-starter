# Knock: design rules

How Knock's pages look, behave and speak. Read this before changing anything in `web/`. The pages themselves are the
reference for what is on them, and `?` in the app lists every key on the page you are on.

`outbox.html` is an early drawing of the Outbox with made-up people. A web test compares the app's sample emails with
it, so keep the two the same. The other early drawings are not in this copy.

## What the pages are for

One user, on weekday mornings: find companies, review and approve drafts, watch replies. The number that matters is
replies per month, so replies are the loudest thing on every page.

1. **The pages never send.** Approve is the owner's click and nothing else. The sender sends on its own schedule.
2. **The pages never judge.** They show stored decisions: a posting's level, a check's result, the order of a list. If
   a page needs a judgement, the API returns it.
3. **Nothing jumps.** Skeletons take the final height. A row you act on stays where it is, relabelled, until you move
   away. Numbers use tabular figures.
4. **Keyboard first.** Every action has a key, and the mouse works everywhere too.
5. **Calm.** One neutral palette. Status colors keep their meaning and always come with a word or an icon.

## Interaction rules

- **Acting on a row never moves it under the cursor.** Approve relabels the row "Approved" in place and moves
  selection to the next draft; the row joins its new group when the list next refreshes after the cursor has left
  it. Same for Today picks and LinkedIn logs.
- **Polling, not pushing.** The Outbox polls every 15 seconds while visible (sending status and new drafts),
  other views every 60 seconds and on focus. The top bar shows "Updated 10:14". New rows arrive behind a "N new"
  pill.
- **Undo** is a Sonner toast with an Undo button and Z, for 8 seconds, for every reversible action. Toast text
  repeats the action's verb: Approve gives "Approved ...", Skip gives "Skipped ...".
- **Dialogs** only for actions that are hard to reverse or change other things: remove, close company, mark
  no-go, take off no-go, resume company, resume sending after a hard block. Destructive confirms use
  `AlertDialog` with the destructive button on the right.
- **Edits carry a revision**. A 409 shows the conflict alert; nothing is silently overwritten.
- **Every write is idempotent**: the UI sends a request id, so a double press or a retry after a timeout
  does one thing.
- **Motion:** overlays fade and scale in 120 ms; the sender dot pulses; nothing else animates. With reduced
  motion, the pulse and all transitions are off.
- Large lists (Sent, History, Backlog) are virtualized (TanStack Virtual) past 200 rows.
- **Page header** (`components/page-header.tsx`): every view opens with `PageHeader`: the
  title at 20 px with tight tracking, one muted line under it (13 px, polite live region), and an optional aside at the
  right of the title row. No view sets its own `<h1>` size.
- **Key hints**: a key hint is drawn only on a screen's one primary action and on the selected row. Every
  other key keeps working, shows in the button's tooltip and is listed in the `?` sheet (built from the keys mounted).
  A legend of keys never sits on the canvas.
- **Footer weight**: replies this month come first in the sidebar footer and are the heaviest line in it
  (replies per month is the goal); the sender, the last board read and the scorecard follow, muted.

## Shared states

| State | Looks like | Copy pattern |
|---|---|---|
| Loading | skeleton rows and blocks at final size | none |
| Empty | icon, one bold line, one line saying what to do next | "No drafts to review. Paste people ... " |
| Error (API unreachable) | red alert above the content, last loaded data kept and marked | "Cannot reach the Knock server. Nothing was changed. Showing what loaded at 10:14." |
| Stale | amber banner when a `job_run` is late or failed | "Boards last read 6 days ago. Thursday's read did not run (the Mac was asleep)." |
| Partial | one section shows a warning row with Retry; the rest works | "Evidence did not load for this company." |
| Conflict | amber alert above the editor | "This draft changed in another tab. Your edit is kept below." |
| Hard block | red strip cell plus alert | "Sending paused: Gmail said the daily limit was reached." |

## Status vocabulary and colors

One word per state, the same everywhere. Color is never the only signal: every badge has a word, most have a dot
or icon.

| Color | Meaning | Words that use it |
|---|---|---|
| Green | a person answered, or a win | Replied, Held: reply, Interested, Interviewing, Interviewed, Referral, Has sponsored, Says it sponsors, Mail server found, Open (posting), ok (board) |
| Blue | the system is working on it | Approved, Sending, Checking, Emailing, Picked |
| Amber | look at it, nothing is stopped | N warnings, Recruiter, Unknown, Guess, Unclear, Starts 2027, Waiting N days, Empty (board) |
| Red | stopped until fixed | Blocked, Bounced, Failed, Does not sponsor, Citizenship or clearance, Asked to stop, Said no, Error (board), Paused: hard block |
| Grey | waiting or finished, no action | Draft, Sent, Follow-up N of 3, Waiting, Paused (by you), Held (a held touch), Skipped, Closed, Backlog, Removed by you, Over 300 people, Not stated, Out of lane |

Posting states: Open, Closed (date and reason), Out of lane, Hidden (rule). Company states: Proposed, Picked,
Emailing, Held: reply, Paused, Backlog, Removed, Done, No-go, Closed (reason). Touch states: Draft, Blocked,
Approved, Sending, Checking, Sent, Follow-up N of 3, Replied, Bounced, Failed, Held, Paused, Skipped, Closed.

## Component inventory

| Need | shadcn/ui component | Notes |
|---|---|---|
| App shell | `Sidebar`, `SidebarInset`, `SidebarTrigger`, `Breadcrumb` | sidebar-07 style, collapsible to icons |
| Search and commands | `CommandDialog` (cmdk) | client-side index plus debounced posting search |
| Tables | `Table` with TanStack Table (the DataTable pattern), TanStack Virtual for long lists | group rows, active row, hover actions |
| Status | `Badge` with cva variants `ok`, `warn`, `bad`, `info`, `idle` | wrapped as custom `StatusBadge` |
| Buttons and keys | `Button`, `Kbd` | every action button shows its key |
| Tabs | `Tabs` | URL-synced |
| Panels | `Card`, `Separator`, `ScrollArea` | |
| Outbox split | `ResizablePanelGroup` | list width remembered |
| Groups | `Collapsible` | Outbox groups, Resolved this week |
| Messages | `Alert` | error, stale, hold, conflict, hard block |
| Confirmations | `Dialog`, `AlertDialog`, `RadioGroup` | remove, close, no-go |
| Hints | `Tooltip`, `HoverCard` | blocked Approve, size guesses, ladder signals |
| Job runs | `Popover` | from the sidebar footer |
| Toasts | `Sonner` | undo on every reversible action |
| Loading | `Skeleton` | final-size placeholders |
| Forms | `Input`, `Textarea`, `Select`, `Checkbox`, `ToggleGroup` | reason chips, reply kind |
| People | `Avatar` (initials only) | no photos |
| Row menus | `DropdownMenu` | No-go, company More |

Custom components (built from the primitives above, nothing new in look):

`RampLadder`, `SendingStrip`, `CheckList` (blocking, warnings, passed), `DraftEditor` (subject, body, live
meter), `FollowupTrack`, `ConfidenceMeter` (three bars), `RunStrip` (last board reads), `LinkedInSteps`,
`EvidenceList`, `Timeline`, `EmptyState`, `StateBanner`, `ShortcutSheet` with a `useHotkeys` hook (single keys
off in text fields, `G` chords, per-view maps registered by each route).

## Visual system

shadcn/ui new-york style, zinc base, as `mockup.css` set it first. Font: Inter, self-hosted through
`@fontsource-variable/inter` in the build (no network at runtime), `cv11` and `ss01` on, tabular figures for every
number. The notes the owner writes are the one serif exception (Serif notes, below).

### Color tokens

Depth: the canvas is `background`, cards sit one step above it, the sidebar one step below, and borders stay on
every card.

| Token | Light | Dark |
|---|---|---|
| background | #f8f8f9 | #262624 |
| foreground | #09090b | #eeece6 |
| sidebar | #f2f2f4 | #1f1e1d |
| subtle (table heads, group rows) | #f3f3f5 | #1b1a19 |
| card | #ffffff | #30302e |
| popover | #ffffff | #3a3937 |
| muted | #eeeef1 | #363533 |
| accent | #f0f0f3 | #2f2e2c |
| muted-foreground | #66666f | #b0aea5 |
| border | #e2e2e7 | #dedcd1 at 14% |
| input | #c4c4cc | #7a7770 |
| brand, ring | #5b48d9 | #a79ffb |
| brand-foreground | #ffffff | #16122e |
| primary, primary-foreground | #18181b, #fafafa | #ece9e0, #262624 |
| destructive | #dc2626 | #ef4444 |

`web/src/styles/tokens.test.ts` holds this table and checks every text pair at 4.5:1 or better (muted-foreground on
the canvas, muted, subtle, card, popover and sidebar; brand and brand-foreground on every surface it sits on) and
the focus ring at 3:1 on the canvas and on cards.

Dark theme: warm stone, not cool grey, on a warm grey canvas rather than near-black. In dark the sidebar, canvas, card and popover are
four clear lightness steps (#1f1e1d, #262624, #30302e, #3a3937), so each layer reads as its own surface, and raised
cards carry a faint light top edge (`--shadow-xs` and `--shadow-sm` in `.dark`). Text is a soft off-white (#eeece6) and the
filled button #ece9e0. The status colours are softer in dark, tuned to one visual weight (the yellow no longer outshines
the red). The violet in dark is #a79ffb so it still reads at 4.5:1 on every surface.

### Brand accent

One restrained violet (`--brand`, `--brand-foreground`). It is used only for:

1. the focus ring (`--ring` is the brand colour; controls use `focus-visible:ring-ring/70`),
2. the K tile in the sidebar header and the favicon,
3. the sidebar's current-view bar (2 px, left edge) and its icon,
4. the "knock": the K tile scales 1, .92, 1, .92, 1 over 260 ms, once on first load, and the running sender dot's
   slow ring ripple.

Nothing else is violet: no buttons, links, badges, charts or headings. Status colors keep their meaning and stay
the only other hues. The knock, the ripple and the skeleton shimmer are all off under `prefers-reduced-motion`.

### Serif notes

The text the owner writes and sends is the one place that is not Inter: the Today note, the Outbox email body (read-only
and the editor) and the Today note editor. `--font-serif: ui-serif, "New York", Georgia, serif`, 16 px, line height
1.65, at most 62ch wide, on `bg-card`.

### Chips, counts and empty states

- In dense lists the soft chips (ok, info, idle) drop their border and keep fill, word and dot. Warning and
  error chips and the outline chip keep theirs.
- The sidebar's Needs you count is neutral (`bg-muted text-foreground`). A 6 px amber dot sits beside it only while an
  open item holds up email. A small count is never red.
- Skeletons are `bg-muted/70` with a 1.4 s light sweep.
- One empty state everywhere: a 40 px `bg-muted` tile (rounded-xl) with the icon, one bold line, one line on what
  to do, and at most one key hint.
- Done's four numbers are one bordered four-cell strip, like Today's capacity row.

Status tokens (text, soft background, border, dot):

| Status | Light | Dark |
|---|---|---|
| ok | #15803d, #f0fdf4, #bbf7d0, #16a34a | #62d28f, green at 10%, green at 26%, #34c46f |
| warn | #a16207, #fefce8, #fde68a, #eab308 | #e6c25c, amber at 10%, amber at 26%, #d6a928 |
| bad | #b91c1c, #fef2f2, #fecaca, #ef4444 | #f28b8b, red at 10%, red at 28%, #ec5b5b |
| info | #1d4ed8, #eff6ff, #bfdbfe, #3b82f6 | #7fb2f5, blue at 12%, blue at 28%, #4f8fee |
| idle | #52525b, #f4f4f5, #e4e4e7, #a1a1aa | #cfcfd6, #34353f, #4a4b57, #71717a |

Muted foreground is one step darker than shadcn's zinc-500 (#71717a) in light so that secondary text passes 4.5:1
on the muted grey: light 5.4 on the canvas, 5.7 on cards, 4.9 on muted; dark 7.7, 7.2, 6.1. Brand on the canvas,
cards and muted: light 5.9, 6.2, 5.4; dark 6.6, 6.1, 5.2. Brand-foreground on brand: light 6.2, dark 6.0.

### Type scale

12 / 16 (meta, badges, table sub-lines), 13 / 18 (tables, buttons), 14 / 20 (body, default), 16 / 24 (pane
titles), 20 / 28 (page titles), 24 / 32 (company name, big numbers). Weights 400, 500, 600 only. Sentence case
everywhere; no all-caps labels.

### Spacing, radius, density

4 px grid: 4, 8, 12, 16, 20, 24, 32. Radius 8 px on cards and dialogs, 6 px on buttons and inputs, 6 px on
badges. Table rows 36 px for one line, about 52 px for two. Sidebar 240 px, top bar 48 px, Today preview 380 px,
Outbox list 400 px. Layout is built for a 1440 by 900 laptop; at 1280 it still fits; under 1100 px the sidebar
moves into a `Sheet`.

### Icons

Lucide (shadcn's default), 16 px, stroke 2. Each status has one icon used everywhere: octagon for blocked,
triangle for warnings, check for passed, reply arrow for replies, pause for paused and held, clock for waiting.

## Copy rules

- Plain words, short sentences, sentence case. Name things by what the owner does, not by tables ("Log request",
  not "Create linkedin_log").
- No em dashes or en dashes anywhere, in UI or docs. Use a comma, a colon, or two sentences. Times use "to":
  "08:30 to 16:30".
- One verb per action across button, key hint and toast: Approve, Approved. Skip, Skipped. Remove, Removed.
- Status words are the ones above, under Status vocabulary: "limit" (not cap or quota), "level", "clean day", "held",
  "follow-up 1 of 3", "role to name", "no-go", "Needs you", "backlog", "remove", "close with a reason", and the
  close reasons exactly as the app lists them.
- Errors say what happened, what did not happen, and what to do. They do not apologize.
- Never say Send on a button. Approve says it waits for the sender: "Approved. Sends after 10:55 ET."
- Times are shown in the recipient's zone with its abbreviation when it is about sending (10:42 ET), and in the owner's
  zone without one otherwise.
- Progress is plain counts in grey: "2 settled today, 3 open". No zero as a score ("5 open", not "0 settled today, 5
  open"), no percentages, no bars that empty out.
- Never "streak", "missed", "overdue", "behind" or "keep it up", and no praise ("Great job"). A finish line states the
  fact: "All settled." A waiting item says how long, in amber at most: "Waiting 11 days".
- A settled item says what was done, by whom and from where: "Size set to 34 by you, from the LinkedIn company
  page". A row that cannot be undone says so and how to change it: "Edited, locked" and "To change it, set it again
  on the company page."
- Undo's toast says what came back: "Undone. Ambergate's sponsorship question is open again."
- A reason names both sides when it is a choice: "Mark no-go if the reader is right; mark ok to keep the rules'
  reading." A suggestion from Claude says nothing happens until the owner chooses.

## Accessibility

- **Contrast** (computed, WCAG 2.1): body text 19.9:1; secondary text 5.3:1 on white, 4.8:1 on the active-row
  grey; status text on its soft background: ok 4.8, warn 4.8, bad 5.9, info 6.2, idle 7.0. In dark mode every
  pair is 5.8:1 or higher. Primary button text 17:1, destructive 4.8:1. Needs you additions (light, dark): progress
  line 5.3, 7.8; merge head name on the table head grey 19.1, 18.1, its status line 5.1, 7.4; grey fact labels and
  matching values 5.3, 7.6 (5.0, 6.7 on row hover); "Differs" and differing values 19.9, 18.7; hints in the active
  row 4.8, 6.7; amber badges 4.8, 10.6 (8.9 in the active row). One shared style is under 4.5: in dark mode a tab's
  count on the selected tab is 4.1:1 (`.tab .count` on `--input`), on every page that has tabs.
- **Focus order:** sidebar, top bar, then the view in reading order: strip, list, detail, footer actions. In the
  Outbox, Tab from the list goes to the detail's first control; Esc from the editor returns to the list row.
  Focus is always visible (a 3 px brand ring at 70%). Dialogs trap focus and return it on close.
- **Lists** are `role="listbox"` or tables with `aria-selected` on the active row; J/K moves selection and focus
  together; the selection change is announced through a polite live region ("Kenji Watanabe, Trigger.dev,
  blocked").
- **Toasts** live in a polite region; undo is reachable by key (Z) and by Tab.
- **Color is never alone:** every status has a word; run strips and the ladder have text alternatives.
- **Reduced motion:** the pulse and all transitions turn off.
- Hit targets are at least 28 px high; row actions appear on focus as well as hover.
