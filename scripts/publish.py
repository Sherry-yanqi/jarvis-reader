"""Run only in a disposable full checkout. All writers fast-forward main."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from .build import render
from .evaluate import evaluate
from .inbox import receive
from .merge_update import merge
from .validate import ROOT, audit, immutable, load, now, require, save

BRANCH = "refs/heads/main"


def git(*args):
    env = os.environ.copy()
    for key in ("GMAIL_USER", "GMAIL_APP_PASSWORD", "PUBLIC_REVIEW_KEY", "REPORT_SENDER"):
        env.pop(key, None)
    return subprocess.check_output(["git", *args], text=True, env=env).strip()


def latest():
    git("fetch", "--quiet", "origin", BRANCH)
    return git("rev-parse", "FETCH_HEAD")


def guard(sha):
    require(sha == latest() == git("rev-parse", "HEAD"), "stale release")


def refresh():
    head = latest()
    require(not git("status", "--porcelain", "--untracked-files=no"), "dirty runner")
    require(not git("diff", "--name-only", "HEAD", head, "--", ".", ":(exclude)data"),
            "code changed; restart from main")
    git("switch", "--quiet", "--detach", head)
    audit()
    return head


def commit(parent, data, label):
    immutable(load(), data)
    save(data)
    git("add", "--", "data")
    git("commit", "--quiet", "-m", label)
    try:
        git("push", "--quiet", "origin", "HEAD:" + BRANCH)
    except subprocess.CalledProcessError:
        if latest() == parent:
            raise
        return False
    return True


def ingest(batch):
    for _ in range(3):
        parent = refresh()
        data = load()
        updated = merge(data, batch)
        if updated is data:
            return
        print("received validated update")
        render(updated)
        if commit(parent, updated, "Record reviewed daily batch"):
            print("data committed", git("rev-parse", "HEAD"))
            return
    raise RuntimeError("concurrent writer: retry from main")


def prepare(directory, replay=False):
    for _ in range(3):
        head = refresh()
        data = load()
        events = data["evaluations"]
        count = len(events)
        evaluate(data)
        if len(events) == count:
            break
        if commit(head, data, "Record new verification events"):
            head = git("rev-parse", "HEAD")
            break
    else:
        raise RuntimeError("concurrent evaluation")

    if os.environ.get("FETCH_PRICES") == "true":
        from .fetch_prices import update
        price_path = ROOT / "data/prices.json"
        previous = price_path.read_bytes() if price_path.exists() else None
        try:
            cached = json.loads(previous) if previous else {}
            result = update(price_path, data["companies"])
        except (OSError, ValueError) as exc:
            print("::warning::prices unavailable: " + type(exc).__name__)
        else:
            if result["quotes"] != cached.get("quotes", {}):
                git("add", "--", "data/prices.json")
                git("commit", "--quiet", "-m", "Refresh daily closing prices")
                git("push", "--quiet", "origin", "HEAD:" + BRANCH)
                head = git("rev-parse", "HEAD")
            elif previous is not None:
                price_path.write_bytes(previous)
            else:
                price_path.unlink(missing_ok=True)

    meta = data["meta"]
    if not meta["as_of"]:
        return None
    receipts = meta["receipts"]
    if receipts and not replay:
        previous = receipts[-1]["revision"]
        git("merge-base", "--is-ancestor", previous, head)
        if (receipts[-1]["batches"] == list(meta["batches"]) and
                not git("diff", "--name-only", previous, head, "--", "scripts", "templates",
                        "data/evaluations.json", "data/companies.json", "data/prices.json")):
            return None
    page, visible = render(data)
    directory.mkdir()
    (directory / "index.html").write_bytes(page)
    guard(head)
    return dict(revision=head, visible=visible, batches=list(meta["batches"]),
                page_sha256=hashlib.sha256(page).hexdigest())


def confirm(plan, run):
    guard(plan["revision"])
    data = load()
    receipts = data["meta"]["receipts"]
    known = {bid for r in receipts for bid in r["commits"]}
    commits = {}
    for bid in plan["batches"]:
        if bid not in known:
            commits[bid] = git("log", "--first-parent", "--reverse", "--format=%H",
                               "-G", '^    "' + bid + '":', "--", "data/meta.json").splitlines()[0]
    receipts.append(dict(plan, published_at=now(), run=run, commits=commits))
    require(commit(plan["revision"], data, "Record successful Pages publication"), "receipt conflict")
    print("published", plan["revision"])


def main(command):
    require(Path.cwd() == ROOT and os.environ.get("GITHUB_REF") == BRANCH
            and os.environ.get("GITHUB_ACTIONS") == "true")
    folder = Path(os.environ["RUNNER_TEMP"])
    proof = folder / "release.json"
    if command in ("receive", "replay"):
        if command == "receive":
            receive(ingest)
        plan = prepare(folder / "reader-pages", command == "replay")
        if plan:
            proof.write_text(json.dumps(plan))
            with open(os.environ["GITHUB_OUTPUT"], "a") as output:
                print("ready=true", file=output)
    elif command == "guard":
        plan = json.loads(proof.read_text())
        guard(plan["revision"])
        page = folder / "reader-pages" / "index.html"
        require(hashlib.sha256(page.read_bytes()).hexdigest() == plan["page_sha256"])
    elif command == "confirm":
        confirm(json.loads(proof.read_text()), os.environ["GITHUB_RUN_ID"])


if __name__ == "__main__":
    main(sys.argv[1])
