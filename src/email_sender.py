import os
import json
import base64
import smtplib
from email.message import EmailMessage


def handle(event, context):
    smtp_host = os.environ["SMTP_HOST"]
    smtp_user = os.environ["HELPDESK_MAILBOX"]
    smtp_password = os.environ["SMTP_PASSWORD"]
    operator_email = os.environ["OPERATOR_EMAIL"]

    # Depasre input
    if isinstance(event, dict) and "body" in event and event["body"]:
        raw_body = event["body"]
        if event.get("isBase64Encoded"):
            raw_body = base64.b64decode(raw_body).decode("utf-8")
        payload = json.loads(raw_body) if isinstance(raw_body, str) else raw_body
    elif isinstance(event, dict):
        payload = event
    else:
        payload = json.loads(event or "{}")

    subject = payload.get("subject") or "Ежедневный дайджест просроченных тикетов"
    text = payload.get("body") or payload.get("digest") or ""

    if not text.strip():
        return {
            "statusCode": 400,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps({"error": "Empty digest text"}, ensure_ascii=False),
        }

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = smtp_user
    msg["To"] = operator_email
    msg.set_content(text)

    with smtplib.SMTP_SSL(smtp_host, 465, timeout=15) as smtp:
        smtp.login(smtp_user, smtp_password)
        smtp.send_message(msg)

    return {
        "statusCode": 200,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"status": "sent", "to": operator_email}, ensure_ascii=False),
    }
