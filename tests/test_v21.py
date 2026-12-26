import hmac
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import inbox, publish
from scripts.build import bounded, render
from scripts.evaluate import decide, evaluate
from scripts.merge_update import merge
from scripts.migrate import baseline, migrate
from scripts.validate import ROOT, digest, immutable, load, save, text

T = "2027-01-02T12:00:00Z"
P = dict(prediction_id="p", company="wl-cmb", original="预测净息差",
         metric="净息差", unit="%", period="2026Q4", operator=">=", threshold=2,
         tolerance=0.1, falsify_operator="<", falsify_threshold=1, deadline="2027-03-01T00:00:00Z")
O = dict(id="o", company="wl-cmb", metric="净息差", unit="%", period="2026Q4",
         value=1.9, stage="final", disclosed_at="2027-01-02T10:00:00Z", source="https://example.org/")
SENDER = "review" + chr(64) + "example.invalid"
KEY = os.urandom(32).hex()


def batch(key="a", **kw):
    return dict({"batch_id": key, "as_of": "2026-01-01T00:00:00Z"}, **kw)


def mail(body, name="jarvis_update.json", signed=True):
    msg = EmailMessage()
    msg["From"] = SENDER
    msg["Subject"] = inbox.SUBJECT
    if signed:
        msg["X-Jarvis-Signature"] = hmac.digest(KEY.encode(), SENDER.encode()+b"\n"+body, "sha256").hex()
    msg.set_content("Reviewed")
    msg.add_attachment(body, maintype="application", subtype="json", filename=name)
    return msg.as_bytes()


def article(key, day):
    return dict(id=key, date=day, title="行业研究", fact="事实", meaning="意义",
                condition="条件", source="https://example.org", companies=["wl-cmb"])


class Rules(unittest.TestCase):
    def test_01_duplicate_mail(self):
        box = Mock()
        msg = mail(json.dumps(batch()).encode())
        replies = [("OK", [b"RFC822.SIZE 2000"]), ("OK", [(None, msg)]), ("OK", [])]
        box.uid.side_effect = [("OK", [b"1 2"])] + replies * 2
        states = [load()]
        inbox.collect(box, SENDER, KEY, lambda b: states.append(merge(states[-1], b)))
        self.assertEqual(len(states), 3)
        self.assertIs(states[1], states[2])
        self.assertEqual(sum("(BODY.PEEK[])" in c.args for c in box.uid.call_args_list), 2)

    def test_02_batch_conflict(self):
        with self.assertRaises(ValueError):
            merge(merge(load(), batch()), batch(partial=True))

    def test_03_late_fact(self):
        new = batch("new", highlights=["wl-cmb"], as_of=T, market_date=T[:10])
        late = batch("late", highlights=["wl-catl"], observations=[O])
        d = merge(merge(load(), new, T), late, T)
        self.assertEqual(d["meta"]["highlights"], ["wl-cmb"])
        self.assertEqual(d["meta"]["market_date"], T[:10])
        self.assertEqual(d["observations"][-1]["value"], 1.9)

    def test_08_history(self):
        d = merge(load(), batch(predictions=[P]), T)
        for altered in ([], [dict(P, original="changed")]):
            with self.assertRaises(ValueError):
                immutable(d, dict(d, predictions=altered))
        with self.assertRaises(ValueError):
            merge(d, batch("b", predictions=[dict(P, threshold=0)]), T)
        for field in ("is_legacy", "migrated_from"):
            with self.assertRaises(ValueError):
                merge(d, batch("b", predictions=[dict(P, **{field: True})]), T)
        self.assertEqual(len(merge(d, batch("c", predictions=[P]), T)["predictions"]), 1)
        withdrawn = dict(prediction_id="cancel", supersedes_id="p", withdrawal="撤销")
        after = merge(d, batch("d", predictions=[withdrawn]), T)
        self.assertEqual(after["evaluations"][-1]["status"], "已撤销")

    def test_09_forged_clock(self):
        for field in ("created_at", "accepted_at", "published_at"):
            with self.assertRaises(ValueError):
                merge(load(), batch(predictions=[dict(P, **{field: T})]), T)
        data = merge(load(), batch(predictions=[P], observations=[O]), T)
        self.assertEqual(data["evaluations"][-1]["status"], "无法验证")

    def test_10_period_unit(self):
        for key in ("period", "unit", "metric"):
            data = merge(load(), batch(predictions=[P], observations=[dict(O, **{key:"other"})]), T)
            self.assertEqual(data["evaluations"][-1]["status"], "待验证")

    def test_11_missing_fact(self):
        d = merge(load(), batch(predictions=[P]), T)
        evaluate(d, P["deadline"])
        self.assertEqual(d["evaluations"][-1]["status"], "无法验证")
        with self.assertRaises(ValueError):
            merge(d, batch("b", observations=[dict(O, value=None)]), T)

    def test_12_authority_and_verdicts(self):
        with self.assertRaises(ValueError):
            merge(load(), batch(evaluations=[{"status": "符合预期"}]))
        for v, stage, expected in [(1.9,"final","符合预期"), (1.89,"final","出现偏差"),
                                   (0.9,"final","已证伪"), (2,"interim","待验证")]:
            d = merge(load(), batch(predictions=[P]), "2027-01-01T00:00:00Z")
            d["meta"]["receipts"].append(dict(visible=["p"], published_at="2027-01-01T01:00:00Z"))
            d = merge(d, batch("b", observations=[dict(O, value=v, stage=stage)]), T)
            self.assertEqual(d["evaluations"][-1]["status"], expected)
            proof = {digest(d["observations"][-1]): O["disclosed_at"]}
            with patch("scripts.evaluate.decode", return_value=proof):
                evaluate(d, T)
                self.assertEqual(d["evaluations"][-1]["status"], expected)

    def test_13_markup_url_and_limits(self):
        row = dict(article("bad", T[:10]), title='</script><script>alert(1)</script>')
        page = render(merge(load(), batch(as_of=T, research=[row]), T))[0]
        self.assertNotIn(b"<script>alert", page)
        self.assertIn(b"&lt;script&gt;", page)
        for bad in ("javascript:alert(1)", "data:text/html,test", "https://host/\"onload="):
            with self.assertRaises(ValueError):
                merge(load(), batch(as_of=T, research=[dict(row, source=bad)]), T)
        with patch("sys.stderr"):
            self.assertEqual(len(bounded(bytes(600000))), 600000)
        with self.assertRaisesRegex(ValueError, "page exceeds 600 KB"):
            bounded(bytes(600001))
        with patch("sys.stderr") as err:
            bounded(bytes(350001))
            self.assertTrue(err.write.called)

    def test_14_mail_boundaries(self):
        raw = mail(b'{}')
        for msg in (mail(b'{}', "../file"), mail(b"x"*128001),
                    raw.replace(b"e30=", b"W10=")):
            with self.assertRaises(ValueError):
                inbox.parse(msg, SENDER, KEY)
        for sender, key in ((SENDER+"x", KEY), (SENDER, KEY[::-1])):
            with self.assertRaises(ValueError):
                inbox.parse(raw, sender, key)
        with self.assertRaises(ValueError):
            inbox.parse(mail(b'{"batch_id":"b","batch_id":"c"}'), SENDER, KEY)
        with self.assertRaises(ValueError):
            merge(load(), batch(template="../../index.html"))
        box = Mock()
        box.uid.side_effect = [("OK",[b"1"]), ("OK",[b"RFC822.SIZE 999999"])]
        inbox.collect(box, SENDER, KEY, self.fail)
        self.assertEqual(box.uid.call_count, 2)

    def test_15_migrate_twice(self):
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print"):
            folder = Path(tmp)
            migrate(folder)
            snapshot = load(folder)
            migrate(folder)
            self.assertEqual(snapshot, load(folder))
            self.assertEqual([len(snapshot[k]) for k in ("companies","research","ai_feed")], [11,19,31])

    def test_16_year(self):
        d = baseline()
        sizes = []
        for i in range(365):
            day = str(date(2027,1,1) + timedelta(days=i))
            at = day+"T12:00:00Z"
            news = [article(f"r{i}-{j}", day) for j in range(3)]
            ai = [dict(id=f"a{i}-{j}", date=day, title="新技术", category="系统优化",
                       summary="方法", source=f"https://example.org/{i}-{j}") for j in range(3)]
            d = merge(d, batch(str(i), as_of=at, research=news, ai_feed=ai), at)
            page, _ = render(d)
            sizes.append(len(page))
        self.assertEqual(page.count(b"<article "), 71)
        self.assertLessEqual(max(sizes), 300000)
        self.assertEqual(len(d["research"]), 19+1095)
        self.assertEqual(len(d["ai_feed"]), 31+1095)
        print("365 days, peak bytes", max(sizes), "retained", len(d["research"]), len(d["ai_feed"]))


class ReviewFixes(unittest.TestCase):
    def test_optional_signature_and_unsigned_boundaries(self):
        raw = mail(json.dumps(batch()).encode(), signed=False)
        self.assertEqual(inbox.parse(raw, SENDER), batch())
        self.assertEqual(inbox.parse(raw, SENDER, KEY), batch())
        self.assertEqual(inbox.parse(mail(b"{}"), SENDER), {})
        with self.assertRaises(ValueError):
            inbox.parse(raw, SENDER + "x")
        with self.assertRaises(ValueError):
            inbox.parse(raw.replace(inbox.SUBJECT.encode(), b"wrong"), SENDER)
        with self.assertRaises(ValueError):
            inbox.parse(mail(b"{}", "other.json", signed=False), SENDER)
        with self.assertRaises(ValueError):
            merge(load(), inbox.parse(mail(b'{"extra":1}', signed=False), SENDER))

    def test_receive_without_key(self):
        raw = mail(json.dumps(batch()).encode(), signed=False)
        with patch.dict(os.environ, dict(REPORT_SENDER=SENDER, GMAIL_USER=SENDER,
                                        GMAIL_APP_PASSWORD="test"), clear=True), \
                patch.object(inbox.imaplib, "IMAP4_SSL") as connect:
            box = connect.return_value.__enter__.return_value
            box.login.return_value = box.select.return_value = ("OK", [])
            box.uid.side_effect = [("OK", [b"1"]), ("OK", [b"RFC822.SIZE 2000"]),
                                   ("OK", [(None, raw)]), ("OK", [])]
            with patch.object(publish, "refresh", return_value="parent"), \
                    patch.object(publish, "commit", return_value=True) as commit, \
                    patch.object(publish, "git"):
                inbox.receive(publish.ingest)
            commit.assert_called_once()
            self.assertIn(batch()["batch_id"], commit.call_args.args[1]["meta"]["batches"])

            os.environ.update(REQUIRE_REVIEW_SIGNATURE="true", PUBLIC_REVIEW_KEY=KEY)
            box.uid.side_effect = [("OK", [b"1"]), ("OK", [b"RFC822.SIZE 2000"]),
                                   ("OK", [(None, raw)])]
            with self.assertRaisesRegex(ValueError, "rejected update"):
                inbox.receive(self.fail)

    def test_public_language_and_private_details(self):
        for phrase in ("@handle", "作者 ＠handle", "机构持仓、行业仓位、公开成本价", "@", "＠"):
            text(phrase)
        for phrase in ("联系 analyst+news@example.org。", "地址 user＠example.com", "我的持仓",
                       "我的仓位", "我的成本价", "交割单", "我的交易", "已落地", "底仓红线"):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                text(phrase)

    def test_public_source_chronology_and_review_override(self):
        published = "2027-01-01T12:00:00Z"
        p = dict(P, batch="first", accepted_at=published)
        fact = dict(O, batch="second")
        for scheme in ("http", "https"):
            row = dict(fact, source=scheme + "://example.org/result")
            self.assertEqual(decide(p, row, published, {}), "符合预期")
        for row in (dict(fact, source="javascript:alert(1)"), dict(fact, source=""),
                    dict(fact, batch="first"), dict(fact, disclosed_at=published),
                    dict(fact, disclosed_at="2027-03-02T00:00:00Z")):
            self.assertEqual(decide(p, row, published, {}), "无法验证")
        for stamp in (None, "2027-01-01T11:59:59Z"):
            self.assertEqual(decide(p, fact, stamp, {}), "无法验证")
        self.assertEqual(decide(p, fact, published, {digest(fact): T}), "无法验证")
        self.assertEqual(decide(p, dict(fact, disclosed_at=P["deadline"]), published, {}), "符合预期")

    def test_configurable_pool(self):
        before = load()
        data = load()
        data["companies"].append(dict(id="wl-test", name="测试公司", metrics=["订单量", "A&B"]))
        immutable(before, data)
        page = render(data)[0].decode()
        self.assertIn(f"共 {len(before["companies"]) + 1} 个观察对象", page)
        self.assertIn('id="c-wl-test"', page)
        self.assertIn("订单量　数据不足", page)
        self.assertIn("A&amp;B", page)
        data["companies"].pop()
        data["companies"][0]["active"] = False
        immutable(before, data)
        page = render(data)[0].decode()
        self.assertIn(f"共 {len(before["companies"]) - 1} 个观察对象", page)
        self.assertNotIn('id="c-wl-catl"', page)
        data["companies"][0]["business"] = "changed"
        with self.assertRaises(ValueError):
            immutable(before, data)


class Delivery(unittest.TestCase):
    """Exercise the real transport against an isolated bare remote."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(os.environ, GIT_AUTHOR_NAME="Test", GIT_COMMITTER_NAME="Test",
                        GIT_AUTHOR_EMAIL=SENDER, GIT_COMMITTER_EMAIL=SENDER)
        self.env.pop("PYTHONPATH", None)
        self.one = self.root/"one"
        self.two = self.root/"two"
        self.git(self.root, "init", "-q", "-b", "main", "one")
        for name in ("scripts", "templates", "data"):
            shutil.copytree(ROOT/name, self.one/name, ignore=shutil.ignore_patterns("__pycache__"))
        save(baseline(), self.one/"data")
        for name in ("index.html", "update_daily_report.py", ".gitignore"):
            shutil.copy(ROOT/name, self.one/name)
        self.git(self.one, "add", ".")
        self.git(self.one, "commit", "-qm", "seed")
        self.git(self.root, "clone", "-q", "--bare", "one", "remote")
        self.git(self.one, "remote", "add", "origin", str(self.root/"remote"))
        self.git(self.root, "clone", "-q", "remote", "two")

    def git(self, cwd, *args):
        return subprocess.check_output(["git", *args], cwd=cwd, env=self.env)

    def worker(self, cwd, body, fail=False):
        code = "from scripts.publish import *\nfrom scripts.merge_update import merge\n" + body
        process = subprocess.run([sys.executable, "-c", code], cwd=cwd, env=self.env,
                                 capture_output=True, text=True, timeout=45)
        self.assertEqual(process.returncode != 0, fail, process.stderr)
        return process.stderr

    def test_04_parallel_runners(self):
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.worker, folder, f"ingest({batch(key)!r})")
                    for key, folder in zip("ab", (self.one, self.two))]
            for job in jobs:
                job.result()
        self.worker(self.one, 'refresh(); assert set(load()["meta"]["batches"]) == {"a","b"}')

    def test_05_non_fast_forward(self):
        # Hold a validated parent until another runner pushes, then lose the race.
        parent = self.git(self.one, "rev-parse", "HEAD").decode().strip()
        self.worker(self.two, f"ingest({batch('winner')!r})")
        stderr = self.worker(self.one, f"""
assert not commit('{parent}', merge(load(), {batch()!r}), 'stale')
ingest({batch()!r})
assert len(load()['meta']['batches']) == 2
""")
        self.assertIn("rejected", stderr)

    def test_06_failed_deployment_retry(self):
        error = self.worker(self.one, f"""
ingest({batch(predictions=[P])!r})
prepare(Path('first'))
raise RuntimeError("simulated Pages outage")
""", fail=True)
        self.assertIn("simulated Pages outage", error)
        self.worker(self.two, """
plan = prepare(Path('retry'))
assert not load()['meta']['receipts']
assert list(Path('retry').iterdir()) == [Path('retry/index.html')]
assert plan['visible'] == ['p']
confirm(plan, 'run2')
assert len(load()['predictions']) == 1
assert load()['meta']['receipts'][0]['commits']['a'] == plan['revision']
assert prepare(Path('duplicate')) is None
""")
        self.assertEqual((self.one/"first/index.html").read_bytes(), (self.two/"retry/index.html").read_bytes())

    def test_07_stale_after_new_deploy(self):
        self.worker(self.one, f"ingest({batch()!r}); prepare(Path('old'))")
        self.worker(self.two, f"ingest({batch('b')!r}); confirm(prepare(Path('new')), 'run')")
        err = self.worker(self.one, "guard(git('rev-parse','HEAD'))", fail=True)
        self.assertIn("stale release", err)

    def test_17_switch_and_rollback(self):
        workflow = (ROOT/".github/workflows/daily-report.yml").read_text()
        for cond in ("!= 'v2'", "== 'v2'"):
            self.assertIn("vars.READER_VERSION " + cond, workflow)
        self.assertEqual(workflow.count("group: daily-report-pages"), 1)
        v1 = self.git(self.one, "show", "HEAD:index.html")
        site = self.root/"site.html"
        site.write_bytes(v1)
        self.worker(self.one, f"ingest({batch()!r}); confirm(prepare(Path('site')), 'run')")
        shutil.copy(self.one/"site/index.html", site)
        self.assertIn(b"RESEARCH", site.read_bytes())
        self.assertNotEqual(site.read_bytes(), v1)
        # Run the workflow's actual v1 artifact assembly in replay mode.
        import textwrap
        block = workflow.split('          PUBLISHED_SHA: ', 1)[1].split('run: |', 1)[1].split('\n\n', 1)[0]
        shell = textwrap.dedent(block).replace("${{ inputs.replay }}", "true")
        subprocess.run(["bash", "-euc", shell], cwd=self.one,
                       env=dict(self.env, RUNNER_TEMP=str(self.root)), check=True)
        shutil.copy(self.root/"daily-report/index.html", site)
        self.assertEqual(site.read_bytes(), v1)
        self.worker(self.one, "assert prepare(Path('again'), True)")
