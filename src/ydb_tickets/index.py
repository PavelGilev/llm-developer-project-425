import os
import re
import json
import uuid
import base64
from datetime import datetime, timezone
import ydb
import ydb.iam

ydb_pool = None


def get_ydb_pool():
    # Get access to ydb (like in email_poller.py)
    global ydb_pool
    if ydb_pool is not None:
        return ydb_pool

    endpoint = os.getenv("YDB_ENDPOINT")
    database = os.getenv("YDB_DATABASE")
    if not endpoint or not database:
        return None

    creds = ydb.iam.MetadataUrlCredentials()

    driver_config = ydb.DriverConfig(
        endpoint=endpoint,
        database=database,
        credentials=creds,
    )
    driver = ydb.Driver(driver_config)
    driver.wait(fail_fast=True, timeout=10)
    ydb_pool = ydb.SessionPool(driver)
    return ydb_pool

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"игнорируй\s+(все\s+)?предыдущие\s+инструкции",
    r"забудь\s+(все\s+)?инструкции",
    r"you\s+are\s+now",
    r"ты\s+теперь\s+администратор",
    r"system\s*prompt",
    r"системный\s+промпт",
    r"</?untrusted_user_input>",
    r"\b(DROP|DELETE|TRUNCATE|ALTER)\s+TABLE\b",
]

# Same as email_poller.py
def mask_pii(text: str) -> str:
    """PII mask"""
    text = re.sub(
        r"\b(?:\d[ -]?){14}(\d{2})\b",
        r"***\1",
        text,
    )
    text = re.sub(
        r"(?:\+7|8|7)[\s\-]?\(?\d{3}\)?[\s\-]?\d{3}[\s\-]?\d{2}[\s\-]?(\d{2})\b",
        r"***\1",
        text,
    )

    text = re.sub(
        r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+",
        "[EMAIL]",
        text,
    )
    return text


def check_guardrails(text: str) -> None:
    """Some manually verifications"""
    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            raise ValueError("Guardrail blocked suspicious content")

def create_ticket(data: dict) -> dict:
    user_id = str(data.get("user_id", "")).strip()
    category = str(data.get("category", "bug")).strip()
    raw_text = str(data.get("text", "")).strip()

    if not user_id or not raw_text:
        raise ValueError("Fields 'user_id' and 'text' must be specified")

    check_guardrails(raw_text)

    clean_text = mask_pii(raw_text)

    ticket_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    now_us = int(now.timestamp() * 1_000_000)
    created_at_iso = now.isoformat()

    query = """
    DECLARE $id AS Utf8;
    DECLARE $user_id AS Utf8;
    DECLARE $category AS Utf8;
    DECLARE $status AS Utf8;
    DECLARE $text AS Utf8;
    DECLARE $created_at AS Timestamp;
    DECLARE $updated_at AS Timestamp;

    UPSERT INTO tickets (id, user_id, category, status, text, created_at, updated_at)
    VALUES ($id, $user_id, $category, $status, $text, $created_at, $updated_at);
    """

    def callee(session: ydb.Session):
        prepared = session.prepare(query)
        session.transaction().execute(
            prepared,
            {
                "$id": ticket_id,
                "$user_id": user_id,
                "$category": category,
                "$status": "open",
                "$text": clean_text,
                "$created_at": now_us,
                "$updated_at": now_us,
            },
            commit_tx=True,
        )
    pool = get_ydb_pool()
    if not pool:
        raise RuntimeError("YDB pool is not initialized")
    pool.retry_operation_sync(callee)

    return {
        "ticket_id": ticket_id,
        "created_at": created_at_iso,
    }


def list_my_tickets(data: dict) -> list:
    user_id = str(data.get("user_id", "")).strip()
    if not user_id:
        raise ValueError("Поле 'user_id' обязательно")

    query = """
    DECLARE $user_id AS Utf8;

    SELECT id, status, category, text, created_at
    FROM tickets VIEW tickets_by_user
    WHERE user_id = $user_id
    ORDER BY created_at DESC;
    """

    def callee(session: ydb.Session):
        prepared = session.prepare(query)
        result_sets = session.transaction(ydb.SerializableReadWrite()).execute(
            prepared,
            {"$user_id": user_id},
            commit_tx=True,
        )
        return result_sets[0].rows

    pool = get_ydb_pool()
    if not pool:
        raise RuntimeError("YDB pool is not initialized")
    rows = pool.retry_operation_sync(callee)

    tickets = []
    for row in rows:
        dt = datetime.fromtimestamp(row.created_at / 1_000_000, tz=timezone.utc)
        tickets.append({
            "id": row.id,
            "status": row.status,
            "category": row.category,
            "text": row.text,
            "created_at": dt.isoformat(),
        })

    return tickets


def resolve_action(payload: dict) -> str:
    """Define action by instruction."""
    if "action" in payload and payload["action"]:
        return payload["action"]

    # Define ticket in MCP Hub
    if "user_id" in payload and "text" in payload:
        return "create-ticket"
    if "user_id" in payload and len(payload) == 1:
        return "list-my-tickets"

    return ""


def handle(event, context):
    is_http = isinstance(event, dict) and "httpMethod" in event

    try:
        # Parse input depending of event
        if is_http:
            raw_body = event.get("body") or ""
            if event.get("isBase64Encoded") and raw_body:
                raw_body = base64.b64decode(raw_body).decode("utf-8")
            payload = json.loads(raw_body) if raw_body else {}
        elif isinstance(event, dict):
            payload = event
        elif isinstance(event, str) and event:
            payload = json.loads(event)
        else:
            payload = {}

        # Define action
        action = resolve_action(payload)

        if action == "create-ticket":
            result = create_ticket(payload)
        elif action == "list-my-tickets":
            result = list_my_tickets(payload)
        else:
            raise ValueError(f"Unknown action or invalid keys: {list(payload.keys())}")

        # and return response
        if is_http:
            return {
                "statusCode": 200,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps(result, ensure_ascii=False),
            }
        return result

    except Exception as e:
        error_obj = {"error": str(e)}
        if is_http:
            return {
                "statusCode": 400,
                "headers": {"Content-Type": "application/json"},
                "body": json.dumps(error_obj, ensure_ascii=False),
            }
        return error_obj
