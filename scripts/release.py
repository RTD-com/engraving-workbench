"""Prepare a stable release in a full checkout of the tested main commit."""

import argparse
import os
import re
import subprocess
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path


VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
COMMIT_HEADER = re.compile(r"^([a-z][a-z0-9-]*)(?:\([^)]+\))?(!)?:\s")
BREAKING_FOOTER = re.compile(r"^BREAKING(?: CHANGE|-CHANGE):[ \t]*(.+)$", re.MULTILINE)
CHANGELOG_HEADING = re.compile(r"^## \[([0-9.]+)\] - \d{4}-\d{2}-\d{2}$", re.MULTILINE)
UNRELEASED_HEADING = re.compile(r"^## \[Unreleased\][ \t]*$", re.MULTILINE)
PROJECT_TABLE = re.compile(r"^\[project\][ \t]*\n(?P<fields>.*?)(?=^\[|\Z)", re.MULTILINE | re.DOTALL)
PROJECT_VERSION = re.compile(r"""^([ \t]*version[ \t]*=[ \t]*)(["'])([0-9.]+)\2""", re.MULTILINE)


def git(*args):
    return subprocess.run(
        ["git", "-c", "i18n.logOutputEncoding=UTF-8", *args],
        check=True,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    ).stdout.rstrip("\n")


def version_tuple(value):
    match = VERSION.fullmatch(value)
    if match is not None:
        return tuple(map(int, match.groups()))
    raise ValueError(f"Expected a stable SemVer version, got {value!r}")


def stable_tags(ref):
    tags = git("tag", "--merged", ref, "--list", "v*").splitlines()
    stable = [tag for tag in tags if VERSION.fullmatch(tag[1:])]
    return sorted(stable, key=lambda tag: version_tuple(tag[1:]), reverse=True)


def changelog_notes(changelog, version):
    headings = list(CHANGELOG_HEADING.finditer(changelog))
    for index, heading in enumerate(headings):
        if heading[1] == version:
            end = headings[index + 1].start() if index + 1 < len(headings) else len(changelog)
            notes = changelog[heading.end():end].strip()
            if notes:
                return notes
    raise ValueError(f"CHANGELOG.md needs a dated section with notes for {version}")


def updated_project(project, old_version, new_version):
    table = PROJECT_TABLE.search(project)
    assignment = PROJECT_VERSION.search(table["fields"]) if table else None
    if not assignment or assignment[3] != old_version:
        raise ValueError("Expected a plain quoted version in the [project] table of pyproject.toml")
    start, end = assignment.span(3)
    offset = table.start("fields")
    return project[:offset + start] + new_version + project[offset + end:]


def markdown_text(text):
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", text)


def new_release(base_tag):
    history = git("log", "-z", "--format=%h%x00%s%x00%b", f"refs/tags/{base_tag}..HEAD")
    fields = history.removesuffix("\0").split("\0")
    sections = {"不兼容变更": [], "新增功能": [], "其他更新": []}
    major, minor, patch = version_tuple(base_tag[1:])
    for commit, subject, body in zip(fields[::3], fields[1::3], fields[2::3], strict=True):
        header = COMMIT_HEADER.match(subject)
        breaking = BREAKING_FOOTER.findall(body)
        if breaking or (header and header[2]):
            section = "不兼容变更"
        elif header and header[1] == "feat":
            section = "新增功能"
        else:
            section = "其他更新"
        summary = markdown_text(subject or "无提交说明")
        details = " / ".join(map(markdown_text, breaking))
        if details:
            summary += f"（{details}）"
        sections[section].append(f"- {summary} (`{commit}`)")

    if sections["不兼容变更"]:
        version = f"{major + 1}.0.0"
    elif sections["新增功能"]:
        version = f"{major}.{minor + 1}.0"
    else:
        version = f"{major}.{minor}.{patch + 1}"
    notes = "\n\n".join(
        f"### {heading}\n\n" + "\n".join(entries)
        for heading, entries in sections.items()
        if entries
    )
    return version, notes


def resume_generated_release(tested, remote, tag):
    if git("rev-list", "--parents", "-n", "1", remote).split() != [remote, tested]:
        return False
    if not tag or git("rev-parse", f"refs/tags/{tag}^{{commit}}") != remote:
        return False
    if git("cat-file", "-t", f"refs/tags/{tag}") != "tag":
        return False
    subject = git("show", "-s", "--format=%s", remote)
    files = set(git("diff", "--name-only", tested, remote).splitlines())
    return subject == f"chore(release): {tag}" and files <= {"pyproject.toml", "CHANGELOG.md"}


def prepare(tested, notes_file):
    if git("rev-parse", "HEAD") != tested:
        raise ValueError("The release checkout must start at the tested commit")
    remote = git("rev-parse", "refs/remotes/origin/main")
    tags = stable_tags(remote)
    base_tag = tags[0] if tags else ""
    if remote != tested:
        if not resume_generated_release(tested, remote, base_tag):
            print("main advanced after this commit was tested")
            return "skip", "", ""
        git("checkout", "--quiet", "--detach", remote)

    project_path = Path("pyproject.toml")
    project = project_path.read_text(encoding="utf-8")
    version = tomllib.loads(project)["project"]["version"]
    version_tuple(version)
    changelog_path = Path("CHANGELOG.md")
    changelog = changelog_path.read_text(encoding="utf-8")

    if not base_tag:
        mode = "tag"
        notes = changelog_notes(changelog, version)
    elif f"v{version}" != base_tag:
        raise ValueError(f"pyproject.toml version {version} does not match the latest reachable tag {base_tag}")
    elif git("rev-parse", f"refs/tags/{base_tag}^{{commit}}") == remote:
        mode = "tagged"
        notes = changelog_notes(changelog, version)
        base_tag = tags[1] if len(tags) > 1 else ""
    else:
        mode = "bump"
        changelog_notes(changelog, version)
        next_version, notes = new_release(base_tag)
        new_project = updated_project(project, version, next_version)
        heading = CHANGELOG_HEADING.search(changelog)
        prefix = changelog[:heading.start()]
        pending = UNRELEASED_HEADING.search(prefix)
        if pending:
            handwritten = prefix[pending.end():].strip()
            if handwritten:
                notes = f"{handwritten}\n\n{notes}"
            prefix = prefix[:pending.end()] + "\n\n"
        date = datetime.now(timezone(timedelta(hours=8))).date()
        section = f"## [{next_version}] - {date}\n\n{notes}\n\n"
        changelog_path.write_text(prefix + section + changelog[heading.start():], encoding="utf-8")
        project_path.write_text(new_project, encoding="utf-8")
        version = next_version

    notes_file.write_text(notes + "\n", encoding="utf-8")
    return mode, f"v{version}", base_tag


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    command = subcommands.add_parser("prepare")
    command.add_argument("--expected-sha", required=True)
    command.add_argument("--notes-file", type=Path, required=True)
    args = parser.parse_args()
    try:
        mode, tag, base_tag = prepare(args.expected_sha, args.notes_file)
    except (KeyError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Release preparation failed: {exc}\n")

    outputs = f"mode={mode}\ntag={tag}\nbase_tag={base_tag}\n"
    if output_path := os.environ.get("GITHUB_OUTPUT"):
        with Path(output_path).open("a", encoding="utf-8") as output:
            output.write(outputs)
    else:
        print(outputs, end="")


if __name__ == "__main__":
    main()
