import subprocess

import pytest


def git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True)


@pytest.fixture
def world(tmp_path):
    bare = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(bare), str(seed))
    for k, v in (("user.email", "lead@x.io"), ("user.name", "lead")):
        git(seed, "config", k, v)
    (seed / "README").write_text("hi\n")
    git(seed, "add", ".")
    git(seed, "commit", "-qm", "init")
    git(seed, "push", "-q", "origin", "HEAD:main")
    clones = {"lead": seed}
    for n in ("bob", "eve"):
        d = tmp_path / n
        git(tmp_path, "clone", "-q", str(bare), str(d))
        git(d, "config", "user.email", f"{n}@x.io")
        git(d, "config", "user.name", n)
        clones[n] = d
    return bare, clones
