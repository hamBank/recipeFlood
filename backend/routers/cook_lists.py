"""Cooking lists — what we're making, and when.

Signed-in only, all of it. A cooking list is household planning rather than
published content, and the public recipe pages have no reason to know about
it (SPEC.md "Visibility").
"""

from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlmodel import Session, or_, select

from ..cook_lists import (
    IMPORTED_COOK_LIST_DESCRIPTION,
    cook_list_read,
    entries_of,
    shopping_lines,
    sync_prepared_event,
    unlink_prepared_event,
)
from ..database import get_session
from ..models import (
    AddToShoppingResult,
    CookList,
    CookListCreate,
    CookListRead,
    CookListRecipe,
    CookListRecipeIn,
    CookListRecipeUpdate,
    CookListUpdate,
    Recipe,
    User,
    utcnow,
)
from ..permissions import require_user_role
from ..recipes_sheet import sync_cook_list
from ..sheet_sync import sync_item
from ..shopping import add_lines, read_items

router = APIRouter(prefix="/cook-lists", tags=["cook-lists"])


def _lookup(session: Session, cook_list_id: int) -> CookList:
    cook_list = session.get(CookList, cook_list_id)
    if cook_list is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such cooking list")
    return cook_list


def _replace_recipes(
    session: Session,
    cook_list: CookList,
    recipes: list[CookListRecipeIn],
    user_id: int | None,
) -> None:
    """Set a list's membership to exactly `recipes`, in the order given."""
    previous_ids = {
        entry.recipe_id
        for entry in session.exec(
            select(CookListRecipe).where(CookListRecipe.cook_list_id == cook_list.id)
        ).all()
    }
    for existing in session.exec(
        select(CookListRecipe).where(CookListRecipe.cook_list_id == cook_list.id)
    ).all():
        session.delete(existing)
    session.flush()

    seen: set[int] = set()
    position = 0
    for entry in recipes:
        if entry.recipe_id in seen:
            # The same recipe twice in one list is a double-click, not a
            # plan to cook it twice — and it would double the shopping.
            continue
        if session.get(Recipe, entry.recipe_id) is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"No recipe with id {entry.recipe_id}",
            )
        seen.add(entry.recipe_id)
        session.add(
            CookListRecipe(
                cook_list_id=cook_list.id,
                recipe_id=entry.recipe_id,
                position=position,
                servings=entry.servings,
                note=entry.note,
            )
        )
        position += 1

    # Same "we're cooking this on the list's date" logging as add_recipe/
    # remove_recipe below, for the wholesale-replacement path.
    for recipe_id in previous_ids - seen:
        unlink_prepared_event(session, cook_list.id, recipe_id)
    for recipe_id in seen:
        sync_prepared_event(session, cook_list, recipe_id, user_id)


@router.get("", response_model=list[CookListRead])
def list_cook_lists(
    response: Response,
    session: Session = Depends(get_session),
    _user: User = Depends(require_user_role),
    since: date | None = None,
    until: date | None = None,
    exclude_imported: bool = Query(
        False,
        description=(
            "Skip cooking-history import batches. A CSV import can create "
            "hundreds of these, backdated close to 'now' by definition — "
            "without this, quick-add's 'most recent list' lookup would "
            "readily land on one instead of a list someone is actually "
            "planning."
        ),
    ),
    include_completed: bool = Query(
        False,
        description=(
            "Include completed lists — hidden by default. Every "
            "cooking-history import batch is stamped completed on "
            "creation, so without this the list screen would default to "
            "hundreds of them ahead of what's actually being planned."
        ),
    ),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Cooking lists, newest date first — the useful end of a long history."""
    statement = select(CookList)
    if since:
        statement = statement.where(CookList.cook_date >= since)
    if until:
        statement = statement.where(CookList.cook_date <= until)
    if exclude_imported:
        # description != ... alone would also drop every list that simply
        # has no description at all: SQL's three-valued logic makes
        # `NULL != 'x'` unknown, not true, so the plain comparison silently
        # excludes them too. Most lists never get a description.
        statement = statement.where(
            or_(
                CookList.description != IMPORTED_COOK_LIST_DESCRIPTION,
                CookList.description.is_(None),
            )
        )
    if not include_completed:
        statement = statement.where(CookList.completed == False)  # noqa: E712
    statement = statement.order_by(CookList.cook_date.desc(), CookList.id.desc())

    rows = list(session.exec(statement).all())
    response.headers["X-Total-Count"] = str(len(rows))
    return [cook_list_read(session, row) for row in rows[offset : offset + limit]]


@router.get("/{cook_list_id}", response_model=CookListRead)
def get_cook_list(
    cook_list_id: int,
    session: Session = Depends(get_session),
    _user: User = Depends(require_user_role),
):
    return cook_list_read(session, _lookup(session, cook_list_id))


@router.post("", response_model=CookListRead, status_code=status.HTTP_201_CREATED)
def create_cook_list(
    body: CookListCreate,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    user: User = Depends(require_user_role),
):
    cook_list = CookList(
        cook_date=body.cook_date or date.today(),
        description=(body.description or "").strip() or None,
        notes=body.notes,
        created_by=user.id,
    )
    session.add(cook_list)
    session.flush()
    _replace_recipes(session, cook_list, body.recipes, user.id)
    session.commit()
    session.refresh(cook_list)
    # Into the sheet's recipes tab, after the commit (backend/recipes_sheet.py).
    background_tasks.add_task(sync_cook_list, cook_list.id)
    return cook_list_read(session, cook_list)


@router.patch("/{cook_list_id}", response_model=CookListRead)
def update_cook_list(
    cook_list_id: int,
    body: CookListUpdate,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    user: User = Depends(require_user_role),
):
    cook_list = _lookup(session, cook_list_id)
    fields = body.model_dump(exclude_unset=True)
    recipes = fields.pop("recipes", None)
    date_changed = "cook_date" in fields and fields["cook_date"] != cook_list.cook_date
    for name, value in fields.items():
        setattr(cook_list, name, value)
    if recipes is not None:
        _replace_recipes(
            session, cook_list, [CookListRecipeIn(**r) for r in recipes], user.id
        )
    elif date_changed:
        # No membership change, but the linked "made this" entries still
        # need to follow the list's date — see sync_prepared_event.
        for entry in entries_of(session, cook_list.id):
            sync_prepared_event(session, cook_list, entry.recipe_id, user.id)
    cook_list.updated_at = utcnow()
    session.add(cook_list)
    session.commit()
    session.refresh(cook_list)
    if recipes is not None:
        background_tasks.add_task(sync_cook_list, cook_list.id)  # new ones, and strikes
    return cook_list_read(session, cook_list)


@router.post(
    "/{cook_list_id}/recipes",
    response_model=CookListRead,
    status_code=status.HTTP_201_CREATED,
)
def add_recipe(
    cook_list_id: int,
    body: CookListRecipeIn,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    user: User = Depends(require_user_role),
):
    """Add one recipe to the list. Adding one already on it updates its
    serving count rather than creating a second row.

    Also logs (or refreshes) a `PreparedEvent` dated to the list's
    `cook_date` — see `sync_prepared_event`. That makes this call safe to
    repeat (e.g. editing servings goes through here too): it's a sync, not
    a fresh log entry each time.
    """
    cook_list = _lookup(session, cook_list_id)
    if session.get(Recipe, body.recipe_id) is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, f"No recipe with id {body.recipe_id}"
        )

    existing = session.exec(
        select(CookListRecipe)
        .where(CookListRecipe.cook_list_id == cook_list.id)
        .where(CookListRecipe.recipe_id == body.recipe_id)
    ).first()
    if existing is not None:
        existing.servings = body.servings
        existing.note = body.note
        session.add(existing)
    else:
        last = session.exec(
            select(CookListRecipe)
            .where(CookListRecipe.cook_list_id == cook_list.id)
            .order_by(CookListRecipe.position.desc())
        ).first()
        session.add(
            CookListRecipe(
                cook_list_id=cook_list.id,
                recipe_id=body.recipe_id,
                position=(last.position + 1) if last else 0,
                servings=body.servings,
                note=body.note,
            )
        )
    sync_prepared_event(session, cook_list, body.recipe_id, user.id)
    cook_list.updated_at = utcnow()
    session.add(cook_list)
    session.commit()
    session.refresh(cook_list)
    background_tasks.add_task(sync_cook_list, cook_list.id)
    return cook_list_read(session, cook_list)


@router.patch("/{cook_list_id}/recipes/{recipe_id}", response_model=CookListRead)
def update_recipe(
    cook_list_id: int,
    recipe_id: int,
    body: CookListRecipeUpdate,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    _user: User = Depends(require_user_role),
):
    """Tick a recipe off the list once it's been made — see
    `CookListRecipe.completed` — which also strikes it through in the sheet's
    recipes tab (and unticking drops the strike). Doesn't touch the prepared
    log; that's a separate, deliberate action from the recipe page."""
    cook_list = _lookup(session, cook_list_id)
    entry = session.exec(
        select(CookListRecipe)
        .where(CookListRecipe.cook_list_id == cook_list.id)
        .where(CookListRecipe.recipe_id == recipe_id)
    ).first()
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That recipe is not on this list")
    entry.completed = body.completed
    session.add(entry)
    cook_list.updated_at = utcnow()
    session.add(cook_list)
    session.commit()
    session.refresh(cook_list)
    background_tasks.add_task(sync_cook_list, cook_list.id)
    return cook_list_read(session, cook_list)


@router.delete("/{cook_list_id}/recipes/{recipe_id}", response_model=CookListRead)
def remove_recipe(
    cook_list_id: int,
    recipe_id: int,
    session: Session = Depends(get_session),
    _user: User = Depends(require_user_role),
):
    cook_list = _lookup(session, cook_list_id)
    entry = session.exec(
        select(CookListRecipe)
        .where(CookListRecipe.cook_list_id == cook_list.id)
        .where(CookListRecipe.recipe_id == recipe_id)
    ).first()
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That recipe is not on this list")
    session.delete(entry)
    unlink_prepared_event(session, cook_list.id, recipe_id)
    cook_list.updated_at = utcnow()
    session.add(cook_list)
    session.commit()
    session.refresh(cook_list)
    return cook_list_read(session, cook_list)


@router.post("/{cook_list_id}/add-to-shopping", response_model=AddToShoppingResult)
def add_to_shopping(
    cook_list_id: int,
    background_tasks: BackgroundTasks,
    session: Session = Depends(get_session),
    _user: User = Depends(require_user_role),
):
    """Fold every recipe on this list into the shopping list.

    Deliberately re-runnable and additive: calling it twice adds the
    ingredients twice, because "we're cooking this again" is a real thing
    to want and guessing otherwise would silently drop a shop. The response
    reports what merged and what was skipped so a double-click is visible
    rather than mysterious.
    """
    cook_list = _lookup(session, cook_list_id)
    lines = shopping_lines(session, cook_list.id)
    items, added, merged, skipped = add_lines(
        session, lines, cook_list_id=cook_list.id
    )
    # New items push as an append; a merge that grew an existing linked
    # item's amount needs its row refreshed — same "mark dirty, let the
    # background task sort out which" as PATCH /shopping/{id}.
    for item in items:
        item.sheet_dirty = True
        session.add(item)
    session.commit()
    for item in items:
        session.refresh(item)
        background_tasks.add_task(sync_item, item.id)

    return AddToShoppingResult(
        added=added,
        merged=merged,
        skipped=skipped,
        items=read_items(session, items, with_cost=True),
    )


@router.delete("/{cook_list_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_cook_list(
    cook_list_id: int,
    session: Session = Depends(get_session),
    _user: User = Depends(require_user_role),
):
    """Delete a list. Shopping items it created stay — they may already be
    half-bought, and losing the list is not a reason to lose the shop. Its
    linked prepared-log entries stay too, same reasoning: the plan can go,
    but "we cooked this" already happened and shouldn't un-happen — they
    just become as if logged by hand (see PreparedEvent.cook_list_id)."""
    cook_list = _lookup(session, cook_list_id)
    for entry in session.exec(
        select(CookListRecipe).where(CookListRecipe.cook_list_id == cook_list.id)
    ).all():
        session.delete(entry)

    from ..models import PreparedEvent, ShoppingItem

    for item in session.exec(
        select(ShoppingItem).where(ShoppingItem.cook_list_id == cook_list.id)
    ).all():
        item.cook_list_id = None
        session.add(item)

    for event in session.exec(
        select(PreparedEvent).where(PreparedEvent.cook_list_id == cook_list.id)
    ).all():
        event.cook_list_id = None
        session.add(event)

    session.delete(cook_list)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
