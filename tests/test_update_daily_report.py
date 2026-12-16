import io
import os
import subprocess
import unittest
from email.message import EmailMessage
from unittest.mock import Mock, call, patch

import update_daily_report as report


HTML = b"<!DOCTYPE  html><html><body>" + b" " * (10 * 1024)
VALID = HTML + b"<script>const n = 1;</script></body></html>"
TRUNCATED = HTML + b"<script>const n = 1;"
BAD_JS = HTML + b"<script>const n = ;</script></body></html>"


def message(attachment=None, subject=report.SUBJECT_TAG, filename="index.html"):
    mail = EmailMessage()
    mail["Subject"] = subject
    mail.set_content("Task")
    if attachment is not None:
        mail.add_attachment(attachment, maintype="text", subtype="html", filename=filename)
    return mail.as_bytes()


def mailbox(messages):
    def uid(command, *args):
        if command == "SEARCH":
            return "OK", [b" ".join(messages)]
        if command == "FETCH":
            key, query = args
            if query != "(BODY.PEEK[])":
                raise AssertionError(f"Unsafe FETCH: {query}")
            return "OK", [(b"BODY[]", messages[key])]
        if command == "STORE":
            return "OK", []
        raise AssertionError(command)

    box = Mock()
    box.uid.side_effect = uid
    return box


def stores(box):
    return [c for c in box.uid.call_args_list if c.args[0] == "STORE"]


def seen(uid):
    return call("STORE", uid, "+FLAGS.SILENT", r"(\Seen)")


class ReportParserTests(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    @patch.object(subprocess, "run")
    def test_check_whole_script_only_at_end_even_without_path(self, run):
        parser = report.ReportParser()
        parser.handle_starttag("script", [])
        parser.handle_data("const n = ")
        parser.handle_data("1;")
        run.assert_not_called()
        parser.handle_endtag("script")
        parser.feed('<script src="external.js"></script><script type="application/json">{}</script>')
        parser.feed('<script type="module">export default 2;</script>')
        options = dict(check=True, timeout=15, env={"PATH": ""}, stderr=subprocess.PIPE)
        self.assertEqual(run.call_args_list, [
            call(["node", "--check", "--input-type=commonjs"], input=b"const n = 1;", **options),
            call(["node", "--check", "--input-type=module"], input=b"export default 2;", **options),
        ])

    def test_extra_doctype_whitespace(self):
        report.validate_report(VALID)

    def test_truncated_html_above_size_threshold(self):
        for data in (TRUNCATED, VALID.removesuffix(b"</html>")):
            with self.subTest(length=len(data)), self.assertRaisesRegex(ValueError, "closing"):
                report.validate_report(data)


@patch.object(report, "apply_report")
class PublishTests(unittest.TestCase):
    def test_ignore_unrelated_messages_without_marking_seen(self, apply):
        box = mailbox({
            b"1": message(),
            b"2": message(VALID, filename="other.html"),
            b"3": message(VALID, subject="Other"),
        })
        report.publish_reports(box)
        apply.assert_not_called()
        self.assertEqual(box.uid.call_args_list, [
            call("SEARCH", None, "UNSEEN", "SUBJECT", f'"{report.SUBJECT_TAG}"'),
            call("FETCH", b"1", "(BODY.PEEK[])"),
            call("FETCH", b"2", "(BODY.PEEK[])"),
            call("FETCH", b"3", "(BODY.PEEK[])"),
        ])

    def test_invalid_newest_falls_back_to_older_valid_report(self, apply):
        for bad, reason in ((TRUNCATED, "Missing HTML"), (BAD_JS, "SyntaxError")):
            with self.subTest(length=len(bad)), patch("sys.stderr", new_callable=io.StringIO) as log:
                apply.reset_mock()
                box = mailbox({b"9": message(VALID), b"10": message(bad)})
                report.publish_reports(box)
                self.assertIn(f"::warning::Skipping invalid report UID 10: {reason}", log.getvalue())
                apply.assert_called_once_with(VALID)
                self.assertEqual(stores(box), [seen(b"10"), seen(b"9")])

    def test_publish_only_newest_then_acknowledge_older_reports_first(self, apply):
        newest = VALID.replace(b"n = 1", b"n = 2")
        box = mailbox({b"10": message(newest), b"8": message(VALID), b"9": message()})
        apply.side_effect = lambda data: self.assertEqual(stores(box), [])
        report.publish_reports(box)
        apply.assert_called_once_with(newest)
        self.assertEqual(stores(box), [seen(b"8"), seen(b"10")])

    def test_all_invalid_acknowledged_without_publishing(self, apply):
        box = mailbox({b"1": message(TRUNCATED), b"2": message(b"")})
        with patch("sys.stderr", new_callable=io.StringIO) as log:
            report.publish_reports(box)
        self.assertEqual(log.getvalue().count("::warning::"), 2)
        apply.assert_not_called()
        self.assertEqual(stores(box), [seen(b"2"), seen(b"1")])

    def test_push_failure_leaves_valid_reports_unread(self, apply):
        box = mailbox({b"1": message(VALID), b"2": message(VALID)})
        apply.side_effect = subprocess.CalledProcessError(1, ["git", "push"])
        with self.assertRaises(subprocess.CalledProcessError):
            report.publish_reports(box)
        self.assertEqual(stores(box), [])

    def test_checker_failure_leaves_mail_unread(self, apply):
        for failure in (
            subprocess.TimeoutExpired("node", 15),
            subprocess.CalledProcessError(1, ["node"], stderr=b"out of memory"),
        ):
            with self.subTest(failure=failure), patch.object(subprocess, "run", side_effect=failure):
                box = mailbox({b"1": message(VALID)})
                with self.assertRaises(type(failure)):
                    report.publish_reports(box)
                apply.assert_not_called()
                self.assertEqual(stores(box), [])
