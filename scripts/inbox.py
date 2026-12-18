"""Verify attachment HMAC when both key and signature are present, or require it explicitly."""
import hmac
import imaplib
import os
import re
import ssl
from email import policy
from email.parser import BytesParser

from update_daily_report import imap_result, mark_seen
from .validate import decode, require

SUBJECT = "[Jarvis-Reader-v2.1]"
LIMIT = 128_000
MAX_MESSAGE = 240_000


def parse(raw, sender, key="", strict=False):
    if strict:
        require(len(key) >= 32, "::error::PUBLIC_REVIEW_KEY missing or too short; refusing updates")
    require(len(raw) <= MAX_MESSAGE and sender)
    msg = BytesParser(policy=policy.default.clone(raise_on_defect=True)).parsebytes(raw)
    fields = ["From", "Subject"]
    verify = strict or (key and "X-Jarvis-Signature" in msg)
    if verify:
        fields.append("X-Jarvis-Signature")
    for field in fields:
        require(len(msg.get_all(field, [])) == 1 and not msg[field].defects)
    require(str(msg["Subject"]) == SUBJECT)
    addresses = msg["From"].addresses
    require(len(addresses) == 1 and addresses[0].addr_spec == sender)
    attachments = list(msg.iter_attachments())
    require(len(attachments) == 1)
    part = attachments[0]
    require(part.get_filename() == "jarvis_update.json" and not part.is_multipart()
            and part.get_content_disposition() == "attachment"
            and part.get_content_type() == "application/json")
    body = part.get_payload(decode=True)
    require(body and len(body) <= LIMIT)
    if verify:
        require(len(key) >= 32)
        mac = hmac.digest(key.encode(), sender.encode() + b"\n" + body, "sha256").hex()
        require(hmac.compare_digest(str(msg["X-Jarvis-Signature"]).strip(), mac))
    return decode(body.decode("utf-8"))


def collect(box, sender, key, accept, strict=False):
    from email.errors import MessageError
    (found,) = imap_result(box.uid("SEARCH", None, "UNSEEN", "SUBJECT", f'"{SUBJECT}"'))
    for uid in (found or b"").split():
        sizes = imap_result(box.uid("FETCH", uid, "(RFC822.SIZE)"))
        size = re.search(rb"RFC822.SIZE (\d+)", sizes[0] or b"")
        if not size or int(size[1]) > MAX_MESSAGE:
            print("::error::oversize or unknown mail size")
            if strict:
                raise ValueError("rejected message; retaining previous published page")
            continue
        parts = imap_result(box.uid("FETCH", uid, "(BODY.PEEK[])"))
        raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
        try:
            batch = parse(raw, sender, key, strict=strict)
            accept(batch)
        except (ValueError, TypeError, MessageError, RecursionError, OverflowError):
            print("::error::signature or payload rejected UID " + uid.decode())
            if strict:
                raise ValueError("rejected update; retaining previous published page")
            continue
        mark_seen(box, uid)


def receive(accept):
    sender = os.environ["REPORT_SENDER"]
    key = os.environ.get("PUBLIC_REVIEW_KEY", "")
    require(sender)
    strict = os.environ.get("REQUIRE_REVIEW_SIGNATURE", "false").strip().lower() == "true"
    if strict:
        require(len(key) >= 32, "::error::PUBLIC_REVIEW_KEY missing or too short; retaining previous published page")
    with imaplib.IMAP4_SSL("imap.gmail.com", ssl_context=ssl.create_default_context(), timeout=30) as box:
        imap_result(box.login(os.environ["GMAIL_USER"], os.environ["GMAIL_APP_PASSWORD"]))
        imap_result(box.select("INBOX"))
        collect(box, sender, key, accept, strict=strict)
