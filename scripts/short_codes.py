"""Index Flypy candidate routes by the number of keys needed to commit."""

import re


TABLE_CODE = re.compile(r"[a-z][a-z;]*['/]?")
# These codes depend on command translators or the previous commit.
COMMAND_CODES = {"oc", "og", "orq", "ouj", "oei", "ojf", "ouei", "oujf", "ouok"}


def visible_choices(entries):
    choices = {}
    deleted = set()
    for entry in entries:
        word, separator, comment = entry.rpartition("`")
        if not (separator and word and comment):
            choices[entry] = True
        elif word.startswith("$"):
            choices[comment] = False
        elif comment == "[删]":
            deleted.add(word)
        else:
            choices[word] = True
    for word in deleted:
        choices.pop(word, None)
    return choices


def best_routes(entries_by_code, auto_select, page_size, secondary):
    routes = {}
    auto_commits = {"oc"}
    if not secondary:
        # With one visible choice, og's date translator can also auto-commit.
        auto_commits.add("og")
    for code in sorted(entries_by_code, key=lambda code: (len(code), code)):
        if code in COMMAND_CODES or any(code[:n] in auto_commits for n in range(1, len(code))):
            continue
        # The short-candidate filter applies before deletion and deduplication.
        entries = list(entries_by_code[code])
        if len(code) < 3 and not secondary:
            entries = entries[:1]
        choices = visible_choices(entries)
        auto_commit = len(choices) == 1 and auto_select.fullmatch(code)
        if auto_commit:
            auto_commits.add(code)
        for position, (word, commits) in enumerate(choices.items()):
            if not commits:
                continue
            page, slot = divmod(position, page_size)
            route = code if auto_commit else code + "=" * page + (str(slot + 1) if slot else " ")
            previous = routes.get(word)
            if previous is None or len(route) < len(previous):
                routes[word] = route
    return routes


def write_short_codes(out, entries_by_code, patch):
    # The generated main dictionary uses `sort: original` across imports.
    auto_select = re.compile(patch["speller/auto_select_pattern"], re.ASCII)
    page_size = patch["menu/page_size"]
    routes = best_routes(entries_by_code, auto_select, page_size, secondary=True)
    first_only = best_routes(entries_by_code, auto_select, page_size, secondary=False)
    with (out / "flypy.short-codes.tsv").open("w", encoding="utf-8") as index:
        for word in sorted(routes.keys() | first_only.keys()):
            index.write(f"{word}\t{routes.get(word, '')}\t{first_only.get(word, '')}\n")
