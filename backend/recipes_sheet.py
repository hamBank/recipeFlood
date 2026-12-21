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

A list's block is found by its date in A and the links of the recipes
already written to it (`CookList.sheet_recipe_ids`), so the household can
edit, colour, annotate or reorder the tab freely. If they delete a list's
rows, a recipe added to it afterwards starts a new block.

Writes happen right after a list is created or gains a recipe, as a
background task (`sync_cook_list`), and again from the sheet sync button
for any write that failed (`sync_pending_cook_lists`). Like the shopping
sync, every failure is logged, never raised, and leaves the recipes unwritten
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


def find_block_end(grid: list[list], serial: int, slugs: set[str]) -> int | None:
    """The last row of the list's block, or None if it isn't in the tab.

    A block runs from a row with something in A down through the rows below
    it that have something in them and nothing in A. The list's block is the
    last one dated `serial` that links to one of `slugs` (its recipes already
    written), so two lists on the same date are told apart."""
    found = None
    current = None  # [header row, end row, dated serial, links to a slug]
    for number, row in enumerate(grid, start=1):
        if not _blank(_cell(row, 0)):
            current = [number, number, _is_date(_cell(row, 0), serial), _links_to(_cell(row, 3), slugs)]
        elif not _has_content(row):
            current = None
        elif current is not None:
            current[1] = number
            current[3] = current[3] or _links_to(_cell(row, 3), slugs)
        if current is not None and current[2] and current[3]:
            found = current[1]
    return found


def first_dated_row(grid: list[list]) -> int | None:
    """The first row whose A holds a date (the tab's newest list), or None.
    A date comes back from the API as its day number; a heading's "Date" is
    text, so it is never mistaken for one."""
    for number, row in enumerate(grid, start=1):
        value = _cell(row, 0)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return number
    return None


def plan(cook_list: CookList, pending: list[Recipe], written_slugs: set[str], grid: list[list]):
    """Where `pending` goes: (cells, insert) for `RecipesTabClient.apply`."""
    last_used = max((n for n, row in enumerate(grid, start=1) if _has_content(row)), default=0)
    serial = sheets_serial(cook_list.cook_date)
    end = find_block_end(grid, serial, written_slugs) if written_slugs else None
    cells: dict[int, dict] = {}
    if end is None:
        # A new block at the top, newest first: in new rows just above the
        # first dated row, so a heading or notes above the lists stay put.
        # With no list in the tab yet, after whatever is there.
        top = first_dated_row(grid)
        first = top if top is not None else last_used + 1
        for offset, recipe in enumerate(pending):
            cells[first + offset] = {"b": recipe.title, "d": recipe_link(recipe.slug)}
        cells[first]["a"] = cook_list.cook_date
        # Formatted like the list below, never like a heading above it.
        return cells, ((first, len(pending), False) if top is not None else None)
    # The bottom of the list's block: new rows there, unless nothing is below.
    first = end + 1
    for offset, recipe in enumerate(pending):
        cells[first + offset] = {"b": recipe.title, "d": recipe_link(recipe.slug)}
    insert = (first, len(pending)) if end < last_used else None
    return cells, insert


def _write(session: Session, cook_list: CookList) -> int:
    """Write `cook_list`'s unwritten recipes. Returns how many."""
    written = list(cook_list.sheet_recipe_ids or [])
    entries = list(
        session.exec(
            select(CookListRecipe)
            .where(CookListRecipe.cook_list_id == cook_list.id)
            .order_by(CookListRecipe.position, CookListRecipe.id)
        ).all()
    )
    pending_ids = [e.recipe_id for e in entries if e.recipe_id not in written]
    if not pending_ids:
        return 0
    recipes = {r.id: r for r in session.exec(select(Recipe).where(Recipe.id.in_(pending_ids + written))).all()}
    pending = [recipes[i] for i in pending_ids if i in recipes]
    written_slugs = {recipes[i].slug for i in written if i in recipes}
    client = _client()
    cells, insert = plan(cook_list, pending, written_slugs, client.read_grid())
    client.apply(cells, insert)
    cook_list.sheet_recipe_ids = written + [r.id for r in pending]
    session.add(cook_list)
    session.commit()
    return len(pending)


def sync_cook_list(cook_list_id: int) -> None:
    """Background task: write a list's new recipes to the recipes tab."""
    if not enabled():
        return
    with _lock, Session(database.engine) as session:
        cook_list = session.get(CookList, cook_list_id)
        if cook_list is None:
            return
        try:
            _write(session, cook_list)
        except Exception:  # noqa: BLE001 - logged and retried, never raised
            logger.exception("Could not write cooking list %s to the recipes tab", cook_list_id)


def sync_pending_cook_lists(session: Session) -> int:
    """Retry every list with recipes not yet in the tab (the sheet sync
    button). Returns how many recipes were written."""
    if not enabled():
        return 0
    total = 0
    with _lock:
        for cook_list in session.exec(select(CookList).order_by(CookList.cook_date, CookList.id)).all():
            try:
                total += _write(session, cook_list)
            except Exception:  # noqa: BLE001
                logger.exception("Could not write cooking list %s to the recipes tab", cook_list.id)
                session.rollback()
                break
    return total
