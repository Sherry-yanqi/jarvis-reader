"""Publish daily-report attachments from Gmail to origin/main in one pass."""

import imaplib
import os
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
import ssl
import subprocess
import sys


SUBJECT_TAG = "[Jarvis-Task-Grok]"
REPORT = "index.html"
PUBLISH_REF = "refs/heads/main"
REPO = Path(__file__).resolve().parent


def imap_result(reply):
    status, data = reply
    if status != "OK":
        raise imaplib.IMAP4.error(f"IMAP command returned {status}")
    return data


def unread_reports(mailbox):
    (uids,) = imap_result(
        mailbox.uid("SEARCH", None, "UNSEEN", "SUBJECT", f'"{SUBJECT_TAG}"')
    )
    for uid in sorted((uids or b"").split(), key=int):
        data = imap_result(mailbox.uid("FETCH", uid, "(BODY.PEEK[])"))
        raw = next((item[1] for item in data if isinstance(item, tuple)), None)
        if raw is None:
            raise imaplib.IMAP4.error(f"Missing message body for UID {uid.decode()}")

        message = BytesParser(policy=policy.default).parsebytes(raw)
        if SUBJECT_TAG not in str(message.get("Subject", "")):
            continue
        for part in message.iter_attachments():
            if part.get_filename() == REPORT and not part.is_multipart():
                attachment = part.get_payload(decode=True)
                if attachment is not None:
                    yield uid, attachment
                    break


def git(*args, capture_output=False):
    env = os.environ.copy()
    env.pop("GMAIL_APP_PASSWORD", None)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args], cwd=REPO, env=env, check=True,
        capture_output=capture_output, text=True,
    ).stdout


class ReportParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.has_doctype = False
        self.has_end = False
        self.in_script = False
        self.script_type = None
        self._script_buf = []

    def handle_decl(self, decl):
        if " ".join(decl.lower().split()) == "doctype html":
            self.has_doctype = True

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_script = True
            self._script_buf.clear()
            attributes = dict(attrs)
            self.script_type = None
            if "src" not in attributes:
                kind = (attributes.get("type") or "").strip().lower()
                if kind == "module":
                    self.script_type = "module"
                elif not kind or "javascript" in kind or "ecmascript" in kind:
                    self.script_type = "commonjs"

    def handle_data(self, data):
        if self.in_script and self.script_type:
            self._script_buf.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.in_script:
            self.in_script = False
            if self.script_type:
                try:
                    subprocess.run(
                        ["node", "--check", f"--input-type={self.script_type}"],
                        input="".join(self._script_buf).encode("utf-8"),
                        check=True,
                        timeout=15,
                        env={"PATH": os.environ.get("PATH", "")},
                        stderr=subprocess.PIPE,
                    )
                except subprocess.CalledProcessError as error:
                    # A broken checker must not consume unread reports.
                    if error.returncode != 1 or b"SyntaxError:" not in (error.stderr or b""):
                        raise
                    raise ValueError("SyntaxError in inline JavaScript") from error
        elif tag == "html":
            self.has_end = True


def validate_report(attachment):
    if len(attachment) < 10 * 1024:
        raise ValueError("Report is smaller than 10 KB")
    parser = ReportParser()
    parser.feed(attachment.decode("utf-8"))
    parser.close()
    if not parser.has_doctype or not parser.has_end or parser.in_script:
        raise ValueError("Missing HTML doctype, closing </html> or </script>")


def mark_seen(mailbox, uid):
    imap_result(mailbox.uid("STORE", uid, "+FLAGS.SILENT", r"(\Seen)"))


def publish_reports(mailbox):
    # UIDs increase in mailbox arrival order. Try the newest report first.
    reports = list(unread_reports(mailbox))
    while reports:
        uid, attachment = reports.pop()
        try:
            validate_report(attachment)
        except ValueError as error:
            print(
                f"::warning::Skipping invalid report UID {uid.decode()}: {error}",
                file=sys.stderr,
            )
            mark_seen(mailbox, uid)
            continue

        apply_report(attachment)
        # Acknowledge the published UID last to prevent rollback on a STORE retry.
        for older_uid, _ in reports:
            mark_seen(mailbox, older_uid)
        mark_seen(mailbox, uid)
        return


def apply_report(attachment):
    report = REPO / REPORT
    if report.is_symlink() or not report.is_file():
        raise ValueError(f"Expected a regular {REPORT} in the Pages branch")
    if report.read_bytes() != attachment:
        report.write_bytes(attachment)
        git("add", "--", REPORT)
        git("commit", "-m", "Update mobile daily report", "--", REPORT)
        git("push", "origin", f"HEAD:{PUBLISH_REF}")

        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            published_sha = git("rev-parse", "HEAD", capture_output=True).strip()
            with Path(output).open("a", encoding="utf-8") as stream:
                print(f"published_sha={published_sha}", file=stream)


def main():
    user = os.environ.get("GMAIL_USER")
    password = os.environ.get("GMAIL_APP_PASSWORD")
    if not user or not password:
        sys.exit("Set GMAIL_USER and GMAIL_APP_PASSWORD in the environment.")

    with imaplib.IMAP4_SSL(
        "imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=30
    ) as mailbox:
        imap_result(mailbox.login(user, password.replace(" ", "")))
        imap_result(mailbox.select("INBOX"))
        publish_reports(mailbox)


if __name__ == "__main__":
    main()
