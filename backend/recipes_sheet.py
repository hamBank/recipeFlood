"""Cooking lists, written to the Google Sheet's recipes tab.

Each cooking list is a block of rows: the list's date in column A of its
first row, one recipe title per row in column B, and a link to the recipe in
column D. Column C, and anything else in a row, is the household's.

**Nothing in the sheet is ever overwritten.** A new list goes at the top,
newest first: into new rows inserted just above the first dated row, so a
heading or notes above the lists stay where they are (an empty tab, or one
with no list yet, gets it after whatever is there). A recipe added to a list later
goes at the bottom of that list's block: written into the row below it when
that row is past the end of the tab, otherwise into a new row inserted there
(which moves the rows below down, and changes no cell). Removing a recipe,
changing a list's date or deleting a list leaves the sheet alone.

**A recipe ticked off its list is struck through**: column B of its row in
that list's block, and unticking it drops the strike. That is a format, not
content, and is only changed when the tick changes, so a strike the household
adds by hand stays.

A list's block is found by its date in A (as written, `CookList.sheet_date`,
even if the list's date has changed since) and the links of the recipes
already written to it (`CookList.sheet_recipe_ids`), so the household can
edit, colour, annotate or reorder the tab freely. If they delete a list's
rows, a recipe added to it afterwards starts a new block.

Writes happen right after a list is created, gains a recipe or has one
ticked, as a background task (`sync_cook_list`), and again from the sheet
sync button for any write that failed (`sync_pending_cook_lists`). Like the
shopping sync, every failure is logged, never raised, and leaves the recipes unwritten
for the next attempt.
"""

from __future__ import annotations

import logging
import threading
from typing import Optional

from sqlmodel import Session, select

from . import database
from .config import settings
from .models import CookList, CookListRecipe, Recipe
from .sheet_client import RecipesTabClient, RestRecipesTabClient, sheets_serial

logger = logging.getLogger(__name__)

#: One writer at a time: find-the-row-then-write must not interleave.
_lock = threading.Lock()

_client_override: Optional[RecipesTabClient] = None
_client_cache: Optional[RecipesTabClient] = None


def set_client_override(client: RecipesTabClient | None) -> None:
    """Test hook: a fake tab, with sync forced on. `None` clears it."""
    global _client_override, _client_cache
    _client_override = client
    _client_cache = None


def enabled() -> bool:
    if _client_override is not None:
        return True
    return bool(
        settings.google_sheet_id
        and settings.google_service_account_file
        and settings.google_sheet_recipes_tab
    )


def _client() -> RecipesTabClient:
    global _client_cache
    if _client_override is not None:
        return _client_override
    if _client_cache is None:
        _client_cache = RestRecipesTabClient(
            settings.google_sheet_id,
            settings.google_sheet_recipes_tab,
            settings.google_service_account_file,
        )
    return _client_cache


def recipe_link(slug: str) -> str:
    return f"{settings.public_url.rstrip('/')}/recipes/{slug}"


def _cell(row: list, index: int):
    return row[index] if len(row) > index else ""


def _blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _has_content(row: list) -> bool:
    return any(not _blank(v) for v in row)


def _is_date(value, serial: int) -> bool:
    try:
        return int(float(value)) == serial
    except (TypeError, ValueError):
        return False


def _links_to(value, slugs: set[str]) -> bool:
    text = str(value or "").rstrip("/")
    return any(text.endswith(f"/recipes/{slug}") for slug in slugs)


def find_block(grid: list[list], serial: int, slugs: set[str]) -> list[int] | None:
    """The rows of the list's block, or None if it isn't in the tab.

    A block runs from a row with something in A down through the rows below
    it that have something in them and nothing in A. The list's block is the
    one dated `serial` with the most links to `slugs` (its recipes already
    written), then the fewest links to other recipes, then the last: so two
    lists on the same date are told apart, even sharing a recipe."""
    blocks: list[list[int]] = []
    current: list[int] | None = None
    for number, row in enumerate(grid, start=1):
        if not _blank(_cell(row, 0)):
            current = [number]
            if _is_date(_cell(row, 0), serial):
                blocks.append(current)
        elif not _has_content(row):
            current = None
        elif current is not None:
            current.append(number)
    best = None
    best_score = (0, 0)
    for block in blocks:
        links = [_cell(grid[n - 1], 3) for n in block]
        ours = sum(_links_to(link, slugs) for link in links)
        others = sum("/recipes/" in str(link or "") for link in links) - ours
        if ours and (best is None or (ours, -others) >= best_score):
            best, best_score = block, (ours, -others)
    return best


def _block_of(cook_list: CookList, slugs: set[str], grid: list[list]) -> list[int] | None:
    """The list's block, by the date it was written with, or by the list's
    date now (the household may have changed the sheet's to match)."""
    if not slugs:
        return None
    for day in (cook_list.sheet_date, cook_list.cook_date):
        block = find_block(grid, sheets_serial(day), slugs) if day else None
        if block is not None:
            return block
    return None


def first_dated_row(grid: list[list]) -> int | None:
    """The first row whose A holds a date (the tab's newest list), or None.
    A date comes back from the API as its day number; a heading's "Date" is
    text, so it is never mistaken for one."""
    for number, row in enumerate(grid, start=1):
        value = _cell(row, 0)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return number
    return None


def plan(
    cook_list: CookList,
    pending: list[Recipe],
    written_slugs: set[str],
    grid: list[list],
    ticked: set[int] = frozenset(),
):
    """Where `pending` goes: (cells, insert) for `RecipesTabClient.apply`.

    Each new title's strikethrough is always given, on or off: an inserted
    row copies its neighbour's formatting, a struck title's included."""
    last_used = max((n for n, row in enumerate(grid, start=1) if _has_content(row)), default=0)
    block = _block_of(cook_list, written_slugs, grid)
    top = first_dated_row(grid)
    if block is not None:
        # The bottom of the list's block: new rows there, unless nothing is below.
        first = block[-1] + 1
        insert = (first, len(pending)) if block[-1] < last_used else None
    else:
        # A new block at the top, newest first: in new rows just above the
        # first dated row, so a heading or notes above the lists stay put.
        # With no list in the tab yet, after whatever is there.
        first = top if top is not None else last_used + 1
        # Formatted like the list below, never like a heading above it.
        insert = (first, len(pending), False) if top is not None else None
    cells: dict[int, dict] = {
        first + offset: {"b": recipe.title, "d": recipe_link(recipe.slug), "strike": recipe.id in ticked}
        for offset, recipe in enumerate(pending)
    }
    if block is None:
        cells[first]["a"] = cook_list.cook_date
    return cells, insert


def plan_strikes(
    cook_list: CookList, changes: dict[str, bool], written_slugs: set[str], grid: list[list]
) -> dict[int, bool]:
    """{row: struck or not} for `changes`, {slug: ticked or not}. Only rows of
    the list's own block, matched by their link: the same recipe on another
    list is left alone. One the household has removed is simply not there."""
    block = _block_of(cook_list, written_slugs, grid) or []
    return {
        row: strike
        for slug, strike in changes.items()
        for row in block
        if _links_to(_cell(grid[row - 1], 3), {slug})
    }


class _Grid:
    """The tab as last read: read when first needed, and again after a write,
    so a sync over many lists doesn't spend a call on each."""

    def __init__(self, client: RecipesTabClient):
        self.client = client
        self._rows: list[list] | None = None

    def rows(self) -> list[list]:
        if self._rows is None:
            self._rows = self.client.read_grid()
        return self._rows

    def apply(self, cells: dict[int, dict], insert: tuple | None) -> None:
        self._rows = None
        self.client.apply(cells, insert)


def _write(session: Session, cook_list: CookList, tab: _Grid) -> int:
    """Write `cook_list`'s unwritten recipes, and strike through the ones
    ticked off since (or drop the strike of the ones unticked), in one call.
    Returns how many recipes were written."""
    written = list(cook_list.sheet_recipe_ids or [])
    struck = set(cook_list.sheet_struck_ids or [])
    entries = list(
        session.exec(
            select(CookListRecipe)
            .where(CookListRecipe.cook_list_id == cook_list.id)
            .order_by(CookListRecipe.position, CookListRecipe.id)
        ).all()
    )
    ticked = {e.recipe_id for e in entries if e.completed}
    pending_ids = [e.recipe_id for e in entries if e.recipe_id not in written]
    # Only recipes still on the list: a removed one's row stays as it is.
    changed = {
        e.recipe_id: e.completed
        for e in entries
        if e.recipe_id in written and e.completed != (e.recipe_id in struck)
    }
    if not pending_ids and not changed:
        return 0
    recipes = {r.id: r for r in session.exec(select(Recipe).where(Recipe.id.in_(pending_ids + written))).all()}
    pending = [recipes[i] for i in pending_ids if i in recipes]
    written_slugs = {recipes[i].slug for i in written if i in recipes}
    grid = tab.rows()
    cells: dict[int, dict] = {}
    insert = None
    if pending:
        cells, insert = plan(cook_list, pending, written_slugs, grid, ticked)
    changes = {recipes[i].slug: strike for i, strike in changed.items() if i in recipes}
    for row, strike in plan_strikes(cook_list, changes, written_slugs, grid).items():
        if insert is not None and row >= insert[0]:
            row += insert[1]  # row numbers are as they are after the insert
        cells[row] = {"strike": strike}
    if cells:
        tab.apply(cells, insert)
    if any("a" in row_cells for row_cells in cells.values()):
        cook_list.sheet_date = cook_list.cook_date  # a new block
    cook_list.sheet_recipe_ids = written + [r.id for r in pending]
    on_list = {e.recipe_id for e in entries}
    cook_list.sheet_struck_ids = sorted((struck - on_list) | ticked)
    session.add(cook_list)
    session.commit()
    return len(pending)


def sync_cook_list(cook_list_id: int) -> None:
    """Background task: write a list's new recipes to the recipes tab, and
    strike through the ticked-off ones."""
    if not enabled():
        return
    with _lock, Session(database.engine) as session:
        cook_list = session.get(CookList, cook_list_id)
        if cook_list is None:
            return
        try:
            _write(session, cook_list, _Grid(_client()))
        except Exception:  # noqa: BLE001 - logged and retried, never raised
            logger.exception("Could not write cooking list %s to the recipes tab", cook_list_id)


def sync_pending_cook_lists(session: Session) -> int:
    """Retry every list with recipes not yet in the tab, or strikes not yet
    made (the sheet sync button). Returns how many recipes were written."""
    if not enabled():
        return 0
    total = 0
    with _lock:
        tab = _Grid(_client())
        for cook_list in session.exec(select(CookList).order_by(CookList.cook_date, CookList.id)).all():
            try:
                total += _write(session, cook_list, tab)
            except Exception:  # noqa: BLE001
                logger.exception("Could not write cooking list %s to the recipes tab", cook_list.id)
                session.rollback()
                break
    return total
