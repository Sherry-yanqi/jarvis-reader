"""Sync the newest unread self-sent reader attachment to main."""

import imaplib
import os
import re
import ssl
import subprocess
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUBJECT = "[Jarvis-Task-Grok] 更新手机日报"


class ScriptChecker(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inline = None

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            attributes = dict(attrs)
            self.inline = None if "src" in attributes else []
            self.module = attributes.get("type") == "module"

    def handle_data(self, data):
        if self.inline is not None:
            self.inline.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.inline is not None:
            command = ["node", "--check"]
            if self.module:
                command.append("--input-type=module")
            subprocess.run(command, input="".join(self.inline).encode(), check=True)
            self.inline = None


def validate(content):
    html = content.decode("utf-8")
    if len(content) < 10 * 1024:
        raise ValueError("Report is smaller than 10 KiB")
    if not re.search(r"<!doctype\s+html\s*>", html, re.I) or not re.search(
        r"</html\s*>", html, re.I
    ):
        raise ValueError("Missing HTML doctype or closing tag")
    checker = ScriptChecker()
    checker.feed(html)
    checker.close()
    if checker.inline is not None:
        raise ValueError("Unclosed inline script")


def checked(reply):
    status, data = reply
    if status != "OK":
        raise imaplib.IMAP4.error(f"IMAP command returned {status}")
    return data


def reports(mailbox, user):
    # Send the non-ASCII search value as an IMAP literal.
    mailbox.literal = SUBJECT.encode("utf-8")
    matches, = checked(mailbox.uid(
        "SEARCH", "CHARSET", "UTF-8", "UNSEEN", "FROM", f'"{user}"', "SUBJECT"
    ))
    for uid in sorted((matches or b"").split(), key=int, reverse=True):
        data = checked(mailbox.uid("FETCH", uid, "(BODY.PEEK[])"))
        raw = next((item[1] for item in data if isinstance(item, tuple)), None)
        if raw is None:
            raise imaplib.IMAP4.error("Missing message body")
        message = BytesParser(policy=policy.default).parsebytes(raw)
        # IMAP FROM is a substring match, so verify the entire address.
        headers = message.get_all("From", [])
        if len(headers) != 1 or headers[0].defects:
            continue
        addresses = headers[0].addresses
        if len(addresses) != 1 or addresses[0].addr_spec.casefold() != user.casefold():
            continue
        if SUBJECT in str(message.get("Subject", "")):
            yield uid, message


def mark_seen(mailbox, uid):
    checked(mailbox.uid("STORE", uid, "+FLAGS.SILENT", r"(\Seen)"))


def sync(mailbox, user):
    latest = None
    for uid, message in reports(mailbox, user):
        if latest is not None:
            mark_seen(mailbox, uid)
            continue
        for part in message.iter_attachments():
            if part.get_filename() == "index.html" and not part.is_multipart():
                latest = uid
                content = part.get_payload(decode=True)
                break

    if latest is None:
        return
    validate(content)
    target = ROOT / "index.html"
    if target.read_bytes() != content:
        target.write_bytes(content)
        subprocess.run(
            ["git", "commit", "-m", "Update mobile daily report", "--", "index.html"],
            cwd=ROOT, check=True,
        )
        subprocess.run(["git", "push", "origin", "HEAD:refs/heads/main"],
                       cwd=ROOT, check=True)
    mark_seen(mailbox, latest)


def main():
    user = os.environ.pop("GMAIL_USER", "")
    password = os.environ.pop("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not user or not password:
        raise SystemExit("Missing Gmail credentials")
    with imaplib.IMAP4_SSL(
        "imap.gmail.com", 993, ssl_context=ssl.create_default_context(), timeout=30
    ) as mailbox:
        checked(mailbox.login(user, password))
        checked(mailbox.select("INBOX"))
        sync(mailbox, user)


if __name__ == "__main__":
    main()
