"""Exercise real Git tags locally. No test contacts a GitHub repository."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from tools import release


ROOT = Path(__file__).resolve().parents[1]
TAG = "v1.2.3"
NOTES = """## Upgrade from v1.2.2

### Changes
保留正體中文、Markdown 與 `inline code`。\x20\x20
Second line.

```sh
# keep this comment
echo '$HOME'
```

### Verification
- [Link](https://example.org/)
"""


def git(*args, data=None):
    return subprocess.run(["git", *args], input=data, stdout=subprocess.PIPE,
                          check=True, timeout=15).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(key, raising=False)
    git("init", "-q")
    git("config", "user.name", "Release Test")
    git("config", "user.email", "test@example.invalid")
    git("config", "tag.gpgSign", "false")
    git("config", "commit.gpgSign", "false")
    git("config", "core.autocrlf", "false")
    Path("VERSION").write_bytes(b"1.2.3\r\n")
    release.UPLOADER.write_text("'sw_version': '1.2.3'\n", encoding="utf-8")
    release.ASSETS[1].write_text("fixture\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "fixture")
    source = tmp_path / "notes.md"
    source.write_bytes(NOTES.replace("\n", "\r\n").encode("utf-8-sig"))
    return source


def cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["release.py", *args])
    return release.main()


def test_repository_version_and_ci_contract():
    assert release.version_tag() == "v" + (ROOT / "VERSION").read_text().strip()
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["publish-release"]["steps"]
    assert [step["run"] for step in steps if "run" in step] == [
        'python3 tools/release.py check "$GITHUB_REF_NAME"',
        'python3 tools/release.py publish "$GITHUB_REF_NAME"',
    ]


def test_tag_round_trip_and_overwrite_protection(repo, monkeypatch):
    assert cli(monkeypatch, "tag", "--notes-file", str(repo)) == 0
    raw = git("cat-file", "tag", TAG).split(b"\n\n", 1)[1]
    assert raw == NOTES.encode()
    assert release.read_tag(TAG) == NOTES
    assert cli(monkeypatch, "check", TAG) == 0
    before = git("rev-parse", TAG)
    repo.write_text("# Different\n\nChanged\n", encoding="utf-8")
    assert cli(monkeypatch, "tag", "--notes-file", str(repo)) == 1
    assert git("rev-parse", TAG) == before


def test_legacy_cleanup_strips_headings_and_is_rejected(repo):
    git("-c", "core.commentChar=#", "tag", "-a", "--cleanup=strip",
        "-F", "-", TAG, data=NOTES.encode())
    assert b"## Upgrade" not in git("cat-file", "tag", TAG)
    with pytest.raises(ValueError, match="heading"):
        release.read_tag(TAG)


def test_no_final_newline_and_custom_git_comment_character(repo):
    git("config", "core.commentChar", ";")
    text = "# Title\n\n; preserve this\n\nFinal line without newline"
    repo.write_bytes(text.encode())
    release.create_tag(TAG, repo)
    assert release.read_tag(TAG) == text


def test_tag_readback_detects_partial_loss(repo, monkeypatch):
    monkeypatch.setattr(release, "read_tag", lambda tag: NOTES.replace("### Changes", ""))
    with pytest.raises(ValueError, match="differs from the source"):
        release.create_tag(TAG, repo)


@pytest.mark.parametrize("text", ["", "  ", "no headings", "# Title\n\n## Subtitle", "# Title\n\nx\0"])
def test_bad_notes_never_create_tag(repo, text):
    repo.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        release.create_tag(TAG, repo)
    assert not git("tag", "-l")


@pytest.mark.parametrize("version", ["01.2.3", "1.2", "1.2.3-rc.1", "v1.2.3", "1.2.3\n\n", "1.2.4"])
def test_invalid_or_inconsistent_version(repo, version):
    Path("VERSION").write_text(version)
    with pytest.raises(ValueError):
        release.version_tag()


@pytest.mark.parametrize("count", [0, 2])
def test_discovery_version_must_be_unique(repo, count):
    release.UPLOADER.write_text("'sw_version': '1.2.3'\n" * count)
    with pytest.raises(ValueError, match="sw_version"):
        release.version_tag()


def test_wrong_tag_lightweight_and_wrong_commit(repo, monkeypatch):
    assert cli(monkeypatch, "check", "v1.2.4") == 1
    git("tag", TAG)
    with pytest.raises(ValueError, match="annotated"):
        release.read_tag(TAG)
    git("tag", "-a", "-m", "other", "older")
    git("commit", "--allow-empty", "-qm", "advance")
    with pytest.raises(ValueError, match="HEAD"):
        release.read_tag("older")


def test_uncommitted_change_blocks_tag(repo, monkeypatch):
    release.ASSETS[1].write_text("uncommitted")
    assert cli(monkeypatch, "tag", "--notes-file", str(repo)) == 1
    assert not git("tag", "-l")


@pytest.mark.parametrize("fault", [
    None, "exists", "heading", "truncated", "tag", "digest", "published", "public", "wrong-id",
])
def test_github_publication(repo, monkeypatch, fault):
    release.create_tag(TAG, repo)
    real_run = release.run
    calls = []

    def fake(*args, data=None):
        if args[0] != "gh":
            return real_run(*args, data=data)
        calls.append(args)
        if "--paginate" in args:
            return b"123" if fault == "exists" else b""
        if args[1:3] == ("release", "create"):
            assert "--draft" in args and "--verify-tag" in args
            assert args[args.index("--notes-file") + 1] == "-"
            assert data == NOTES.encode()
            return b""
        if "PATCH" in args:
            assert "repos/{owner}/{repo}/releases/42" in args
            return b""
        assert args[1:3] == ("release", "view")
        draft = not any("PATCH" in call for call in calls)
        body = NOTES.replace("\n", "\r\n")
        if fault == "heading":
            body = body.replace("### Changes", "")
        if fault == "truncated" or (fault == "published" and not draft):
            body = body[:30]
        assets = [{"name": p.name, "digest": "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()}
                  for p in release.ASSETS]
        if fault == "digest":
            assets[0]["digest"] = "wrong"
        release_id = 43 if fault == "wrong-id" and not draft else 42
        return json.dumps(dict(databaseId=release_id, tagName="v1.2.4" if fault == "tag" else TAG,
                               name=TAG, isDraft=draft and fault != "public", isPrerelease=False, body=body,
                               assets=assets)).encode()

    monkeypatch.setattr(release, "run", fake)
    assert cli(monkeypatch, "publish", TAG) == (0 if fault is None else 1)
    assert sum("PATCH" in call for call in calls) == int(fault in (None, "published", "wrong-id"))
    if fault == "exists":
        assert len(calls) == 1
    if fault in (None, "published", "wrong-id"):
        assert sum(call[1:3] == ("release", "view") for call in calls) == 2
