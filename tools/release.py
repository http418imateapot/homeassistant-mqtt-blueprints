"""Prepare and verify stable releases from the repository root."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

UPLOADER = Path("mqtt_telemetry_uploader.yaml")
ASSETS = (UPLOADER, Path("mqtt_command_receiver.yaml"))


def run(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True,
                          timeout=120).stdout


def version_tag() -> str:
    version = Path("VERSION").read_text(encoding="utf-8").removesuffix("\n")
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", version):
        raise ValueError("Expected a stable MAJOR.MINOR.PATCH in VERSION")
    source = UPLOADER.read_text(encoding="utf-8")
    versions = re.findall(r"""['"]sw_version['"]\s*:\s*['"]([^'"]*)['"]""", source)
    if versions != [version]:
        raise ValueError("Expected one Discovery sw_version matching VERSION")
    return f"v{version}"


def validate_notes(notes: str) -> None:
    if "\0" in notes or not re.match(r"#{1,6}[ \t]+\S", notes.lstrip("\n")):
        raise ValueError("Release notes must begin with a Markdown heading")
    if not any(line.strip() and not line.startswith("#") for line in notes.splitlines()):
        raise ValueError("Release notes require a body")


def read_tag(tag: str) -> str:
    ref = f"refs/tags/{tag}"
    if run("git", "cat-file", "-t", ref).strip() != b"tag":
        raise ValueError("Expected an annotated tag")
    if run("git", "rev-parse", ref + "^{commit}") != run("git", "rev-parse", "HEAD"):
        raise ValueError("Release tag does not point to HEAD")
    # Use the entire annotation, including its first line, excluding a Git signature.
    raw = run("git", "for-each-ref", "--format=%(contents)%00%(contents:signature)", ref)
    contents, signature = raw.removesuffix(b"\n").split(b"\0")
    notes = contents.removesuffix(signature).decode("utf-8").replace("\r\n", "\n")
    validate_notes(notes)
    return notes


def create_tag(tag: str, source: Path) -> None:
    notes = source.read_text(encoding="utf-8-sig")
    validate_notes(notes)
    run("git", "tag", "-a", "--cleanup=verbatim", "-F", "-", tag, "HEAD",
        data=notes.encode("utf-8"))
    if read_tag(tag) != notes:
        raise ValueError("Tag annotation differs from the source. Do not push it.")
    print(f"Verified local tag {tag}. No refs were pushed.")


def verify_release(tag: str, notes: str, draft: bool) -> int:
    fields = "databaseId,tagName,name,isDraft,isPrerelease,body,assets"
    release = json.loads(run("gh", "release", "view", tag, "--json", fields))
    if (release["tagName"] != tag or release["name"] != tag
            or release["isDraft"] is not draft or release["isPrerelease"]):
        raise ValueError("Unexpected release tag, title or publication state")
    if release["body"].replace("\r\n", "\n") != notes:
        raise ValueError("GitHub Release Notes differ from the tag annotation")
    expected = {p.name: "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest() for p in ASSETS}
    assets = release["assets"]
    if len(assets) != len(expected) or {a["name"]: a["digest"] for a in assets} != expected:
        raise ValueError("Release assets differ from the checked-out blueprints")
    return release["databaseId"]


def publish(tag: str, notes: str) -> None:
    # Never adopt an existing draft or modify an already published release.
    if run("gh", "api", "--paginate", "repos/{owner}/{repo}/releases?per_page=100",
           "--jq", f'.[] | select(.tag_name == "{tag}") | .id').strip():
        raise ValueError(f"A draft or release already exists for {tag}")
    run("gh", "release", "create", tag, "--draft", "--verify-tag", "--title", tag,
        "--notes-file", "-", *(p.name for p in ASSETS), data=notes.encode("utf-8"))
    release_id = verify_release(tag, notes, draft=True)
    run("gh", "api", "--method", "PATCH", f"repos/{{owner}}/{{repo}}/releases/{release_id}",
        "-F", "draft=false", "-f", "make_latest=true")
    if verify_release(tag, notes, draft=False) != release_id:
        raise ValueError("Published release ID changed")
    print(f"Verified published release {tag}, notes and assets")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("tag", help="Create a local annotated tag without pushing")
    create.add_argument("--notes-file", type=Path, required=True)
    for name, help_text in (("check", "Verify an annotated tag without publishing"),
                            ("publish", "Create, verify and publish a new GitHub release")):
        commands.add_parser(name, help=help_text).add_argument("tag")
    args = parser.parse_args()
    try:
        tag = version_tag()
        if run("git", "status", "--porcelain", "--untracked-files=no"):
            raise ValueError("Commit tracked changes before preparing a release")
        if args.command == "tag":
            create_tag(tag, args.notes_file)
        else:
            if args.tag != tag:
                raise ValueError("Git tag does not match VERSION")
            notes = read_tag(tag)
            if args.command == "publish":
                publish(tag, notes)
            else:
                print(f"Verified {tag}, HEAD, Discovery version and Markdown")
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"Release check failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
