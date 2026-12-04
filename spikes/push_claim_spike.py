"""Phase 0 spike: N clones race to claim ONE task, then each claims its own, via push rejection."""
import os, random, subprocess, sys, tempfile, time, json
from concurrent.futures import ThreadPoolExecutor
N = int(sys.argv[1]) if len(sys.argv) > 1 else 6
BR = "ledger"
def g(cwd, *a, check=True):
    return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=check)
root = tempfile.mkdtemp(prefix="spike-")
bare = f"{root}/remote.git"
g(root, "init", "-q", "--bare", "-b", BR, bare)
seed = f"{root}/seed"; g(root, "clone", "-q", bare, seed)
for k, v in (("user.email", "s@x"), ("user.name", "s")): g(seed, "config", k, v)
open(f"{seed}/README", "w").write("ledger\n"); g(seed, "add", "."); g(seed, "commit", "-qm", "init"); g(seed, "push", "-q", "origin", BR)
names = ["alice", "bob", "chen", "dana", "eli", "fatima", "gus", "hana", "ivan", "jo"][:N]
clones = {}
for n in names:
    d = f"{root}/{n}"; g(root, "clone", "-q", bare, d)
    for k, v in (("user.email", f"{n}@x"), ("user.name", n)): g(d, "config", k, v)
    clones[n] = d
stats = {"retries": 0, "pushes": 0}
def claim(n, task, tries=12):
    d = clones[n]
    for i in range(tries):
        g(d, "fetch", "-q", "origin"); g(d, "reset", "-q", "--hard", f"origin/{BR}")
        p = f"{d}/claims/{task}.json"
        if os.path.exists(p):
            return ("lost", json.load(open(p))["owner"], i)
        os.makedirs(f"{d}/claims", exist_ok=True)
        json.dump({"owner": n, "ts": time.time()}, open(p, "w"))
        g(d, "add", "."); g(d, "commit", "-qm", f"claim {task} {n}")
        stats["pushes"] += 1
        r = g(d, "push", "-q", "origin", f"HEAD:{BR}", check=False)
        if r.returncode == 0: return ("won", n, i)
        stats["retries"] += 1
        time.sleep(random.uniform(0, 0.05 * 2 ** min(i, 5)))
    return ("error", None, tries)
t = time.time()
with ThreadPoolExecutor(N) as ex: same = list(ex.map(lambda n: claim(n, "T-same"), names))
print("same-task:", [(n, r[0]) for n, r in zip(names, same)])
assert sum(r[0] == "won" for r in same) == 1, "exactly one winner"
with ThreadPoolExecutor(N) as ex: diff = list(ex.map(lambda n: claim(n, f"T-{n}"), names))
assert all(r[0] == "won" for r in diff), diff
g(seed, "pull", "-q", "origin", BR)
files = sorted(os.listdir(f"{seed}/claims"))
assert len(files) == N + 1, files
print(f"N={N} ok claims={len(files)} pushes={stats['pushes']} rejected={stats['retries']} elapsed={time.time()-t:.1f}s")
