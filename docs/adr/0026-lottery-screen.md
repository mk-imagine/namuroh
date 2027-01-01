# ADR 0026: The lottery calculator's screen, its curve and its states

**Status:** Accepted (2026-12-30). Proposed 2026-12-30. **Revised 2026-12-31** (proposed and accepted the same day): the notice is short, and what else it said stands where it applies; slice 3 opens the page with a card for each game (#201). **Revised 2027-01-01** (proposed and accepted the same day): the worked example is written again each January, since a new tax year now applies by its date (#201). **Revised again 2027-01-01** (proposed and accepted the same day): what the cards show, their states and their link into the calculator (12); and the calculator starts at the game's current jackpot, not at $1 billion (2) (#201).
**Spike:** none in the repository. A static mockup in the site's look, with the numbers computed from ADR 0025's formulas (Evidence).
**Revises:**
- ADR 0025: §3's sentence on the rate, and its break-even, which stops where the estimate meets its limit; §4's answers, which gain the fields the screen shows, and the payout's equal rate, given only for a given cash value.
- ADR 0019: `/lottery` is a pre-rendered route, and its file holds a worked example.
- ADR 0023: `layout.css` gives `#lottery` the wide frame.

**Contract:** `contracts/lottery`. `/value`, `/curve` and `/payout` aren't in it yet; what the screen reads from them is in 8.
**Issue:** #201.

## Context

Stage 4's second slice shows the lottery calculator at `/lottery`. It has a pre-rendered shell (ADR 0019), with the data loaded in the browser from ADR 0025's public reads. It will be embeddable in pages later. The CSP is `default-src 'self'`: no inline style and no third-party script. The styles follow ADR 0023's tokens and layers.

The page is a demonstration of why playing the lottery is a net loss. Its point has two parts, and both have to reach a visitor who knows no statistics, within a few seconds:
- what a dollar spent gives back, on average;
- that a huge jackpot doesn't change that, because more people play and share it.

ADR 0025 asks for the notice with a helpline line, a game picker, a jackpot with its curve, the tiers' table, the payout comparison, the estimated tickets with the chance of sharing, and other income kept out of the screen's address.

Undecided were:
1. the order of the page;
2. the inputs, and what the address keeps;
3. the curve, and how it's drawn;
4. the tables, and the words for the estimate;
5. the notice's place;
6. the states;
7. how often the API is called;
8. what the screen needs from the answers.

## Decision

### 1. The order: the point in words, the notice, then the numbers

| | On a phone, top to bottom | From 64rem up |
|---|---|---|
| 1 | The heading and one sentence: the point, with no number | Left, beside the notice |
| 2 | The notice, with the helpline line | Right |
| 3 | The cards: what a ticket gives back right now (12) (revision 2027-01-01, #201) | Side by side |
| 4 | "Try any jackpot": the calculator's own heading, and a sentence (revision 2027-01-01, #201) | Full width |
| 5 | The answer: "60¢ back, on average, for every $1 spent, after federal tax" | Left column |
| 6 | The choices | Left column, under the answer |
| 7 | The curve, and its table | Right column, beside 5 and 6 |
| 8 | The tiers' table | Left |
| 9 | The payout comparison | Right |
| 10 | What the numbers assume | Full width |

- **The heading states the finding:** "Why a lottery ticket loses money". The sentence under it says why a bigger jackpot helps little. ADR 0025 puts the notice above the numbers, so the words carry the point until the numbers come.
- **The answer** is one large figure, then a bar of the dollar in three parts: smaller prizes 14.4¢, the jackpot 45.1¢, not given back 40.5¢. Beside it: the odds of the jackpot, how many plays in 100 win nothing, the other tickets, the chance of sharing, and the return before tax.
- **The answer comes before the choices,** so it stays in view above the field while a phone's keyboard is open.
- **"Lottery" joins the top bar.**

*Considered:*
- **the choices first,** as quake watch has its filters: the first thing seen would be a form.
- **the curve first:** the whole argument in one picture, but it takes a visitor used to charts.
- **a neutral heading,** "Lottery calculator": it's the tab's title and the bar's link instead.

### 2. The choices

| Input | Shown | Default | How it's given |
|---|---|---|---|
| Game | at once | Powerball | a select |
| Jackpot | at once | **the game's current one; with none, $1 billion** (revision 2027-01-01, #201) | typed, in millions; or one of five buttons: the current one, then $500 million, $1, $1.5 and $2 billion |
| Other tickets | under "More choices" | the estimate, shown in the empty field | typed, in millions; 0 is no one else playing |
| Cash value | under "More choices" | the current jackpot's own; for any other, computed at the rate | typed, in millions |
| Interest rate | under "More choices" | 5%, labeled as an assumption | a select, whole percents from 2 to 8 |
| Filing | under "More choices" | single | a select |
| Other income | under "More choices" | 0 | typed, in whole dollars |
| Power Play | under "More choices" | off | a checkbox, labeled "Not sold in California" |

- **The jackpot starts at the game's current one, with its real cash value** (revision 2027-01-01, #201), from the same answer as the cards (12). The page opens on the draw a visitor could play next, and the calculator agrees with the card. It started at $1 billion before, the size at which many expect a ticket to be worth it: that's one press away.
  - **With no current jackpot, it starts at $1 billion,** and the line under "Try any jackpot" says so: the switch is off, the game's next jackpot isn't in yet, or the request failed or took more than 3 s. The answer usually takes a few tenths of a second, and no number shows while it's awaited. The calculator's own requests can only follow it, and their line for a slow answer comes 5 s after that. An answer that comes after the 3 s is for the cards and the button: the numbers shown don't change by themselves.
  - **Another game brings its own current jackpot** while the one chosen is current. A jackpot typed or picked stays.
  - **A cash value goes with its jackpot,** whoever gave it. Another jackpot, typed or picked, clears it, and it's computed at the rate again: left in place, the answer would be wrong. The hint under the field says so. *Considered, for one the visitor typed:* keeping it. "More choices" is often closed, so nothing would show why the answer was wrong, and a large one would refuse every smaller jackpot. Typing it again takes a moment.
  - **With a cash value given, the rate moves only the curve and what the payments are worth,** not the answer. That's now so from the start, so the rate's hint says it.
  - **The current jackpot is the first button,** on a row of its own, so there's a way back. With none there's no button.
  - **"Today's" is said only while it's true,** in the answer's heading, on the button and in the line under "Try any jackpot". Once the draw's sales have closed, when the next jackpot isn't in yet, and past 36 hours, it's "the latest". The live region says neither, so nothing is read out again when that changes.
- **Typing in millions** saves counting zeros on a phone. The field opens the number keypad (`inputmode="decimal"`), takes commas and a decimal point, and says the amount back in words: "That's $1 billion."
- **What's typed is parsed, never passed on:** to whole dollars, checked against the contract's range, and sent as a plain integer (ADR 0008, rule 6). A value out of range is refused under the field, and nothing is sent.
- **"More choices" is a `<details>`,** so it opens from the keyboard and with no script of its own.
- **The option comes from the rules' answer,** with its label from `sold_in_california`. Mega Millions has none to offer: its multiplier is in every play.
- **Not offered:** `on` (the rules of a past date) and `winners` (the payout is for one winner, since the answer already counts sharing). So the Megaplier, which ended in 2025, never appears.

**The address** holds the contract's names and units, with defaults left out, but for the jackpot: `/lottery?game=mega-millions&jackpot=1500000000`.
- **An address with no jackpot means the current one:** a plain `/lottery`, or `/lottery?game=mega-millions` (revision 2027-01-01, #201). Once the visitor changes anything, the address carries the jackpot the numbers are for, $1 billion too, and its cash value if it has one. So a shared link shows on any later day what its sender saw, which was the reason for a start that never changed. What changes nothing, such as a refused number, leaves the address plain. A cash value with no jackpot isn't valid, since it would go with another one tomorrow. A link shared before this revision that left out the $1 billion now opens at the current jackpot.
- It keeps `game`, `jackpot`, `tickets`, `option`, `cash`, `rate` and `filing`. A change replaces the history entry. A value that isn't valid falls back to its default, and the status line says so.
- **Other income is never written to it.** One function builds the address, and its type has no income. A line under the field says that a shared link doesn't carry it. An address that arrives with `income` is ignored and rewritten without it.
- **A request with other income is sent with `cache: "no-store"`,** and so are its answers: they're `public, max-age=300`, so the browser would otherwise keep the income, inside the request's address, in its cache on disk.

*Considered:*
- **a slider for the jackpot:** imprecise under a thumb, and it asks for an answer at every step.
- **every input shown:** eight fields before the point.
- **the last choices kept in the browser's storage:** ADR 0025 allows it later. The address already does it for a link.
- **no rate at all,** only a cash value: one field less, but the answer depends on the rate (8), so it's better seen and changeable.

### 3. The curve

- **Two lines, after tax:** "With other people playing, as we estimate", thick, in the accent color; and "If no one else played", thin, in ink. The gap between them is shaded: it's what sharing takes.
- **The $1 line** is drawn across and named: "$1: what you paid".
- **Where the data ends:** past `fitted_jackpot_max`, the first line is dashed, and the caption says why. Nothing else is dashed.
- **The range is fixed:** $60 million to $2.04 billion, the largest jackpot so far, at 100 points, so every point is a round $20 million. For a larger typed jackpot, the answer stands with no dot on the curve, and a line says no jackpot has been that large.
- **The curve is always the estimate,** whatever number of tickets is typed. `/curve` applies a given `tickets` to every jackpot, and 45 million tickets at $2 billion would show a return of $1.05. Tickets typed move the answer and its dot alone. A given cash value does the same, since `/curve` takes none.
- **Before tax,** in words: the caption gives the jackpot at which it would pay back, $1.21 billion for Powerball, and the answer gives its own.
- **A pointer or a tap** moves the dots to the nearest point, and the line of text above the plot gives its two values. It returns to the chosen jackpot afterward.
- **The text alternative:** `role="img"` with a sentence computed from the answer (the start, the peak, the break-even), and a table under the curve that everyone sees: $100 million, $500 million, $1, $1.5 and $2 billion, with the other tickets, the chance of sharing and both returns. The curve takes no focus.

**How it's drawn: inline SVG from the app's own components, with no library,** as quake watch's map.
- The plot stretches to its width (`preserveAspectRatio="none"`), and its lines keep their thickness (`vector-effect`).
- Its labels are HTML text in CSS grids over equal steps, so they keep their size on a phone and need no `style` attribute.

*Considered:*
- **a chart library:** the app has none. It would be weighed against the CSP and the bundle (ADR 0023), for two lines.
- **a switch between before and after tax:** it adds a state whose message is the reverse of the page's. The numbers are there without it.
- **a band for the estimate's range:** `/curve` doesn't give one.
- **an image drawn at build time:** it couldn't follow the choices or the night's colors.

### 4. The tables, and the estimate's words

- **The tiers' table keeps four columns at 390 px:** match, prize, odds, and what each gives back per $1 after tax, to a tenth of a cent. Its caption says "Prizes outside California", from `prizes_apply`, and that California's come from a pool. *Considered:* a card per tier, nine cards long; and a table that scrolls sideways, which hides the last column, the one that matters.
- **The payout:** two columns, cash now and 30 yearly payments, by before tax, tax, what's kept, when, and what it's worth today. All 30 payments sit in a `<details>`.
  - **With the cash value computed, the two always tie:** it's the payments' worth at the same rate. The screen says so and asks for the draw's real cash value. Only with one given does it show the rate at which the two are equal.
- **The estimate, in plain words,** beside the number: "About 45 million, our estimate. No lottery publishes the number. It's likely between 34 and 63 million: 8 draws in 10 have been that close to the estimate." At $1 billion and up it adds: "there have been few draws, so it can be further off."
- **Above $1,** the words change with the number: "$1.12 back … more than it costs". Then a line says which choice did it, and what the estimate gives instead. The page never hides such an answer.
- **Cents under a dollar,** dollars and cents from there.

### 5. The notice and the helpline

- **ADR 0025 §7's text, word for word,** in the shell, above the numbers, in `notice.css`'s disclaimer style. It's short (revision 2026-12-31, #201): what else its first version said stands where it applies, in the prize table's caption, at Power Play's checkbox and under "What these numbers assume".
- **The helpline line is its last paragraph,** so it's in every embed too: "If gambling is a problem for you or someone you know, free and confidential help is available: call 1-800-GAMBLER, or text SUPPORT to 53342 (California's Office of Problem Gambling)." The number is a `tel:` link. It was read from that office's page on 2026-12-30 (Evidence), and the source and date go in the service's README.

*Considered:* the first version, whole: with the helpline, it took 333 px above the numbers on a phone 390 px wide, against 183 now (measured in the built page; revision 2026-12-31, #201). And its first sentence shown with the rest folded: a folded notice is one few open.

### 6. States

- **The shell holds a worked example for scripts off, and placeholders for scripts on** (revision 2027-01-01, #201). The example is the whole answer for Powerball at $1 billion. With scripts on, it would show and then turn into the current jackpot's number.
  - Its numbers are the service's own answers, committed as `services/app/src/lottery/example.json`. The browser test fails when they differ from the live answers, so a new fit can't leave them behind. A new tax year applies from January 1, with no pull request to carry a new example (ADR 0025, 3). From then the test compares the example with the answers for the last day of its own tax year, so it doesn't fail every pull request, and the yearly issue asks for a new example (ADR 0025, 1) (revision 2027-01-01, #201).
  - The point is there with scripts off, in a search engine that reads the file, and when the API is down. Otherwise the heading and its sentence carry it until the numbers come (1).
- **Scripts off:** the example, with a line saying that it's one, for a $1 billion jackpot, and that changing it needs JavaScript. The choices are hidden (`.needs-script`). So are the cards' placeholders, with a line of their own (12) (revision 2027-01-01, #201).
- **Loading:** placeholders until the answer comes, so no number stands under another's jackpot, and none gives way to another. While the current jackpot is awaited (2), the jackpot's field is empty and the choices are disabled. At Powerball's $1 billion the example is the answer, so it shows until the live one replaces it (revision 2027-01-01, #201).
- **After a change:** the numbers shown stay, dimmed and `aria-busy`, until the new ones come. After 5 s, a line says the calculator is slow to answer.
- **The tab coming back after 15 minutes** (12) (revision 2027-01-01, #201): a calculator nobody has touched follows the new jackpot, at the same plain address. One that was used, if only to read the curve, keeps its numbers, and its address takes their jackpot.
- **The API down, on a first visit:** `role="alert"` with Try again, over the example, named as one, at any address.
- **A change that fails, or no connection:** the last good numbers stay, and the alert names the jackpot they're for.
- **Stale:** there's no "as of" to check, since the calculator's answers change only with the rules. The cards do have one (12). The assumptions give the rules' date, the tax year and the draws behind the estimate. When the tax year is over, in UTC, and the new one isn't entered, they say so (revision 2027-01-01, #201).

*Considered:*
- **placeholders alone in the shell,** as quake watch: right for data that ages by the hour. The example's numbers change about once a year, and with scripts off it's all there is.
- **the example at the first paint for everyone,** as it was: a moment later it would turn into the current jackpot's number (revision 2027-01-01, #201).
- **the math in the browser as well:** instant and never down, but two versions of the math to keep in step.

### 7. Calls to the API

- **On typing, one round after a 400 ms pause.** Enter, leaving the field, a button or a select asks at once.
- **Only what a change touches is asked for:**

  | Change | Requests |
  |---|---|
  | The page's opening, and its tab coming back after 15 minutes (12) (revision 2027-01-01, #201) | 1: `/current`, for the cards and for where the calculator starts (2) |
  | The first load, or the game | 5: the rules, `/value`, `/curve` twice, `/payout` |
  | The jackpot or the cash value | 2: `/value`, `/payout` |
  | The other tickets | 1: `/value` |
  | Power Play | 3: `/value`, `/curve` twice |
  | The rate, the filing or other income | 4: all but the rules |

- **`/curve` is asked twice,** as estimated and with `tickets=0`.
- **An older request is aborted,** and its answer dropped if it still comes.
- **The limit:** the front door allows 600 requests a minute from one address. Typing without a stop makes at most 300, or 600 in the income field alone.

### 8. What changes in ADR 0025

- **The rate does move the conclusion.** §3 said "The rate moves the cash value, not the conclusion". With the estimated tickets, Powerball's best return after tax is 79¢ at 5% and 89¢ at 4%, but $1.02 at 3%: it passes $1 from about 3.1% down. Real cash values are well on the other side: on 2026-12-30 both games' were 41 to 42% of the advertised jackpot, a rate of 5.5% or more (Evidence), and at 5.5% the best is 75¢. So the default, 5%, flatters the ticket a little, and the conclusion holds at that day's cash values. The sentence is corrected, and the screen says this under "What these numbers assume".
- **No break-even past the estimate's limit.** The estimated tickets stop at 2,000,000,000, which Powerball's reach at a jackpot of about $3.15 billion. Past it the jackpot grows alone, and the return before tax passes $1 again near $7.45 billion, only because of the limit. The search ends where the estimate meets it. The screen's own range ends well before.
- **Fields added while the routes are unbuilt:**
  - `fitted_from` and `fitted_to` in an estimate: ADR 0025 says the fit's dates are shown, but no field holds them;
  - `fitted_jackpot_max` once on `/curve`, and the tax year on every answer with a tax.
- **The equal rate** says nothing with a computed cash value: at 3, 5 and 7% it comes out at 3.02, 5.02 and 7.02%. `/payout` leaves it out then.

### 9. Accessibility

- **Keyboard:** the order is the page's: the helpline, each card's link, the game, the jackpot, its buttons, the current jackpot's first (revision 2027-01-01, #201), "More choices" and its fields, then the payments' `<details>`. Buttons are at least 44 px high.
- **One polite live region:** after an answer settles, one sentence, such as "60 cents back for every $1 at a $1 billion jackpot; 14% chance of sharing". Never on each key, and not for the curve's pointer.
- **Problems with a field** are tied to it (`aria-invalid`, `aria-describedby`).
- **Color never stands alone:** the two lines also differ in thickness and place, and the bar's parts are named with their amounts.
- **Reduced motion:** nothing on the curve moves by itself. The dimming reads the duration tokens.
- **Reflow:** no sideways scroll at 390 or 320 px.

### 10. The tests

- **Unit, in Node:** what's typed to whole dollars, and its refusals; the address both ways, and that no input puts income in it; the requests for each change; the curve's path and its sentence, from the example.
- **Browser, scripts off:** the heading, the notice word for word, the helpline, the 60¢, the curve and the tables are visible, and the choices are hidden; no `style` attribute.
- **Browser, scripts on:**
  - the example equals the live answers;
  - typing a jackpot sends one `/value` and one `/payout`, and no `/curve`;
  - with other income filled in, the request has it, and the address, the history and the sign-in link don't;
  - 0 other tickets at $2 billion shows $1.12, with the words that explain it;
  - with the API blocked, the example shows, with the alert, and Try again recovers;
  - no sideways scroll at 390 and 320 px.
- **The start** (revision 2027-01-01, #201):
  - unit: an address with and without a jackpot, and back; a cash value going with its jackpot; and the words for the jackpot while it's today's, once its sales have closed, past 36 hours, and missing;
  - browser: one `/current` for the cards and the calculator, whose answer is the card's; no number but that one from the first frame on, with the scripts still loading too; $1 billion, and the words for it, for each way there's none, and after 3 s; what the address carries after each kind of change, and the same numbers from it another day; another game; another jackpot, over a cash value from each place one can come from; the button, at 320, 390 and 1280 px; a refresh, with the calculator untouched and in use; and sales closing on an open page, with nothing else changing.
- **The cards** (revision 2027-01-01, #201):
  - unit: a card's words, its parts' sum and its link, from an answer checked against the contract; closed sales; and past 36 hours;
  - browser: each number equals the API's, in timezones 14 hours ahead of UTC and 11 behind; the link gives the card's own answer; each state in 12; nothing moves when the cards come, nor while the calculator is used; and no sideways scroll at 320, 390 and 1280 px.

### 11. Left for later

- **Slice 3:**
  - **a card for each game opens the page** (revision 2026-12-31, #201): done, in 12 (revision 2027-01-01, #201);
  - today's jackpot, as a dot on the curve: done, since the calculator starts there (2) (revision 2027-01-01, #201). It's the chosen jackpot's dot, so it moves with another choice;
  - the last draw; California's payouts, with their source and "as of"; in the prize table's caption, which figures are California's.
- **Slice 4:** tickets, and what was spent against what was won; beside them, that ticket numbers and saved choices aren't considered secure (revision 2026-12-31, #201).
- **Embedding,** in ADR 0024's shape: `lottery game=powerball jackpot=1000000000`, read by the screen's own reader, so `income` is no option, and with no jackpot it follows the current one (revision 2027-01-01, #201). An embed holds the notice, the answer and the curve.

### 12. The cards (revision 2027-01-01, #201)

Under "What a ticket gives back right now", a card for each game that has a current jackpot, from `GET /current` (ADR 0025, 4), in the calculator's order of games.
- **The number** is what one ticket gives back on average, in dollars beside its price: "$0.50 back, on average, for a $2 ticket". It's after federal tax, for one person filing single with no other income, at the draw's real cash value and the prizes paid outside California: the calculator's own answer for that jackpot. *Considered:* the figure before tax as the large one. The calculator leads with the figure after tax, and the two would differ, so it's below, smaller.
- **Then** the calculator's bar, thinner, with the amount of each part; the jackpot and its cash value; the next draw's date, which is a calendar day, the same in every timezone; and the figure before tax.
- **Under the cards:** the source and "as of", in the visitor's own timezone, then who the tax is for, and that the smaller prizes are those paid outside California. California's own would lower the number by about 1 cent for Powerball and 3 for Mega Millions, judged from two draws of each.
- **A card's link fills in the calculator** with its jackpot and its cash value: without the second, the calculator would work out another and give another answer. Every other choice goes back to its default, other income too, which the address never holds. The view and the focus move to "Try any jackpot". The card speaks of a ticket and the calculator of a dollar, so the figures shown differ: $0.50 for a $2 ticket is 25¢ for every $1.

| State | What shows |
|---|---|
| Loading | Placeholders, also in the pre-rendered file, drawn by the card's own component, so they have its height |
| Scripts off | No placeholder; a line says that today's numbers need JavaScript and the example below doesn't |
| Old: read more than 36 hours ago, by the server's clock | A warning above the cards says how long ago |
| Sales closed, by the same clock | "Sales closed Jan 2" beside the game's name, and "Its jackpot isn't in yet" as the next draw. Both are in lines the card has anyway, so it keeps its height |
| A game with no current jackpot | No card |
| No game with one, as with the switch off | The whole section goes away, and "Try any jackpot" follows the notice |
| The request fails | An alert in the cards' place with Try again. The calculator starts at $1 billion (2), and at the current jackpot once Try again brings it, unless it's in use |

- **Nothing moves when the cards come,** open or closed. Where the answer needs another height (no games, one card on a phone, an old warning, a failure), the page below moves, unless the calculator has been used since the request: then the section keeps the placeholders' height, and the line under the cards alone says how old the jackpots are.
- **They're asked for once,** for the cards and the calculator together, and again when the tab comes back after 15 minutes. A minute's tick keeps "ago" and the closed sales right in between.
- **While the switch is off,** the placeholders show until `/current` answers, on every visit, then go away. *Considered:* no placeholders until the switch is on. The cards would then push the page down on every visit once it's on.

## Revisions to other ADRs

- **ADR 0025:** as in 8.
- **ADR 0019:** `/lottery` joins the pre-rendered routes, with its example, and with the cards' and the calculator's placeholders (revision 2027-01-01, #201).
- **ADR 0023:** `layout.css` gives `#lottery` the wide frame, as `#quakes` has. No new token.

## Evidence

The numbers come from a script that applies ADR 0025 §3 to the rows entered for slice 1. They match ADR 0025's own, and the math written since for slice 1 gives the same.

| Powerball, per $1, after tax | $500 million | $1 billion | $1.5 billion | $2 billion |
|---|---|---|---|---|
| With the estimated tickets | 38¢ | 60¢ | 75¢ | 79¢ |
| No one sharing | 39¢ | 63¢ | 87¢ | $1.12 |
| Chance of sharing | 6% | 14% | 31% | 59% |

- **The peak** is 79¢, near $1.84 billion. No one sharing, it passes $1 at $1.76 billion.
- **If the estimate is wrong:** with 1.6 times fewer tickets than estimated, the best is 89¢. To pay back at $2.04 billion, there would have to be 89 million other tickets, against 283 million estimated.
- **Mega Millions** gives back 40¢ at $1 billion, and at most 57¢ in the range. It never pays back, even before tax: the most is 88¢, near $2.8 billion.
- **Contrast, light and dark:** text at least 5.6:1; the accent line 7.5 and 8.8; the jackpot's part of the bar 3.0 and 3.7. The two lines are 18 and 16 apart in OKLab, and at least 12 with simulated color blindness. The muted color was tried for the second line and dropped: 11 and 9.
- **Size:** the curve is 3.4 KB of path data in the HTML, before compression.
- **Real cash values,** read 2026-12-30, at the rate that gives each: [Powerball](https://www.powerball.com/) $61.3 million of $146 million (42.0%, a rate of 5.5%), for that day's draw; [Mega Millions](https://www.texaslottery.com/export/sites/lottery/Games/Mega_Millions/index.html) $45.3 million of $110 million (41.2%, 5.7%), for January 1, 2027. Two draws on one day: the rate moves with interest rates.
- **The helpline:** [California's Office of Problem Gambling](https://www.cdph.ca.gov/Programs/OPG/Pages/opg-landing.aspx), read 2026-12-30: "Text 'SUPPORT' to 53342 or call 1-800-GAMBLER", with "free and confidential support".

## Consequences

- **The app's build:** `APP_ROUTES` gains `lottery`, which the pages contract already reserves; `app` and `app-render` gain `contract-lottery` in the Dockerfile, both compose files, `images.json` and CI's path filter.
- **A migration that changes a number shown by default also changes `example.json`,** in the same pull request, or CI fails. A tax year's doesn't: its example is written in January, and no test fails until it is (revision 2027-01-01, #201).
- **The yearly refit touches the app too:** the curve's end is a constant until a larger jackpot comes. The notice no longer names a tax year (revision 2026-12-31, #201).

## Not established

- **The layout in a browser.** The mockup's markup, colors and numbers were checked by script. Nothing here has been seen rendered, so the widths at 390 and 320 px are estimates.
- **The top bar with a fifth link,** and a sixth for an admin, on a phone.
- Forced-colors mode; Safari and Firefox with a stretched plot.
