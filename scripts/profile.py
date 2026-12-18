"""Generate a fcitx5-rime user profile from the checked-in upstream tables."""
import argparse
import fcntl
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import yaml

from personal import compile_entry, load_rules, table_rows
from short_codes import TABLE_CODE, write_short_codes

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
PROFILE = ROOT / "profile"
CONFIG = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "rime-flypy"
USER_DIR = Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share")) / "fcitx5/rime"


def write_table(out, name, entries, sort="original"):
    header = f'---\nname: {name}\nversion: "1"\nsort: {sort}\nuse_preset_vocabulary: false\n...\n'
    (out / f"{name}.dict.yaml").write_text(header + "".join(line + "\n" for line in entries))


def filter_base_o_codes(path):
    header, body = path.read_text().split("\n...", 1)
    kept = []
    for line in body.splitlines(keepends=True):
        fields = line.rstrip("\n").split("\t", 2)
        if len(fields) >= 2:
            code = fields[1]
            if code.startswith("o") and not (
                code == "o" or code.startswith(("ou", "oo"))
                or (code.startswith("of") and len(code) == 4)
            ):
                continue
        kept.append(line)
    path.write_text(header + "\n..." + "".join(kept))


def generate(out, personal):
    for schema in ("flypy", "flypydz", "flypyok"):
        for suffix in ("schema.yaml", "dict.yaml"):
            name = f"{schema}.{suffix}"
            shutil.copyfile(ROOT / name, out / name)
    shutil.copytree(ROOT / "flypy", out / "flypy", ignore=shutil.ignore_patterns("flypy.user*.yaml"))
    for path in (out / "flypy").glob("*.dict.yaml"):
        filter_base_o_codes(path)
    shutil.copytree(ROOT / "lua", out / "lua")
    for src in PROFILE.glob("*.yaml"):
        shutil.copyfile(src, out / src.name)

    dictionary = yaml.safe_load((ROOT / "flypy.dict.yaml").read_text())
    tables = dictionary["import_tables"]
    tables.insert(tables.index("flypy/flypy.secondary"), "flypy/flypy.secondary.short.code")
    tables.insert(0, "flypy.personal.top")
    # Put the project's fullwidth semicolon after the primary candidate for o.
    tables.insert(tables.index("flypy/flypy.primary") + 1, "flypy.o-symbols")
    tables.append("flypy.personal")
    rules = load_rules(personal)
    for suffix, entries in table_rows(rules).items():
        write_table(out, "flypy." + suffix, entries, sort="by_weight")

    occupied = set()
    hints = {}
    entries_by_code = {}
    of_entries = {}
    for name in tables:
        path = out / f"{name}.dict.yaml"
        source = path.read_text().split("\n...", 1)[1]
        is_base_table = name.startswith("flypy/")
        comments_enabled = True
        for line in source.splitlines():
            if comments_enabled and line.startswith("#"):
                comments_enabled = line != "# no comment"
                continue
            fields = line.split("\t")
            if len(fields) < 2:
                continue
            word, code = fields[:2]
            occupied.add(code)
            if word and TABLE_CODE.fullmatch(code):
                entries_by_code.setdefault(code, {})[word] = None
            if is_base_table and len(code) == 4 and code.startswith("of") and code.isascii() and code.isalnum():
                of_entries.setdefault(code, {})[word] = None
            if name == "flypy/flypy.primary" and len(code) == 4 and code.isalpha():
                hints.setdefault(code[:3], (word, code[3]))

    menu_rows = []
    for target, words in sorted(of_entries.items()):
        preview = " ".join(list(words)[:3]).replace("`", "｀")
        for code in ("of", target[:3]):
            entry = {"target": target, "label": f"{target} {preview}", "code": code}
            row = compile_entry(entry, "words")
            menu_rows.append(row)
            word = row.split("\t", 1)[0]
            entries_by_code.setdefault(code, {})[word] = None
    write_table(out, "flypy.of-menu", menu_rows)
    tables.append("flypy.of-menu")

    # Offer a fourth-key hint only when no active exact-code table owns the prefix.
    hint_rows = []
    for prefix, (word, key) in sorted(hints.items()):
        if prefix not in occupied and not prefix.startswith("o"):
            entry = f"{word}`{key}"
            hint_rows.append(f"{entry}\t{prefix}")
            entries_by_code[prefix] = {entry: None}
    write_table(out, "flypy.hints", hint_rows)
    tables.append("flypy.hints")
    (out / "flypy.dict.yaml").write_text(yaml.safe_dump(dictionary, allow_unicode=True, sort_keys=False))
    patch = yaml.safe_load((out / "flypy.custom.yaml").read_text())["patch"]
    write_short_codes(out, entries_by_code, patch)


def compile_profile(out, shared):
    subprocess.run(["rime_deployer", "--build", out, shared, out / "build"], check=True)
    for schema in ("flypy", "flypydz", "flypyok"):
        for suffix in ("schema.yaml", "table.bin", "prism.bin", "reverse.bin"):
            if not (out / "build" / f"{schema}.{suffix}").is_file():
                raise RuntimeError(f"Missing compiled file: {schema}.{suffix}")


def install(out, target):
    if target.is_symlink():
        raise ValueError(f"Replace the old directory symlink before installing into {target}")
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    for src in sorted(out.rglob("*")):
        if not src.is_file() or src.name in {"user.yaml", "installation.yaml"}:
            continue
        dest = target / src.relative_to(out)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            shutil.copy2(src, tmp_path)
            tmp_path.chmod(0o600)
            os.replace(tmp_path, dest)
        finally:
            tmp_path.unlink(missing_ok=True)


def digest(out):
    return {p.relative_to(out): hashlib.sha256(p.read_bytes()).digest()
            for p in out.rglob("*") if p.is_file()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("generate", "verify", "install"))
    parser.add_argument("--personal", type=Path, default=CONFIG)
    parser.add_argument("--target", type=Path, default=USER_DIR)
    parser.add_argument("--shared", type=Path, default=Path("/usr/share/rime-data"))
    args = parser.parse_args()
    BUILD.mkdir(exist_ok=True)
    with (BUILD / ".profile.lock").open("a") as lock, tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        fcntl.flock(lock, fcntl.LOCK_EX)
        out = Path(tmp) / "rime"
        out.mkdir(mode=0o700)
        generate(out, args.personal)
        if args.action == "generate":
            dest = BUILD / "generated"
            if dest.exists():
                shutil.rmtree(dest)
            out.rename(dest)
            print(dest)
        elif args.action == "verify":
            second = Path(tmp) / "second"
            second.mkdir()
            generate(second, args.personal)
            if digest(out) != digest(second):
                raise RuntimeError("Generated files differ between runs")
            compile_profile(out, args.shared)
        else:
            compile_profile(out, args.shared)
            install(out, args.target)


if __name__ == "__main__":
    main()
