from __future__ import annotations

import json
from pathlib import Path


URL_UPDATES: dict[str, tuple[str, str]] = {
    "Master Pizza Example": (
        "The Perfect Loaf",
        "https://www.theperfectloaf.com/sourdough-pizza-dough-and-recipes/",
    ),
    "Chicken Tagine with Olives": (
        "What's Gaby Cooking",
        "https://whatsgabycooking.com/chicken-tagine-with-olives/",
    ),
    "Perfect Roast Chicken": (
        "Food Network",
        "https://www.foodnetwork.com/recipes/perfect-roast-chicken-3645195",
    ),
    "Chocolate Fudge Loaf": (
        "Food & Wine",
        "https://www.foodandwine.com/chocolate-fudge-loaf-6822033",
    ),
    "Dark Chocolate Brownies": (
        "Butternut Bakery",
        "https://butternutbakeryblog.com/dark-chocolate-fudge-brownies/",
    ),
    "Best Ever Healthy Banana Bread": (
        "Ambitious Kitchen",
        "https://www.ambitiouskitchen.com/my-favorite-healthy-banana-bread-recipe/",
    ),
    "Green Chile Chicken Pozole": (
        "Ambitious Kitchen",
        "https://www.ambitiouskitchen.com/green-chile-chicken-pozole/",
    ),
    "Kid-Friendly Pasta Salad": (
        "Food Network",
        "https://www.foodnetwork.com/recipes/ree-drummond/kid-friendly-pasta-salad-recipe-2131616",
    ),
    "Chocolate Chunk Cookies": (
        "The Pioneer Woman",
        "https://www.thepioneerwoman.com/food-cooking/recipes/a11817/chocolate-chunk-cookies/",
    ),
    "Perfect Lemon Bars": (
        "Spice Bangla",
        "https://www.spicebangla.com/lemon-bars/",
    ),
}


def update_recipe_urls(
    json_path: Path,
    source_map: dict[str, tuple[str, str]],
) -> tuple[int, list[str]]:
    with json_path.open("r", encoding="utf-8") as handle:
        recipes = json.load(handle)

    if not isinstance(recipes, list):
        raise ValueError("Expected top-level JSON array in recipes.json")

    normalized_map = {
        title.strip().lower(): (pub.strip(), url.strip())
        for title, (pub, url) in source_map.items()
        if url.strip()
    }
    matched_keys: set[str] = set()
    updated_count = 0

    for recipe in recipes:
        if not isinstance(recipe, dict):
            continue
        title = str(recipe.get("title") or "").strip()
        file_name = str(recipe.get("fileName") or "").strip()
        lookup_key = title.lower() if title.lower() in normalized_map else file_name.lower()

        if lookup_key in normalized_map:
            pub, new_url = normalized_map[lookup_key]
            changed = False
            if pub and recipe.get("sourcePublication") != pub:
                recipe["sourcePublication"] = pub
                changed = True
            if recipe.get("sourceUrl") != new_url:
                recipe["sourceUrl"] = new_url
                changed = True
            if changed:
                updated_count += 1
            matched_keys.add(lookup_key)

    temp_path = json_path.with_suffix(".json.tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(recipes, handle, indent=2)
        handle.write("\n")
    temp_path.replace(json_path)

    unmatched = [
        orig_title
        for orig_title, (_, url) in source_map.items()
        if url.strip() and orig_title.strip().lower() not in matched_keys
    ]
    return updated_count, unmatched


def main() -> None:
    repo_root = Path.home() / "Downloads" / "recipe-vault"
    recipes_path = repo_root / "data" / "recipes.json"
    updated, unmatched = update_recipe_urls(recipes_path, URL_UPDATES)
    print(f"Updated {updated} recipe entries in {recipes_path}.")
    if unmatched:
        print("Unmatched titles:", ", ".join(unmatched))


if __name__ == "__main__":
    main()
