"""Cooking lists in the sheet's recipes tab (backend/recipes_sheet.py).

The rule the household set: never overwrite anything. Each list is a block,
its date in A on the first row, one recipe title per row in B, the recipe's
link in D; a recipe added later goes at the bottom of its list's block.
"""

from datetime import date

import pytest

from backend import recipes_sheet
from backend.config import settings
from backend.models import CookList, Recipe
from backend.sheet_client import FakeRecipesTabClient, sheets_serial

XMAS = sheets_serial(date(2026, 12, 25))
NYE = sheets_serial(date(2026, 12, 31))


@pytest.fixture
def tab(monkeypatch):
    monkeypatch.setattr(settings, "public_url", "https://rf.example")
    fake = FakeRecipesTabClient()
    recipes_sheet.set_client_override(fake)
    yield fake
    recipes_sheet.set_client_override(None)


@pytest.fixture
def recipes(session):
    made = {}
    for title in ("Roast Chicken", "Pavlova", "Trifle", "Gravy", "Ham"):
        recipe = Recipe(slug=title.lower().replace(" ", "-"), title=title)
        session.add(recipe)
        made[title] = recipe
    session.commit()
    for recipe in made.values():
        session.refresh(recipe)
    return made


def new_list(client, day, *titles, recipes):
    response = client.post(
        "/cook-lists",
        json={"cook_date": day, "recipes": [{"recipe_id": recipes[t].id} for t in titles]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def link(slug):
    return f"https://rf.example/recipes/{slug}"


def test_a_new_list_is_a_block(client, tab, recipes):
    new_list(client, "2026-12-25", "Roast Chicken", "Pavlova", recipes=recipes)
    assert tab.grid == [
        [XMAS, "Roast Chicken", "", link("roast-chicken")],
        ["", "Pavlova", "", link("pavlova")],
    ]


def test_it_goes_after_everything_already_there(client, tab, recipes):
    tab.grid = [["Our recipes", "", "household notes"], [], ["", "", "", "", "a note in E"]]
    new_list(client, "2026-12-25", "Ham", recipes=recipes)
    assert tab.grid[3] == [XMAS, "Ham", "", link("ham")]
    assert tab.grid[:3] == [["Our recipes", "", "household notes"], [], ["", "", "", "", "a note in E"]]


def test_the_newest_list_goes_at_the_top(client, tab, recipes):
    new_list(client, "2026-12-25", "Roast Chicken", "Pavlova", recipes=recipes)
    new_list(client, "2026-12-31", "Ham", recipes=recipes)
    assert tab.grid == [
        [NYE, "Ham", "", link("ham")],  # rows inserted above: nothing overwritten
        [XMAS, "Roast Chicken", "", link("roast-chicken")],
        ["", "Pavlova", "", link("pavlova")],
    ]


def test_a_heading_above_the_lists_stays_on_top(client, tab, recipes):
    tab.grid = [["Date", "Recipe", "Notes", "Link"]]
    new_list(client, "2026-12-25", "Roast Chicken", recipes=recipes)
    new_list(client, "2026-12-31", "Ham", recipes=recipes)
    assert [row[:2] for row in tab.grid] == [["Date", "Recipe"], [NYE, "Ham"], [XMAS, "Roast Chicken"]]
    assert tab.inserts[-1] == (2, 1, False)  # formatted like the list below, not the heading


def test_a_recipe_added_later_goes_at_the_bottom_of_its_block(client, tab, recipes):
    new_list(client, "2026-12-25", "Roast Chicken", "Pavlova", recipes=recipes)
    nye = new_list(client, "2026-12-31", "Ham", recipes=recipes)
    tab.grid[1] += ["", "the household's own column E"]

    client.post(f"/cook-lists/{nye['id']}/recipes", json={"recipe_id": recipes["Gravy"].id})

    assert tab.grid == [
        [NYE, "Ham", "", link("ham")],
        ["", "Gravy", "", link("gravy")],  # a row inserted here: nothing overwritten
        [XMAS, "Roast Chicken", "", link("roast-chicken"), "", "the household's own column E"],
        ["", "Pavlova", "", link("pavlova")],
    ]


def test_the_last_block_just_grows(client, tab, recipes):
    xmas = new_list(client, "2026-12-25", "Roast Chicken", recipes=recipes)
    client.patch(
        f"/cook-lists/{xmas['id']}",
        json={"recipes": [{"recipe_id": recipes[t].id} for t in ("Roast Chicken", "Trifle", "Gravy")]},
    )
    assert [row[1] for row in tab.grid] == ["Roast Chicken", "Trifle", "Gravy"]
    assert tab.grid[1][0] == "" and tab.grid[2][0] == ""


def test_two_lists_on_one_date_are_told_apart(client, tab, recipes):
    first = new_list(client, "2026-12-25", "Roast Chicken", recipes=recipes)
    new_list(client, "2026-12-25", "Pavlova", recipes=recipes)
    client.post(f"/cook-lists/{first['id']}/recipes", json={"recipe_id": recipes["Gravy"].id})
    assert [row[1] for row in tab.grid] == ["Pavlova", "Roast Chicken", "Gravy"]


def test_removing_a_recipe_or_moving_the_date_leaves_the_sheet_alone(client, tab, recipes):
    xmas = new_list(client, "2026-12-25", "Roast Chicken", "Pavlova", recipes=recipes)
    before = tab.read_grid()
    client.delete(f"/cook-lists/{xmas['id']}/recipes/{recipes['Pavlova'].id}")
    client.patch(f"/cook-lists/{xmas['id']}", json={"cook_date": "2026-12-24"})
    assert tab.read_grid() == before


def test_a_removed_recipe_added_back_is_not_written_twice(client, tab, recipes):
    xmas = new_list(client, "2026-12-25", "Roast Chicken", "Pavlova", recipes=recipes)
    client.delete(f"/cook-lists/{xmas['id']}/recipes/{recipes['Pavlova'].id}")
    client.post(f"/cook-lists/{xmas['id']}/recipes", json={"recipe_id": recipes["Pavlova"].id})
    assert [row[1] for row in tab.grid] == ["Roast Chicken", "Pavlova"]


def test_a_block_the_household_deleted_starts_again(client, tab, recipes):
    xmas = new_list(client, "2026-12-25", "Roast Chicken", recipes=recipes)
    tab.grid = [["someone else's row"]]
    client.post(f"/cook-lists/{xmas['id']}/recipes", json={"recipe_id": recipes["Trifle"].id})
    assert tab.grid == [["someone else's row"], [XMAS, "Trifle", "", link("trifle")]]


def test_nothing_is_ever_overwritten_by_construction(tab):
    # The fake refuses to write a cell with something in it, so every test
    # above passing also says no write landed on a used cell.
    tab.grid = [["x"]]
    with pytest.raises(AssertionError):
        tab.apply({1: {"a": date(2026, 1, 1)}})


def test_only_a_b_and_d_can_be_written(tab):
    with pytest.raises(ValueError):
        tab.apply({1: {"c": "nope"}})


def test_a_failed_write_is_retried_by_the_sync_button(client, tab, recipes, session, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("Google Sheets API 503")

    monkeypatch.setattr(tab, "apply", broken)
    xmas = new_list(client, "2026-12-25", "Roast Chicken", recipes=recipes)  # the request still succeeds
    assert session.get(CookList, xmas["id"]).sheet_recipe_ids in ([], None)

    monkeypatch.undo()
    monkeypatch.setattr(settings, "public_url", "https://rf.example")
    recipes_sheet.set_client_override(tab)
    client.post("/shopping/sheet-sync")
    assert tab.grid == [[XMAS, "Roast Chicken", "", link("roast-chicken")]]
    session.expire_all()
    assert session.get(CookList, xmas["id"]).sheet_recipe_ids == [recipes["Roast Chicken"].id]


def test_off_without_a_sheet(client, recipes, session):
    recipes_sheet.set_client_override(None)  # settings are blank in tests
    xmas = new_list(client, "2026-12-25", "Roast Chicken", recipes=recipes)
    assert not session.get(CookList, xmas["id"]).sheet_recipe_ids


def test_the_link_is_the_recipe_page(monkeypatch):
    monkeypatch.setattr(settings, "public_url", "https://recipeflood.example/")
    assert recipes_sheet.recipe_link("pavlova") == "https://recipeflood.example/recipes/pavlova"


def test_the_block_is_found_by_any_of_its_links(client, tab, recipes):
    # The household replaced the first row's link with their own note.
    new_list(client, "2026-12-25", "Roast Chicken", recipes=recipes)
    nye = new_list(client, "2026-12-31", "Ham", "Trifle", recipes=recipes)
    tab.grid[0][3] = "see Nana's card"
    client.post(f"/cook-lists/{nye['id']}/recipes", json={"recipe_id": recipes["Gravy"].id})
    assert [row[1] for row in tab.grid] == ["Ham", "Trifle", "Gravy", "Roast Chicken"]


def tick(client, cook_list, recipe, completed=True):
    response = client.patch(
        f"/cook-lists/{cook_list['id']}/recipes/{recipe.id}", json={"completed": completed}
    )
    assert response.status_code == 200, response.text


class TestStrikes:
    """A recipe ticked off its list is struck through in the tab."""

    def test_ticking_strikes_and_unticking_drops_it(self, client, tab, recipes):
        xmas = new_list(client, "2026-12-25", "Roast Chicken", "Pavlova", recipes=recipes)
        before = tab.read_grid()
        tick(client, xmas, recipes["Pavlova"])
        assert tab.struck_titles() == ["Pavlova"]
        tick(client, xmas, recipes["Pavlova"], completed=False)
        assert tab.struck_titles() == []
        assert tab.read_grid() == before  # formatting only

    def test_only_the_ticked_lists_own_row(self, client, tab, recipes):
        new_list(client, "2026-12-25", "Pavlova", recipes=recipes)
        nye = new_list(client, "2026-12-31", "Ham", "Pavlova", recipes=recipes)
        tick(client, nye, recipes["Pavlova"])
        assert tab.struck == {2}

    @pytest.mark.parametrize("which", [0, 1])
    def test_two_lists_on_one_date_sharing_a_recipe(self, client, tab, recipes, which):
        lists = [
            new_list(client, "2026-12-25", "Ham", "Pavlova", recipes=recipes),
            new_list(client, "2026-12-25", "Pavlova", recipes=recipes),
        ]
        tick(client, lists[which], recipes["Pavlova"])
        assert tab.struck == {3 if which == 0 else 1}

    def test_new_rows_do_not_inherit_a_strike(self, client, tab, recipes):
        new_list(client, "2026-12-20", "Trifle", recipes=recipes)
        xmas = new_list(client, "2026-12-25", "Pavlova", recipes=recipes)
        tick(client, xmas, recipes["Pavlova"])
        client.post(f"/cook-lists/{xmas['id']}/recipes", json={"recipe_id": recipes["Gravy"].id})
        new_list(client, "2026-12-31", "Ham", recipes=recipes)
        assert [row[1] for row in tab.grid] == ["Ham", "Pavlova", "Gravy", "Trifle"]
        assert tab.struck_titles() == ["Pavlova"]

    def test_after_the_lists_date_changes(self, client, tab, recipes):
        xmas = new_list(client, "2026-12-25", "Pavlova", recipes=recipes)
        client.patch(f"/cook-lists/{xmas['id']}", json={"cook_date": "2026-12-26"})
        tick(client, xmas, recipes["Pavlova"])
        assert tab.struck_titles() == ["Pavlova"]

    def test_a_strike_by_hand_stays(self, client, tab, recipes):
        xmas = new_list(client, "2026-12-25", "Ham", "Pavlova", recipes=recipes)
        tab.struck = {1}
        tick(client, xmas, recipes["Pavlova"])
        assert tab.struck == {1, 2}

    def test_a_row_the_household_deleted_is_skipped(self, client, tab, recipes):
        xmas = new_list(client, "2026-12-25", "Ham", "Pavlova", recipes=recipes)
        del tab.grid[1]
        tick(client, xmas, recipes["Pavlova"])
        assert tab.struck == set() and len(tab.grid) == 1

    def test_a_failed_strike_and_a_new_recipe_go_together_on_retry(self, client, tab, recipes, monkeypatch):
        new_list(client, "2026-12-20", "Trifle", recipes=recipes)
        xmas = new_list(client, "2026-12-25", "Ham", recipes=recipes)
        nye = new_list(client, "2026-12-31", "Pavlova", recipes=recipes)

        def broken(*args, **kwargs):
            raise RuntimeError("Google Sheets API 503")

        with monkeypatch.context() as patch:
            patch.setattr(tab, "apply", broken)
            tick(client, xmas, recipes["Ham"])
            tick(client, nye, recipes["Pavlova"])
            client.post(f"/cook-lists/{xmas['id']}/recipes", json={"recipe_id": recipes["Gravy"].id})
        assert tab.struck == set()

        client.post("/shopping/sheet-sync")
        assert [row[1] for row in tab.grid] == ["Pavlova", "Ham", "Gravy", "Trifle"]
        assert tab.struck_titles() == ["Pavlova", "Ham"]
        calls = tab.calls
        client.post("/shopping/sheet-sync")
        assert tab.calls == calls  # nothing owed
