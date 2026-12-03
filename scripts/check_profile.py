"""Check the public profile README and repository boundary."""

import argparse
import os
import re
import subprocess
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote


class Ref(NamedTuple):
    kind: str
    target: str
    alt: str
    line: int


REFERENCE = re.compile(
    r"(?P<comment><!--(?s:.*?)(?:-->|\Z))|"
    r"(?P<image>!)?\[(?P<label>[^\]\n]*)\]\((?P<target>[^)\n]*)\)"
    r"|(?P<html><img\b[^>]*>)",
    re.IGNORECASE,
)
ATTRIBUTE = re.compile(
    r"""\s+([^\s=/>]+)\s*=\s*(?:(["'])(.*?)\2|([^\s"'=<>`]+))""", re.DOTALL,
)


WORKSTATION_PATH = re.compile(
    r"(?<![\w/\\])(?:file:[/\\]|[a-z]:[/\\]|\\\\[^/\\\s]+[/\\]|"
    r"~[/\\]|/(?:Users|home|Volumes|mnt/[a-z])/)",
    re.IGNORECASE,
)
INTERNAL_CATALOGS = ("profiles/repos.json", "archive-rename-map.csv")
CATALOG_REFERENCE = re.compile(
    r"(?<![\w.-])(?:"
    + "|".join(re.escape(name) for name in INTERNAL_CATALOGS)
    + r")(?![\w.-])",
    re.IGNORECASE,
)


def private_reference(text: str) -> str | None:
    text = unquote(text)
    if WORKSTATION_PATH.search(text):
        return "private workstation path"
    if (
        "<!-- repo-registry: generated below -->" in text
        or CATALOG_REFERENCE.search(text.replace("\\", "/"))
    ):
        return "internal repository catalog"
    return None


def internal_catalog_present(root: Path) -> bool:
    if not (root / ".git").exists():
        return any((root / name).is_file() for name in INTERNAL_CATALOGS)
    pathspecs = [f":(icase,glob)**/{name}" for name in INTERNAL_CATALOGS]
    result = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", *pathspecs],
        cwd=root, check=True, capture_output=True,
    )
    return bool(result.stdout)


def readme_refs(text: str) -> list[Ref]:
    refs = []
    for match in REFERENCE.finditer(text):
        if match["comment"]:
            continue
        line = text.count("\n", 0, match.start()) + 1
        if match["html"]:
            attrs = {
                name.lower(): quoted or unquoted
                for name, _, quoted, unquoted in ATTRIBUTE.findall(match["html"])
            }
            if "src" in attrs:
                refs.append(Ref("image", attrs["src"], attrs.get("alt", ""), line))
        else:
            kind = "image" if match["image"] else "link"
            refs.append(Ref(kind, match["target"], match["label"], line))
    return refs


def missing_local(refs: list[Ref], root: Path) -> list[str]:
    missing = []
    for ref in refs:
        if ref.target.lower().startswith(("http://", "https://", "mailto:")):
            continue
        if ref.kind == "link" and ref.target.startswith("#"):
            continue
        path = root / ref.target.partition("#")[0]
        exists = path.is_file() if ref.kind == "image" else path.exists()
        if not exists:
            missing.append(f"README.md:{ref.line} {ref.target or 'empty image source'}")
    return missing


def orphan_assets(refs: list[Ref], root: Path) -> list[str]:
    referenced = {Path(ref.target.partition("#")[0]).as_posix() for ref in refs}
    if (root / ".git").exists():
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard",
             "-z", "--", "assets"],
            cwd=root, check=True, capture_output=True,
        )
        paths = [root / os.fsdecode(name) for name in result.stdout.split(b"\0") if name]
    else:
        assets = root / "assets"
        directories = [assets] if assets.exists() else []
        paths = []
        while directories:
            directory = directories.pop()
            if directory.is_symlink() or directory.is_junction():
                continue
            for path in directory.iterdir():
                if path.name.startswith(".env"):
                    continue
                if path.is_dir():
                    directories.append(path)
                else:
                    paths.append(path)
    return sorted({
        f"{path.relative_to(root).as_posix()} unreferenced"
        for path in paths
        if not path.name.startswith(".env") and path.is_file()
        and path.relative_to(root).as_posix() not in referenced
    })


def empty_alt(refs: list[Ref]) -> list[str]:
    return [
        f"README.md:{ref.line} {ref.target} empty alt"
        for ref in refs if ref.kind == "image" and not ref.alt.strip()
    ]


def em_dash_lines(text: str) -> list[int]:
    return [
        line for line, value in enumerate(text.split("\n"), 1)
        if chr(0x2014) in value
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    root = parser.parse_args(argv).root
    try:
        text = (root / "README.md").read_text(encoding="utf-8")
        findings = []
        for line, value in enumerate(text.split("\n"), 1):
            if reason := private_reference(value):
                findings.append(f"README.md:{line} {reason}")
        if internal_catalog_present(root):
            findings.append("Profile contains an internal repository catalog file")
        # Sensitive targets already have a redacted finding. Link diagnostics print targets.
        refs = [ref for ref in readme_refs(text) if not private_reference(ref.target)]
        findings += (
            missing_local(refs, root) + orphan_assets(refs, root) + empty_alt(refs)
            + [f"README.md:{line} em dash" for line in em_dash_lines(text)]
        )
    except (OSError, UnicodeError, subprocess.CalledProcessError) as error:
        print(f"README.md:0 {error}")
        return 1
    for finding in findings:
        print(finding)
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
