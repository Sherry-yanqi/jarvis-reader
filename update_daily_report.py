"""Publish daily-report attachments from Gmail to origin/main in one pass."""

import imaplib
import os
from email import policy
from email.parser import BytesParser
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


def publish_reports(mailbox):
    for uid, attachment in unread_reports(mailbox):
        apply_report(mailbox, uid, attachment)


def apply_report(mailbox, uid, attachment):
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

    imap_result(mailbox.uid("STORE", uid, "+FLAGS.SILENT", r"(\Seen)"))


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
