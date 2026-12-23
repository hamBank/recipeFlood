# Recipe Flood — Product Spec

## What it is

A recipe hub, seeded from twelve years of an Australian food blog
(<https://foobie-rcp.blogspot.com/>, "Recipe 'n stuff", 321 posts), and
extended with manual entry and AI-assisted import.

## Visibility

| Who | Can |
|---|---|
| Anyone | Browse, search and read every published recipe, including nutrition |
| Signed in (allowlisted Google account) | All of the above, plus add/edit recipes, record cooks, use AI import, and **see ingredient costs** |
| Admin | All of the above, plus delete recipes, promote/demote and delete tags, merge/delete pantry items, manage users |

Cost is the only thing hidden from the public. Nutrition is not sensitive
and is shown to everyone. Setting `PUBLIC_READ=false` puts the whole site
behind the allowlist without any code change.

### Staying signed in

A sign-in token lasts 30 days, and the session slides: once a token is past
halfway (15 days old), the next successful request made with it gets a fresh
30-day token back in an `X-Refreshed-Token` response header, which the
frontend stores in place of the old one. So anyone who uses the app at least
every couple of weeks stays signed in, while a token left unused for the full
30 days still expires. An error response never carries a fresh token, and an
inactive account gets none.

If a request made while signed in comes back **401** (the token expired, or
the account was switched off), the app drops the token and the cached user
and goes to the sign-in page with "Your session has expired"; signing in
returns to the page you were on. A token that is already dead when the app
starts just leaves you browsing as a guest, as before. A 401 with no token
sent (a refused sign-in) is an ordinary error.

## Desktop app sign-in

The desktop app can't use Google sign-in itself: Google only works from
origins registered for the client ID, and a desktop webview's origin
(`tauri://localhost` and friends) can't be. So it borrows the website:

1. The app picks a random `state`, starts a listener on a free loopback
   port, and opens `/desktop-login?port=…&state=…` in the user's normal
   browser.
2. The user signs in with Google there as usual. The page then asks
   "Sign in to the desktop app as *email*?" and only on **Continue** calls
   `POST /auth/desktop-handoff`, which returns a loopback URL carrying a
   single-use code.
3. The browser goes to `http://127.0.0.1:{port}/callback?code=…&state=…`;
   the app checks `state` and calls `POST /auth/desktop-exchange` to trade
   the code for the usual 30-day token.

Why each guard exists:

- **Explicit Continue click**: a crafted link can't silently mint a code
  for whoever happens to be signed in.
- **The backend builds the URL, host always `127.0.0.1`**: no open
  redirect, so the code can only reach a process on the user's own machine.
  Ports below 1024 are refused.
- **The token never appears in a URL**; only the code does. It is
  single-use, expires after 120 seconds, and is held in memory (so a
  server restart just means trying again).
- **Bound to `state`**: a code is useless to anything that didn't see the
  state the app generated. Redeeming with the wrong state still burns the
  code, so it can't be guessed at.
- **CORS** allows only the origins in `DESKTOP_ORIGINS`, never `*`, with
  no cookies (auth is a bearer header). `X-Total-Count` and
  `X-Refreshed-Token` are exposed so paging and the sliding session work
  cross-origin.

## A recipe

| Field | Notes |
|---|---|
| Title | Required. Also the URL slug. |
| Description | One or two sentences. Written by the AI importer when the source has none. |
| Image | Self-hosted under `/media`. Optional — see **Images** below. |
| Added date | Backdated to the original post date for imported recipes. |
| Last prepared date | Derived — the newest entry in the prepared log. |
| Prep time | Minutes. Null unless the source states it. |
| Cooking time | Minutes. Null unless the source states it. |
| Total time | Derived as prep + cooking, unless overridden (proving, chilling, marinating). |
| Servings | A number, plus a free-text note ("serves 8–10", "makes 24"). Drives per-serve cost and nutrition. |
| Storage | Free text. |
| Nutritional information | **Computed** from the master ingredient list, per recipe and per serving, with a coverage figure. Plus a free-text note. |
| Link to source | URL + a source name. |
| Ingredients | Ordered; name, amount, unit, weight in grams, optional note/group. |
| Process | Ordered list of steps. |
| Tags | Many, free-form. A curated few are **sections** — see below. |

### Cooking mode

A "Cooking mode" button on a recipe's page swaps the full detail view —
nutrition, cost, tags, source, the cooking-list widget — for just the
things worth reading with flour on your hands: ingredients you can tick
off as you go, a numbered method, and — at the bottom, out of the way
until you get there — any notes ("halved the sugar, still plenty sweet").
No photo, deliberately: a counter mid-recipe is not the moment for a hero
image. Ticked ingredients are local-only state, gone the moment you leave
cooking mode, the same way closing a paper recipe card doesn't remember
what you'd already measured. The toggle lives in the URL (`?cooking=true`)
rather than plain component state, so the view survives a reload and a
link to it (propping a phone up open to exactly this) can be shared or
bookmarked.

### Tags, and the sections among them

There is one taxonomy: tags. A recipe carries a flat list of them.

A small curated set is flagged as **sections**, and those are the site's
navigation. Everything else is a free-form label for search and for the
"more like this" chips. Whether a tag is a section is a property of the
*tag*, not of the recipe — so a recipe just lists tags, and some of them
happen to be navigation.

That split exists because neither extreme works on this collection:

- **Tags alone can't navigate.** The blog's 266 labels are 53% singletons;
  only 11 are used ten or more times, and those eleven are
  `baking, dessert, salad, chocolate, cake, warm salad, caramel, banana,
  slice, fritter, tart` — a mix of techniques, ingredients and dish types.
  A nav built from the top 20 reaches 68% of recipes and strands about a
  hundred behind search.
- **A single-valued Category needs a second concept** to express one idea,
  and forces a chocolate tart to choose between Dessert and Pastry.

Sections give navigation without either cost, and a recipe may sit in
none, one, or several. Promotion is the growth path: a free tag that turns
out to be load-bearing becomes a section with one PATCH, and every recipe
already carrying it joins immediately — because they all link to the same
tag row.

The trade-off accepted: section counts no longer partition the collection,
so a recipe in two sections is counted twice. For a home recipe site
that's more honest than forcing a choice.

The 20 seeded sections (`data/sections.json`, editable):

Breakfast · Bread · Cake · Biscuits & Slices · Pastry & Tarts · Dessert ·
Salad · Soup · Main — Vegetarian · Main — Meat · Main — Seafood ·
Pasta & Noodles · Curry · Side · Snack · Dips & Spreads ·
Sauces & Dressings · Preserves & Chutney · Drinks · Basics & Components

"Basics & Components" is for the things used *inside* other recipes —
pastry cream, honeycomb, caramelised onions — which the blog has a
surprising number of.

Of the 321 imported recipes, 283 land in a section from the rule parser
alone; the rest stay reachable by search and tags until someone files them.

### Ingredients and weight

Each ingredient line records the amount as written (`2 cups`, `4`,
`1.5 kg`) **and** a weight in grams. The weight is what nutrition — and a
weight-priced ingredient's cost — is computed from, and it is derived
automatically:

1. The amount is already a mass → used as-is (`explicit`)
2. Volume × the linked pantry item's density → `converted`
3. Count × the linked pantry item's grams-per-piece → `converted`
4. Volume × a density from the built-in keyword table → `estimated`
5. Count × a weight from the built-in table → `estimated`
6. Nothing matched → no weight (`unknown`)

Steps 3 and 5 are for counts of the item itself (pieces, slices, cloves).
A **sprig** is always 4 g whatever herb it's of (`estimated`), so "6 sprigs
lemon thyme" is 24 g rather than six lemons. A **bunch** or **can** (also
jar/packet) uses the pantry item's grams-per-piece if it has one and is
otherwise left `unknown`, never weighed as one of its contents. Recipes
saved before this rule can be re-derived with
`scripts/reconvert_unit_weights.py` (`--dry-run` to preview).

Estimates are marked with an asterisk in the UI and explained on hover.
Adding a density to a pantry item re-derives every recipe line that uses
it — except lines whose weight the recipe stated outright, which are never
overwritten.

**A volume-unit line also gets a millilitre amount**, converted the same
way regardless of whether it also converts to a weight — "2 cups" is
500ml by fixed unit arithmetic alone, no density or pantry match
required. This is what lets a liquid ingredient with no known density
still be shopped for and priced correctly: see "Volume-priced
ingredients" below.

**Measures are Australian**: 1 cup = 250ml, 1 tablespoon = **20ml**, 1
teaspoon = 5ml. The 20ml tablespoon is the one that matters — treating it
as 15ml would overstate every spoonful of butter, oil and syrup in the
collection by a third.

## The master ingredient list ("Pantry")

One row per pantry item, referenced by every recipe that uses it.

| Field | Notes |
|---|---|
| Name | Plus aliases used when matching recipe lines ("fetta"/"feta"). |
| Measured by | Weight (default), volume, or piece — see "Volume-priced ingredients" and "Piece-priced ingredients" below. Decides which of the next three rows is the one actually used. |
| Usual package size & cost, by weight | Grams, and integer **cents per kilogram** — displayed per kg and per package. This is what gives a useful per-gram resolution. |
| Usual package size & cost, by volume | Millilitres, and integer **cents per litre** — the same idea, for the ingredients this repo lets be priced by volume instead. |
| Usual package size & cost, by piece | A piece count, and integer **cents per piece** — the same idea again, for things sold and priced per item rather than by weight or volume at all. |
| `cost_source` | Where the price came from and when — "manual", an AI estimate, or blank. Shared between all three cost bases. |
| Source | Markets · Supermarket · Butcher · Nut shop · Deli · Asian grocery · Fishmonger · Bakery · Bottle shop · Cake supplies · Chemist · Hardware · Newsagent · Costco · Other |
| Is food | False for the things that come home from the shops but never go in a recipe — batteries, shampoo, cat litter. They stay in the pantry so it remains a complete shopping lookup, but they are kept out of the "needs a price" work queues. |
| Density (g/ml) | Turns "1 cup" into grams. Worth setting even for a volume-priced ingredient — nutrition is always per 100g. |
| Grams per piece | Turns "2 onions" into grams. |
| Nutrition per 100g | Energy (kJ), calories, protein, fat, saturated fat, carbs, sugars, fibre, sodium, plus where the figures came from (`nutrition_source`) and when. |

The last seven sources came from importing a real shopping list: the first
seven were a guess, and the export showed the shopping actually happens at
a fishmonger, a bakery and a bottle shop too.

Importing the blog creates a stub row for every distinct ingredient phrase,
so the pantry arrives pre-populated and ready to be priced rather than
empty. A shopping-list export can be imported on top of it
(`scripts/import_pantry_csv.py`), which adds the items the recipes never
mention and fills in where each one is bought.

**What is the same ingredient.** Two names are one ingredient when what
differs is preparation after purchase: size, chopping, ripeness ("onion",
"med onion", "onions"). They are different ingredients when the difference
describes a substantially different product: tinned, frozen, smoked or dried
("frozen spinach" is not "spinach"), another form ("pear juice", "garlic
powder"), or another thing ("cream cheese" is a cheese). Types of fruit,
vegetables, cream and wine are their own rows, named **`Name - Type`**:
"Pear - Green", "Capsicum - Red", "Cream - Thickened", "Wine - Dry White", and
canned things **`Name - Canned`** ("Tomato - Canned"; tinned, canned and "a 400 g
tin" are all canned). That name matches "green pear" or "tinned tomatoes" in a
recipe, so it costs no matching.

**Naming.** Of two versions of the same ingredient, the shorter name wins
("onion", not "med onion"), with the Australian name and spelling (capsicum,
not bell pepper; yoghurt; plain flour; icing sugar). A name says what to buy,
not how much: "handfuls rice" is rice, "block halloumi" is halloumi, "sheets
filo pastry" is filo pastry. A **handful** is a unit, a poor measure but a
measure: it is counted ("2 handfuls rocket") and never given a weight.
A row created from a recipe line or a shopping-list import is named by these
rules (`backend/pantry_names.py`); a row someone types in on the Pantry page
keeps the name they typed. Where the line
isn't clear ("caster sugar" next to "sugar", "japanese eggplant"), nothing
guesses: `scripts/find_duplicate_ingredients.py` lists it for a person to
decide.

Near-duplicates are folded
together with the merge action, which repoints recipe lines *and shopping
items* (missing either one leaves it — the shopping item, usually —
silently pointed at a pantry row that no longer exists), inherits any
data the absorbed row had, and keeps the old name as an alias.

Matching a recipe line or a typed shopping item against the pantry
(`find_ingredient`) only ever runs once, when that line is first saved —
the normal order is cook a bunch of recipes first, *then* notice "fetta"
and "feta" should be the same pantry row. So adding an alias after the
fact also re-matches it against every recipe line and shopping item still
sitting unlinked, not just what gets saved from now on — otherwise the
alias would only ever help future entries, and the shopping list would
keep showing "feta" and "fetta" as two lines forever. A recipe line that
gets linked this way also has its weight recomputed from the newly-found
ingredient's density, the same as when a density changes on an already-
linked ingredient. This does not go back and merge shopping-list rows
that were already sitting there as separate lines before the alias
existed — only new lines from that point on merge with them; see
`backend/routers/ingredients.py`'s `_relink_unmatched`.

The Pantry page's "missing a price" and "missing nutrition" filters are the
work queues for filling this in — and `scripts/enrich_pantry.py` can fill
most of it automatically.

### Volume-priced ingredients

Most groceries are weighed, but most liquids — milk, stock, oil, wine —
are sold and shelf-priced by volume, and Australian unit pricing puts
$/L on the ticket, not $/kg. Forcing them through a density guess just to
get a cost was both unnecessary and a source of error the density might
not deserve, so a pantry item can be flagged "measured by volume" and
priced in cents per litre instead.

This changes costing and the shopping list, not nutrition: nutrition
figures are always per 100g, so a volume ingredient still wants a density
set if it's meant to contribute to a recipe's nutrition panel. Cost and
the shopping list, on the other hand, need no density at all for a
volume-priced ingredient — "2 cups" and "500ml" of the same liquid both
convert to an exact millilitre figure by fixed unit arithmetic, merge on
that when they turn up in different recipes, and price from
`cost_per_litre_cents` directly.

A freshly-added ingredient defaults to "measured by weight" and gets no
special treatment until someone flags it — except that a liquid with no
known density already merges and displays correctly on the shopping list
regardless, because the exact millilitre amount is there either way; only
its *cost* needs the flag to come from the right pair of fields.

### Piece-priced ingredients

Some things are sold and priced per item rather than by weight or volume
at all — eggs, a can of something, a bunch of coriander. Forcing those
through `grams_per_piece` just to get a cost means inventing a weight
nobody stated (and re-guessing it every time a "large" vs "small" egg
shows up); a pantry item can instead be flagged "measured by piece" and
priced in cents per unit, the same idea as volume-priced ingredients one
level down. A dozen-egg carton at $6.00 is `cost_per_unit_cents=50`,
`package_size_units=12` — a per-piece price independent of how many
pieces the usual package holds, matching how `cost_per_kg_cents` is
independent of `package_size_grams`.

This changes costing and the shopping list the same way volume does, and
leaves nutrition alone: `grams_per_piece` (or a density, for a volume
unit) is still what a recipe's nutrition panel needs, whether or not the
ingredient is also priced by the piece. A recipe line in a countable unit
("2 eggs", "1 can") merges and prices on its count directly — no weight
or density required — the same way a volume line merges and prices on
its millilitre amount regardless of density.

**A weight-priced ingredient with a piece count still prices, via
`grams_per_piece`.** Most countable ingredients are *not* flagged
"measured by piece" — an onion is weighed and priced per kilogram same as
ever, `grams_per_piece` just being what turns "2 onions" into grams. A
cook-list line gets that conversion once, up front, when the recipe
ingredient is saved (see "Ingredients and weight" above), so it already
carries a weight by the time it reaches the shopping list. A line typed
or edited by hand on the shopping list itself skips that step entirely —
it only ever has a piece count — so costing re-derives the same weight
from `quantity * grams_per_piece` at pricing time instead of coming up
unpriced. This is purely a costing fallback, used only when no weight
was already carried on the line; it never applies to a `piece`-flagged
ingredient, whose whole point is pricing without a weight at all.

**A line with no amount stated at all still gets a default price, if
the pantry can support one.** "Olive oil" with no quantity is a real
"unknown" on the shopping list — see "One permanent shopping list" — but
costing tries harder than the list display does: rather than leaving
such a line out of the total, it assumes one piece for a piece-priced
ingredient, one usual package for a volume-priced one, and for a
weight-priced one, `grams_per_piece` (the ingredient's own "default item
weight," for something naturally countable) before falling back to one
usual package. Same rule as above about never crossing `measure_kind` —
a piece-priced ingredient with no per-piece price still stays unpriced
rather than being guessed at by weight.

### Filling the pantry automatically

Nutrition and cost are held to different accuracy bars, deliberately.

**Nutrition should be right.** The primary source is the Australian Food
Composition Database (AFCD, FSANZ Release 3) — real government-published
per-100g figures, matched locally to a pantry name with no AI involved.
When AFCD doesn't have a confident match (compound names, brands, the
~80% of a scraped pantry it simply doesn't cover), Claude fills the gap
from its knowledge of standard food composition — genuinely solid for
common whole foods, weaker for the obscure. Every value carries
`nutrition_source` recording exactly which one answered, so an estimate is
never mistaken for a verified figure, and a bad AFCD match (matching is
name-based, not a real lookup key — see `backend/afcd.py`) is something a
human can see and correct.

**Cost only needs to be in the right neighbourhood.** It exists to keep a
recipe's cost panel from being empty, not to reconcile a receipt — a
mid-season, mid-tier Australian retail estimate is enough, and
`cost_source` says so plainly.

Neither pass ever overwrites a value already on the row.

## Cooking lists and the shopping list

A **cooking list** is a date, an optional name, and some recipes — a week's
dinners, a dinner party, Christmas. The date is the identity of the list;
the name is for the ones that earn one ("Anna's birthday"). Two lists can
share a date, because a week of dinners and Saturday's cake are separate
plans that happen to start on the same Monday.

Sending a cooking list to the shopping list folds every recipe's
ingredients into one set of lines. It is additive and re-runnable —
"we're cooking this again" is a real thing to want, and guessing otherwise
would silently drop a shop.

### Quick-add from anywhere a recipe appears

Browsing the grid or a recipe's own page is the moment "we should make
that" actually happens, so both carry a one-click add to whichever
cooking list is most recent — the same "newest first" the Cooking page
itself already sorts by (soonest/latest `cook_date`, ties broken by
whichever was made most recently). Clicking again removes it; there is no
separate confirmation, because adding twice is harmless (the recipe
endpoint that backs this is idempotent) and removing is one click away if
it was a mistake. Signed-in only, same as the rest of cooking-list
planning, and silently absent rather than a broken button when nobody has
started a list yet.

**A cooking-history import's lists never count as "most recent" here.**
Importing years of cooking history (see "Importing cooking history")
creates one `CookList` per date the export covered, backdated to match —
and the newest of those is, by definition, whatever the household most
recently logged, which is close to *now*. Left alone, that would mean
quick-add routinely handed someone a list from the import rather than
whatever they're actually planning next. `GET /cook-lists` takes an
`exclude_imported` flag for exactly this — filtering out every list
whose `description` is the import's own marker — and quick-add always
passes it.

### Completed lists

A `CookList` has a `completed` flag, off by default. A household can
mark their own list done once it's over (a checkbox on the list's own
page); a cooking-history import batch is stamped completed the moment
it's created — it is, definitionally, already cooked. Nothing else reads
the flag: it doesn't affect the shopping list or the recipe picker,
it just declutters the list screen. `GET /cook-lists` hides completed
lists unless `include_completed` is passed, and the list screen has a
"Show completed" checkbox for exactly that — otherwise, with hundreds of
import batches, the screen would default to mostly those instead of
what's actually being planned.

### Adding a recipe logs a prepared event

Putting a recipe on a cooking list is "we're cooking this on the list's
date", so it logs a `PreparedEvent` dated to the list's `cook_date` (see
"Prepared log"), linked back to the list rather than added by hand. That
link keeps the two in step without piling up duplicate log entries:
re-adding the same recipe (e.g. editing its servings, which goes through
the same endpoint) refreshes the existing entry instead of logging a
second cook; removing the recipe from the list removes the entry it
logged; editing the list's date moves every linked entry with it.
Deleting the list itself is different — the plan can go, but "we cooked
this" already happened, so its logged entries stay, just as if they'd
been logged by hand.

### Completed recipes, within a list

A `CookListRecipe` has its own `completed` flag, the same idea one level
down: tick a recipe off a list once it's been made and it strikes through
and sinks to the bottom of the list, below the ones still to cook, rather
than being deleted — the plan stays visible even once it's done. Same
display-only contract as the list-level flag: it doesn't create a
`PreparedEvent` or touch "last cooked" (that's a separate, deliberate
action from the recipe page — see "Prepared log"), and it doesn't affect
the shopping list. The sort itself happens server-side, so a recipe's
position among the still-to-cook ones is preserved if it's later
unticked, rather than losing its place in the plan.

### One permanent shopping list

Not a list per week or per shop: one list, added to and ticked off
forever. A list you clear and rebuild every week loses the "we always need
milk" line. Items are **checked off rather than deleted**, so a
half-finished shop survives closing the phone, and "clear ticked" is the
one destructive action — offered explicitly, with "untick all" as the
escape hatch.

A line added by hand with no amount at all defaults to a quantity of
1 — typing just "eggs" means "buy some", and 1 is the least surprising
guess. This is unlike a recipe line reaching the list with no stated
amount ("olive oil", no quantity given), which stays genuinely
amount-less rather than being guessed at: the recipe itself said
nothing, so inventing a number would misrepresent it, whereas typing a
bare name by hand carries no such intent to preserve.

### Grouped by shop, in walking order

Each line inherits its pantry ingredient's `source` — markets, butcher,
Asian grocery — so the list doubles as a route. The order is a walking
order, not alphabetical: fresh food first while there's room in the bags,
cold things last. Anything not linked to a pantry row lands in "other", at
the end.

The printed list can use a second order, picked next to the Print button
and remembered per device: **shops first, supermarket on a new page** —
Markets, Asian grocery, Deli, Nut shop, Butcher, then any other specialist
shop in walking order, then the supermarket starting a fresh page (with
Costco and then "other" after it). The specialist run fits on the first sheet, which can
stay behind once it's done.

A line can be moved to another shop just once from its editor, which leaves
the pantry alone. To fix an item that keeps landing under the wrong shop,
turn on **Edit default shops** (a per-user setting next to "Show ticked",
off by default). Each line linked to a pantry item then shows a shop picker.
Picking a shop changes that ingredient's `source` in the pantry, so every
line for it, now and later, follows; any one-off move on that line is
cleared so the new default applies. Unlinked lines have no default to change.
The sheet is untouched: it has no shop column the app writes (G is never
written).

### What merges, and what deliberately doesn't

A wrong merge is worse than no merge: coming home with 100g of onion when
the lasagne needed 400g is a failure of the list, while two onion lines are
a mild annoyance. So amounts combine only on real arithmetic: both in
grams, both in millilitres, or both in the same count unit.

Two lines are the same thing when they share a pantry ingredient **or the
same name** (ignoring case, spacing, punctuation, plurals and anything in
brackets or after a comma), so "extra virgin olive oil" from two recipes is
one row whether or not either was ever linked to the pantry. "Frozen peas"
and "peas" stay apart: frozen is a different product (see "What is the same
ingredient").

**A linked row shows the pantry's name.** Whatever a line said, a row linked
to a pantry ingredient is named after it: "bell pepper" on capsicum reads
"capsicum", "tinned tomatoes" reads "Tomato - Canned". Words the line said
beyond the pantry name ("cold butter") go into the row's note. The name follows
the pantry: merging, renaming or a new alias renames the rows on the list too,
and the sheet takes the new name on its next sync. An unlinked row keeps the
line's wording.

**What is in a name.** A recipe line's name often carries more than the name:
"red onion (finely chopped)", "kecap manis (or dark chinese soy)", "sugar 250
mL", "x 7 g tin anchovies – drained", "juice 2 lemons". The list shows the
name as "red onion" and keeps the rest as the row's **note**, shown under it
(for example "finely chopped"). A quantity written inside a name is used only
when the line states no amount of its own ("water 500 mL" is 500 ml; "juice 2
lemons" is 2 lemons, but only for a line linked to a pantry ingredient and
only where the number is not part of that ingredient's name, so "chinese 5
spice" keeps its 5). A line that states an amount is never changed by its
name. Lines saved before the pantry knew a word are matched again when they
reach the list. Each pantry ingredient can list its own **preparation
words** (see "The master ingredient list"): a line whose only extra words are
those counts as that ingredient, shows the pantry name, and keeps the words
in the note.
A line with **no amount** ("olive oil", for frying) folds into the row
already there, and a measured line fills in a row that had no amount:
"some olive oil" plus 90 ml is one row of 90 ml, with both recipes in its
breakdown. Typing a name that's already on the list adds nothing new. A
weightless "1 bunch" is still never folded into a weighed 250g, because
that would mean inventing a bunch weight nobody supplied; those stay two
rows. Ticked rows are never joined, since they're already in the trolley.

Volume merging is exact regardless of which volume unit either line used
— "2 cups" and "500ml" of the same liquid both merge to a millilitre
figure, no density required. That is what lets a liquid with no known
density still merge and price correctly; see "Volume-priced ingredients"
above.

Every merged line keeps a breakdown of which recipe asked for how much, so
"why is 400g of onion on my list" is answerable without re-running
anything. Editing an amount by hand clears that breakdown rather than
leaving it next to a number it no longer explains.

An ingredient with **no stated amount at all still reaches the list**.
"Olive oil" with no quantity still means buy olive oil, and leaving it off
because the amount is unknown is the one failure a shopping list must not
have.

### Scaling to a number of serves (phase 2)

A recipe on a cooking list can ask for a different number of serves. The
factor is derived live from the recipe's own serving size rather than
frozen when the list was made, so correcting a recipe later fixes every
list that used it. Most scraped recipes have no serving size at all —
those report that they can't be scaled instead of quietly using the base
amounts as though they had been.

### Offline

The app is installable (a PWA — manifest, home-screen icon) and the
shopping list keeps working with no signal, since that's precisely when
it's needed most: standing in a shop with one bar of reception. Offline
support is narrow on purpose, limited to the two mutations that can't
conflict with anything: **ticking an item off** (one direction only —
unticking, editing and deleting all wait for a connection) and **adding a
new item** (a duplicate created by adding the same thing on two offline
devices is an acceptable outcome, fixed the same way any other pantry
duplicate is — a merge). Both queue locally and replay once back online;
see `DEVELOPMENT.md`'s "Offline shopping list / PWA" for how.

### Google Sheet sync

Two-way sync with a Google Sheet the household already uses, via a
Google service account (`backend/sheet_sync.py`, `backend/sheet_client.py`).
Enabled only when both `GOOGLE_SHEET_ID` and `GOOGLE_SERVICE_ACCOUNT_FILE`
are set (`sheet_sync_enabled` on `GET /auth/config`); otherwise every hook
below is a no-op. See DEPLOYMENT.md for setup.

**The sheet.** One tab (`GOOGLE_SHEET_TAB`, default "Shopping"), no header
row — row 1 is the first data row. Column A is the item name, column B its
display amount (`shopping.amount_text`, e.g. "500 g"). Column G is an
auto-lookup formula for the item's location, maintained by the sheet
itself; the app **never reads or writes G, and never writes a whole row**
— only cells A, B and I of a row. Column I carries the link and status in
one cell, `rf:<item_id> <status>` (`synced`, `ticked`, or `missing in
app`), parsed with `^rf:(\d+)` so editing the rest of the status text by
hand never breaks the link. A ticked item shows as strikethrough on that
row's A:B.

**App → sheet**, pushed in the background right after the request's own
commit (`FastAPI BackgroundTasks`, its own DB session, never blocking or
failing the request): a new item goes in the first empty row — A, B and I
all blank, whether a spare row set up in advance or one an earlier removal
emptied — or after the last row if there is none (skipped while already
checked); an amount change updates B; ticking/unticking toggles the
strikethrough and I's status; a name edit updates A; removing an item or
"Clear ticked" empties that row's A, B and I and drops its strikethrough.
**No row is ever deleted, inserted or moved**: the row stays, with its G
formula and anything else in it, ready for the next item. Each push is one
API call carrying text, status and strikethrough together, so they land
together or not at all; it is retried when Google answers with its
per-minute quota error or a server error, and it also carries anything an
earlier push failed to deliver. An item marked **detached** (its sheet row
was found gone during a reconcile) is never pushed again.

**Sheet → app**, only on demand — `POST /shopping/sheet-sync`, no cron, no
polling — a full reconcile: link or import unlinked rows (same-name
unchecked app item wins over creating a duplicate; an amount in B is
parsed the same way a typed shopping line is, unparseable or blank
defaulting to quantity 1, same as `POST /shopping`); tick off and detach
any linked app item whose row vanished from the sheet; mark a row whose id
isn't a real app item `missing in app`; then push anything still owed
(new unchecked items, dirty linked ones). Returns
`{imported, linked, ticked, pushed, cleared, errors}`. The reconcile's
changes go to the sheet as one write; if it fails, the whole reconcile is
undone (nothing imported, linked or ticked) and the next sync starts over,
since none of its `rf:` ids reached column I.

**The hard rule: the app never deletes a sheet row, and never empties one
except by re-reading column I fresh and matching an item's id exactly**,
never by a remembered row number, and never a row with an empty or
unparseable I. Emptying touches only A, B and I. If it can't be done (the
Sheets API errors), it's recorded as a `SheetPendingDelete` and retried on
the next on-demand sync rather than silently dropped or force-retried
inline. Every path that removes a `ShoppingItem` — single delete,
clear-checked — goes through this one function
(`sheet_sync.clear_items_from_sheet`); nothing else empties a row the app
wrote.

### Cooking lists in the sheet

Each cooking list is also written to a second tab of the same sheet
(`GOOGLE_SHEET_RECIPES_TAB`, default "recipes"; `backend/recipes_sheet.py`),
as a block of rows: the list's date in **A** on its first row only, one
recipe title per row in **B**, and a link to the recipe's page in **D**
(`PUBLIC_URL` + `/recipes/<slug>`). Column C, and everything else on a row, is
the household's.

**Ticking a recipe off its cooking list strikes it through in the tab**:
column B of its row in that list's own block, matched by the link in D.
Unticking drops the strike. The same recipe on another list is untouched, and
so is a strike the household adds by hand. A recipe whose link is no longer in
the block (removed, or renamed since, which changes its address) is skipped.

**Nothing in the tab is ever overwritten.** Apart from that strikethrough,
which is formatting, every write goes into empty cells:

* A new list is written as soon as it is created, **at the top**, newest
  first: into new rows inserted just above the first row with a date in A
  (the newest list so far), so a heading or notes above the lists stay where
  they are. The new rows take the formatting of the list below them, not of a
  heading. In a tab with no list yet it goes after whatever is there.
* A recipe added to a list later goes at the bottom of that list's block.
  When the block is the last thing in the tab it simply grows. Otherwise a
  new row is inserted under the block, which moves the rows below down and
  changes no cell.
* Removing a recipe, changing a list's date or deleting a list leaves the
  tab alone. A recipe removed and added back is not written twice.

The list's block is found by its date in A and the links of the recipes
already written to it (`cooklist.sheet_recipe_ids`); the date is the one it
was written with (`cooklist.sheet_date`), so changing a list's date in the app
doesn't lose its block. So two lists on the
same date are told apart and the household can edit, colour and annotate the
tab freely. If they delete a list's rows, a recipe added to it afterwards
starts a new block.

The write is a background task after the request's own commit, like the
shopping list's push. A failure is logged and retried by the shopping list's
"Sync now" button. Lists that existed before this feature are counted as
already written, so editing an old list writes only its new recipes.
Recipes ticked before strikethrough was added are struck by the next "Sync
now".

## Prepared log

Recording a cook appends a dated entry, optionally with a 1–5 rating and a
note. The recipe's Last Prepared Date is the newest entry. Kept as a log
rather than a single field so "we haven't made this in a year" and "our
most-cooked" both work, and so a note like "halved the sugar" survives.

### "This time of year"

`same_season` on `GET /recipes` (a checkbox in the UI, next to "Needs
review") answers "what did we make around now, in past years?" — a
recipe qualifies if it has a `PreparedEvent` in roughly the same
~3-month window of the calendar as today, in any of the last 4 years.
Dec/Jan/Feb is winter whichever of those years it fell in, so the window
is built fresh from today's month and day for each target year — not a
fixed day count before today — and a window that reaches across a year
boundary (say, centered on 10 January) is handled by plain date
arithmetic rather than any special-casing. A cook date earlier in the
*current* year doesn't count: that's not a past season, and it's already
visible in ordinary browsing regardless. See `same_season_recipe_ids` in
`backend/recipes_service.py`.

## Import

Four ways in:

1. **Manual entry** — the form.
2. **Paste** — paste any recipe text; Claude structures it.
3. **Photo** — photograph a cookbook page or handwritten card. The photo
   can be chosen with the file picker or dropped onto it; the recipe form's
   Photo field takes a dropped image the same way. A dropped file that
   isn't a JPEG, PNG, WebP or GIF is refused with a message, and only the
   first of several is used. In the desktop app a file dropped anywhere
   else does nothing.
4. **Cooking-history import** — an offline, one-off batch run over a whole
   spreadsheet of past cooking at once. See "Importing cooking history"
   below.

The first three land in the same entry form for review, and neither AI
path (paste or photo) writes to the database directly — both return a
*draft* that pre-fills the form, because a model misreading "¼ tsp" as
"¼ cup" should cost a correction, not a ruined recipe. Drafts carry a
confidence score and a list of things the model was unsure about, both
shown above the form.

The history import is the odd one out: there is no form to review 800
recipes through one at a time, so it writes straight to the database and
leans on `needs_review` instead (see below).

## Recipes from other sites, and copyright

Under Australian law a recipe's **substance is not copyrightable** — a list
of ingredients and the steps to combine them are facts and a method, not a
literary work. What *is* protected is the particular expression: the
author's prose, their headnote, their photographs, and the layout.

So importing a recipe from elsewhere is fine, provided the import takes the
facts and leaves the expression:

- **Don't preserve formatting.** Ingredients and steps are re-parsed into
  this app's own structure. Nothing is copied across as a block of the
  original's markup or prose.
- **Don't preserve images.** No photograph is ever fetched, stored or
  re-displayed from a third-party site (which is also the conclusion the
  blog import reached for its own hotlinked photos — see *Images* below).
- **Always keep the link.** `source_url` and `source_name` are recorded on
  every imported recipe and shown on the page, so the original is one click
  away and gets the visit. Attribution is the point, not a disclaimer.

One consequence for this repository: the committed blog snapshot
(`data/recipes.heuristic.json`) is *our own* blog, and that is why it can
be committed. Recipes imported from other sites live in the database only
— they must not be written into a snapshot that this public repo ships.

## The blog import

A four-step, re-runnable pipeline (see [DEVELOPMENT.md](DEVELOPMENT.md)):

```
fetch_blog.py  ->  data/blog_raw.json       (committed)
fetch_images.py -> data/images/             (committed)
parse_blog.py  ->  data/recipes.json        (committed; costs API calls once)
load_snapshot.py -> the database            (idempotent, keyed on source_url)
```

Because the structured snapshot is committed, the collection can be rebuilt
from this repo by anyone, without an API key and without re-spending on
inference. `parse_blog.py --offline` uses a deterministic rule parser
(`backend/blog_parser.py`) instead — lower quality, but it keeps the
pipeline testable and gives a working collection with no key at all.

Everything imported is flagged `needs_review` with the parser and its
confidence recorded. Editing and saving clears the flag: saving *is* the
review. The recipe grid has a "needs review" filter for signed-in users.

### Images

**Known issue, needs a decision.** The blog has 44 posts with an image, but
none of them are hosted by the blog — every one is a hotlink to a
commercial recipe site (goodfood.com.au, taste.com.au, ABC, BBC Good Food,
Yahoo). Twelve years on, **40 of the 44 are dead or refuse the request**;
only 4 still resolve, and those 4 are someone else's press photography.

Self-hosting works and is implemented (`fetch_images.py` +
`load_snapshot.py --with-images`), but since the site is publicly readable,
republishing four commercial photos is a copyright question rather than a
technical one. So `--with-images` is **off by default**: imported recipes
keep `image_source_url` for provenance and show a generated placeholder
tile. Turn it on if you want them; better still, photograph the dishes and
upload your own, which the recipe form already supports.

### AI-generated placeholder photos

A third option, alongside "upload your own" and the lettered-tile
placeholder: `scripts/generate_recipe_images.py` asks an image model for
an illustration from the recipe's own title and description, and
self-hosts the result the same way an uploaded photo would be. Claude has
no image-generation endpoint, so this calls OpenAI's Images API instead —
a separate provider, a separate key (`OPENAI_API_KEY`), a real per-image
cost.

This sidesteps the copyright question above entirely rather than
answering it: there is no commercial photographer's work being
republished, because nothing is *sourced* from anywhere — it's original
output from a text prompt. What it isn't is a photo of the actual dish,
and the UI never lets that ambiguity stand: `Recipe.image_generated`
marks every image this script creates, and the recipe grid and detail
page both show an "AI photo" badge over it. A generated image is a
placeholder to look at while browsing, not documentation of what
someone's cooking looked like.

Because it costs real money per image, the script runs as an offline
backfill rather than automatically on save, targets recipes with no
photo of *any* kind, most-cooked first (a recipe made a dozen times earns
a placeholder before one nobody's made yet), and takes `--limit` and
`--budget` to cap a run before it starts rather than after. See
DEVELOPMENT.md "Generating placeholder images".

## Importing cooking history

A household's own spreadsheet — one row per dish cooked, going back years
— is a different shape of import from the blog: it names hundreds of
distinct third-party sites rather than one source, and most rows are a
repeat of a dish cooked before rather than a new recipe. `scripts/
import_recipe_history.py` handles it in one offline batch:

```
backend/recipe_history.py  parses the spreadsheet: forward-filled dates,
                            a source column that's a URL or a book/
                            magazine citation ("Plenty More", p133), light
                            name cleanup. No network, no database.
backend/recipe_fetch.py    fetches and structures a linked recipe:
                            schema.org JSON-LD first (free, exact), else
                            AI-from-text over the page's stripped text.
scripts/import_recipe_history.py
                            ties the two together: dedupe, write, backfill.
```

What a row becomes depends on what its source column held:

- **A URL** — fetched and deduped by `source_url`, same as the blog
  import. Written as a full Recipe, `import_source=web`,
  `needs_review=True`. Per "Recipes from other sites, and copyright"
  above: no formatting or images are preserved, only the facts, and
  `source_url` keeps the link back.
- **A book or magazine citation with a page number** — nothing to fetch
  over HTTP, so it's written as a title-only stub, deduped by
  `(source_name, source_page)`, with `source_page` recording the page
  within `source_name`. Real provenance, waiting on a human to open the
  book.
- **Everything else** — no link, or a citation too vague to be one
  recipe (no page number) — isn't written to the database at all. It
  lands in a look-up CSV instead, alongside genuine fetch failures (a
  dead link, a page with nothing schema.org or AI could make sense of),
  for a human to search out and add by hand later.

A book/magazine citation stub has real provenance but nothing to cook
from — no ingredients, no method, no notes — so it stays out of normal
browsing (`GET /recipes`) by default, the same way an unpublished draft
does. It's still reachable two ways: the "Needs review" filter (since a
freshly imported stub is exactly that), and the recipe picker on a
cooking list, so a cook date can be planned around it even before the
book has been opened and the recipe typed in. Any recipe gains
ingredients, a method, or a note stops counting as empty and shows up
normally. The image-generation backfill (above) applies the same
exclusion — there's nothing to generate a placeholder photo of yet.

Every row that *did* resolve to a Recipe also gets a `PreparedEvent` for
its cook date — a dish cooked a dozen times across the spreadsheet gets a
dozen events even though it was only imported once — and each date's
resolved recipes are grouped into one `CookList` for that date, so the
spreadsheet becomes real cooking-list history, not just a recipe box.

The script is safe to run again over an updated export: a recipe already
matched by `source_url` or its book citation is never re-applied, only
extended with any new dates it wasn't already linked to. It has been
through `needs_review` once, and a re-run must not silently overwrite
whatever a human has since edited.

Neither the export, the fetched-page HTML cache (`data/recipe_html/`),
nor the look-up CSV is committed — see `.gitignore`. The export is a
household's years of personal browsing history; the cache and look-up
CSV are just that history reshaped.
