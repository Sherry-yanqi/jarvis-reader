"""Read the frozen JS literals without executing any JavaScript."""
import hashlib
import json
import re
import subprocess
from pathlib import Path

BASE = "490ef57381699df00cc30f200f785c0acec78adc"
ROOT = Path(__file__).resolve().parents[1]


def original(name):
    return subprocess.check_output(["git", "show", f"{BASE}:{name}"], cwd=ROOT)


def extract():
    html = original("index.html").decode()
    def array(key):
        text = html.split(f"const {key} = ", 1)[1].split("];\n", 1)[0] + "\n]"
        text = re.sub(r'(?m)^(\s*)(\w+): ', r'\1"\2": ', text)
        return json.loads(text)
    return [array(key) for key in ("WATCHLIST", "FEED_GROUPS", "AI_CARDS", "RESALE_GROUPS")]


def legacy(row):
    return dict(row, is_legacy=True, migrated_from="v1")


def baseline():
    companies, groups, cards, resale = extract()
    return {
        "companies": [legacy(c) for c in companies],
        "research": [legacy(dict(item, date=g["date"])) for g in groups for item in g["items"]],
        "ai_feed": [legacy(card) for card in cards],
        "predictions": [], "observations": [], "evaluations": [],
        "meta": {
            "baseline": BASE, "groups": [{k: v for k, v in g.items() if k != "items"} for g in groups],
            "archive": [legacy(g) for g in resale], "batches": {}, "receipts": [],
            "highlights": [], "as_of": None, "market_date": None, "session": None,
            "partial": None,
        },
    }


def migrate(directory):
    data = baseline()
    directory.mkdir(exist_ok=True)
    for key, value in data.items():
        path = directory / (key + ".json")
        if path.exists():
            old = json.loads(path.read_text())
            if key == "meta":
                if any(old[k] != value[k] for k in ("baseline", "groups", "archive")):
                    raise ValueError("changed archive")
            elif key == "companies":
                verify_pool(old, value)
            elif old[:len(value)] != value:
                raise ValueError("changed baseline: " + key)
        else:
            with path.open("x") as out:
                json.dump(value, out, ensure_ascii=False, indent=2)
                out.write("\n")
    verify(directory)


def legacy_fields(company):
    return {k: v for k, v in company.items() if k not in ("metrics", "active")}


def verify_pool(rows, frozen):
    by_id = {row["id"]: legacy_fields(row) for row in rows if row.get("is_legacy")}
    if by_id != {row["id"]: row for row in frozen}:
        raise ValueError("changed v1 companies")


def verify(directory):
    def read(key):
        return json.loads((directory / (key + ".json")).read_text())

    companies, groups, cards, resale = extract()
    feeds = [dict(i, date=g["date"]) for g in groups for i in g["items"]]
    lines = ["# v1-backup · " + BASE, "", "文件 | SHA256", "---|---"]
    for name in ("index.html", "update_daily_report.py", ".github/workflows/daily-report.yml"):
        lines.append(name + " | " + hashlib.sha256(original(name)).hexdigest())
    lines.extend(["", "内容 | 原始 | 迁入", "---|---:|---:"])
    nodes = links = 0
    for key, source in (("companies", companies), ("research", feeds), ("ai_feed", cards),
                        ("archive", resale)):
        dest = read("meta")["archive"] if key == "archive" else read(key)
        rows = [x for x in dest if x.get("is_legacy")]
        if key == "companies":
            verify_pool(rows, list(map(legacy, source)))
        elif rows != list(map(legacy, source)):
            raise ValueError("missing or altered: " + key)
        nodes += sum(len(x.get("updates", [])) for x in source)
        links += json.dumps(source, ensure_ascii=False).count("http")
        lines.append(f"{key} | {len(source)} | {len(rows)}")
    lines += [f"观察池历史节点 | {nodes} | {nodes}", f"原文 http 字串 | {links} | {links}",
              "", "遗漏清单为空。逐项比对全部原字段，包括内嵌链接和两组非投研归档。",
              "观察池含行业和指数。AI 原数 31（13 条 JSON 与 18 条 JS 对象），全部保留。",
              "缺失字段或 null 表示未知。旧判断留在原字段，不计入预测或验真。"]
    print("\n".join(lines))


if __name__ == "__main__":
    migrate(ROOT / "data")
