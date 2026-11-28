"""Send book-request notifications by email, text (Twilio) and/or push (ntfy and Pushover)."""
import base64
import json
import smtplib
import ssl
import threading
import queue
import urllib.parse
import urllib.request
import urllib.error
import re
from email.message import EmailMessage

from . import config

_jobs = queue.Queue(maxsize=64)
_worker_lock = threading.Lock()
_worker = None


def _work():
    while True:
        job = _jobs.get()
        try:
            job()
        except Exception as e:
            print(f"Notification worker error: {type(e).__name__}", flush=True)
        finally:
            _jobs.task_done()


def _enqueue(job):
    global _worker
    with _worker_lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_work, daemon=True, name="notifications")
            _worker.start()
    try:
        _jobs.put_nowait(job)
    except queue.Full:
        print("Notification queue full; delivery skipped", flush=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward notification credentials or payload to another URL.
        raise urllib.error.HTTPError(req.full_url, code, "Notification redirect refused", headers, fp)


def _https_url(url, expected_host=None):
    if not isinstance(url, str) or any(ord(ch) <= 32 or ord(ch) == 127 for ch in url):
        raise ValueError("Invalid notification URL")
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.password is not None or parsed.fragment or "\\" in parsed.netloc):
        raise ValueError("Notification URL must use HTTPS without embedded credentials")
    if expected_host is not None and (parsed.hostname != expected_host or parsed.port not in (None, 443)):
        raise ValueError("Unexpected notification host")
    # Accessing port validates malformed or out-of-range port values.
    _ = parsed.port
    return url


def _post_https(url, data, headers, expected_host=None, require_json_success=False):
    url = _https_url(url, expected_host)
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=ssl.create_default_context()), _NoRedirect())
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    # HTTPS validated above; redirects are rejected. Only Pushover requires a JSON acknowledgment.
    with opener.open(request, timeout=30) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError("Notification delivery failed")
        if require_json_success:
            if response.status != 200:
                raise RuntimeError("Pushover acknowledgment failed")
            try:
                raw = response.read(65537)
                if len(raw) > 65536:
                    raise ValueError("Response too large")
                result = json.loads(raw)
            except (ValueError, UnicodeError):
                raise RuntimeError("Invalid Pushover acknowledgment") from None
            if not isinstance(result, dict) or type(result.get("status")) is not int or result["status"] != 1:
                raise RuntimeError("Pushover rejected notification")


def _email(subject, body):
    if not (config.SMTP_HOST and config.NOTIFY_EMAIL):
        return
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = config.SMTP_FROM or "earshot@localhost"
    msg["To"] = ", ".join(config.NOTIFY_EMAIL)
    msg.set_content(body)
    ctx = ssl.create_default_context()
    if config.SMTP_SSL:
        server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, context=ctx, timeout=30)
    else:
        server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30)
        if config.SMTP_STARTTLS:
            server.starttls(context=ctx)
    with server:
        if config.SMTP_USER:
            if not (config.SMTP_SSL or config.SMTP_STARTTLS):
                raise RuntimeError("SMTP authentication requires TLS")
            server.login(config.SMTP_USER, config.SMTP_PASSWORD or "")
        server.send_message(msg)


def _twilio(text):
    if not (config.TWILIO_ACCOUNT_SID and config.TWILIO_AUTH_TOKEN and config.TWILIO_FROM and config.NOTIFY_SMS):
        return
    if not re.fullmatch(r"AC[0-9a-fA-F]{32}", config.TWILIO_ACCOUNT_SID):
        raise ValueError("Invalid Twilio account SID")
    url = f"https://api.twilio.com/2010-04-01/Accounts/{config.TWILIO_ACCOUNT_SID}/Messages.json"
    auth = base64.b64encode(f"{config.TWILIO_ACCOUNT_SID}:{config.TWILIO_AUTH_TOKEN}".encode()).decode()
    for to in config.NOTIFY_SMS:
        data = urllib.parse.urlencode({"From": config.TWILIO_FROM, "To": to, "Body": text[:1500]}).encode()
        _post_https(url, data, {"Authorization": f"Basic {auth}"}, expected_host="api.twilio.com")


def _ntfy(title, text):
    if not config.NTFY_URL:
        return
    headers = {"Title": title.encode("ascii", "ignore").decode(), "Tags": "books"}
    if config.NTFY_TOKEN:
        headers["Authorization"] = f"Bearer {config.NTFY_TOKEN}"
    _post_https(config.NTFY_URL, text.encode(), headers)


def _pushover(title, text):
    if not (config.PUSHOVER_TOKEN and config.PUSHOVER_USER):
        return
    for key in (config.PUSHOVER_TOKEN, config.PUSHOVER_USER):
        if not re.fullmatch(r"[A-Za-z0-9]{30}", key):
            raise ValueError("Invalid Pushover credential format")
    params = {"token": config.PUSHOVER_TOKEN, "user": config.PUSHOVER_USER,
              "title": title[:250], "message": text[:1024]}
    if config.PUSHOVER_DEVICE:
        params["device"] = config.PUSHOVER_DEVICE
    _post_https("https://api.pushover.net/1/messages.json",
                urllib.parse.urlencode(params).encode("ascii"),
                {"Content-Type": "application/x-www-form-urlencoded"},
                expected_host="api.pushover.net", require_json_success=True)


def book_requested(username, title, author, notes):
    subject = f"Audiobook request: {title}"
    lines = [f"{username} requested a book for the library.", "", f"Title:  {title}"]
    if author:
        lines.append(f"Author: {author}")
    if notes:
        lines += ["", f"Notes: {notes}"]
    if config.PUBLIC_URL:
        lines += ["", config.PUBLIC_URL]
    body = "\n".join(lines)
    short = f"{username} requested \"{title}\"" + (f" by {author}" if author else "")

    def run():
        for name, fn in (("email", lambda: _email(subject, body)),
                         ("sms", lambda: _twilio(short)),
                         ("ntfy", lambda: _ntfy(subject, body)),
                         ("pushover", lambda: _pushover(subject, body))):
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                print(f"Notification via {name} failed: {type(e).__name__}", flush=True)

    _enqueue(run)


def channels():
    return {
        "email": bool(config.SMTP_HOST and config.NOTIFY_EMAIL),
        "sms": bool(config.TWILIO_ACCOUNT_SID and config.TWILIO_AUTH_TOKEN and config.TWILIO_FROM and config.NOTIFY_SMS),
        "ntfy": bool(config.NTFY_URL),
        "pushover": bool(config.PUSHOVER_TOKEN and config.PUSHOVER_USER),
    }
