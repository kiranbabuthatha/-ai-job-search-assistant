"""The guard that keeps personal data out of commits, tried in a throwaway repository."""
import shutil
import subprocess

import pytest

from jobagent.config import ROOT


@pytest.fixture
def git(tmp_path):
    """A repository with the guard, somebody's private files, and an empty 'remote' to push to."""
    here = tmp_path / "project"
    shutil.copytree(ROOT / ".githooks", here / ".githooks")
    for name, text in {
        "templates/me.yaml": "name: SAM PRIVATE\ncontact:\n  phone: +49 30 1234567\n  email: sam.private@example.com\nexperience:\n- org: Sample Shop GmbH\n",
        "config.yaml": "google:\n  sheet_id: 1AbCdEfGhIjKlMnOp   # mine\n",
        "secrets/client.json": '{"installed": {"client_id": "my-client-id-0001", "project_id": "sample-project-77", "auth_uri": "https://accounts.google.com/o/oauth2/auth"}}',
    }.items():
        (here / name).parent.mkdir(exist_ok=True)
        (here / name).write_text(text)

    def run(*args, email="t@example.com"):
        r = subprocess.run(["git", "-c", "user.name=t", "-c", f"user.email={email}", *args], cwd=here, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr
    run("init", "-b", "main")
    run("config", "core.hooksPath", ".githooks")
    subprocess.run(["git", "init", "--bare", tmp_path / "remote.git"], capture_output=True)
    run("remote", "add", "origin", str(tmp_path / "remote.git"))
    run.here = here
    return run


@pytest.fixture
def repo(git):
    def commit(name, text, *options, **who):
        p = git.here / name
        p.parent.mkdir(exist_ok=True)
        p.write_text(text)
        git("add", "-f", name)
        result = git("commit", "-m", "x", *options, **who)
        git("rm", "--cached", "-f", name)
        return result
    return commit


def test_harmless_files_pass(repo):
    code, out = repo("a.py", "print('hello')\n")
    assert code == 0, out


@pytest.mark.parametrize("name,text", [
    ("config.yaml", "a: 1"), ("templates/me.yaml", "name: X"), ("secrets/x.json", "{}"), ("cv.pdf", "x"), (".env", "A=1"),
    ("notes.md", "Write to sam.private@example.com"), ("notes.md", "by Sam Private"), ("notes.md", "sheet 1AbCdEfGhIjKlMnOp"),
    ("notes.md", "worked at Sample Shop GmbH"), ("a.py", "KEY = 's" + "k-abcdefghijklmnopqrstuvwxyz'"), ("a.py", "open('/Us" + "ers/alexander/x')"),
    ("client_secret_1.json", "{}"), ("google_token.json", "{}"), ("docs/key.json", "{}"), (".env.local", "A=1"), ("docs/.env", "A=1"), ("config.old.yaml", "a: 1"),
    ("my.pem", "x"), ("photo.JPG", "x"), ("jobs.csv", "x"), ("notes.md", "project sample-project-77"), ("notes.md", "id my-client-id-0001"),
    ("notes.md", "gs" + "k_abcdefghijklmnopqrstuvwxyz"), ("notes.md", "123456789-abcdefghijk" + ".apps.googleusercontent.com"),
])
def test_personal_data_is_stopped(repo, name, text):
    code, out = repo(name, text)
    assert code != 0 and "Commit stopped" in out


def test_a_new_user_can_commit(git, repo):
    """Right after --init the IDs are empty, and the resume may still be the example."""
    shutil.copy(ROOT / "config.example.yaml", git.here / "config.yaml")
    shutil.copy(ROOT / "examples/resume.example.yaml", git.here / "templates/me.yaml")
    for name in ("config.example.yaml", "examples/resume.example.yaml", "jobagent/google_api.py"):
        code, out = repo(name, (ROOT / name).read_text())
        assert code == 0, out


def test_your_private_address_is_not_the_author(repo):
    code, out = repo("a.py", "x = 1\n", email="sam.private@example.com")
    assert code != 0 and "your Git identity" in out and "no-reply" in out


def test_a_clean_push_passes(git, repo):
    repo("a.py", "x = 1\n")
    code, out = git("push", "origin", "main")
    assert code == 0, out
    git("push", "origin", "main:old")
    assert git("push", "origin", "--delete", "old")[0] == 0


@pytest.mark.parametrize("name,text,who", [
    ("client_secret_1.json", "{}", {}), ("notes.md", "Call +49 30 1234567", {}), ("a.py", "x = 1", {"email": "sam.private@example.com"}),
])
def test_push_checks_commits_that_skipped_the_first_check(git, repo, name, text, who):
    """Also when a later commit removes the file again: it would stay readable in the history."""
    assert repo(name, text, "--no-verify", **who)[0] == 0
    git("commit", "-m", "remove it", "--no-verify", "--allow-empty")
    code, out = git("push", "origin", "main")
    assert code != 0 and "Push stopped" in out


def test_git_ignores_keys_everywhere(git):
    shutil.copy(ROOT / ".gitignore", git.here)
    names = ["client_secret_1.json", "google_token.json", "docs/key.json", ".env.local", "config.old.yaml", "my.pem", "photo.jpg", "cv.pdf", "jobs.csv", "templates/me.yaml"]
    kept = [".env.example", "config.example.yaml", "companies.yaml", "templates/layout.yaml"]
    ignored = git("check-ignore", "--no-index", *names, *kept)[1].split()
    assert ignored == names


def test_this_project_is_clean():
    if not (ROOT / ".git").exists():
        pytest.skip("not a git repository")
    r = subprocess.run([str(ROOT / ".githooks/pre-commit"), "--all"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
