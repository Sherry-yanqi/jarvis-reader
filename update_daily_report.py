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
    has_doctype = False
    has_end = False
    in_script = False
    script_type = None

    def handle_decl(self, decl):
        if decl.lower() == "doctype html":
            self.has_doctype = True

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_script = True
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
            subprocess.run(
                ["node", "--check", f"--input-type={self.script_type}"],
                input=data.encode("utf-8"), check=True, env={"PATH": os.environ["PATH"]},
            )

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_script = False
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


def publish_reports(mailbox):
    # unread_reports yields matching attachments in ascending numeric UID order.
    uids = []
    for uid, attachment in unread_reports(mailbox):
        uids.append(uid)
    if not uids:
        return

    validate_report(attachment)
    apply_report(attachment)
    # Acknowledge newest last so a failed STORE cannot cause a rollback on retry.
    for uid in uids:
        imap_result(mailbox.uid("STORE", uid, "+FLAGS.SILENT", r"(\Seen)"))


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
