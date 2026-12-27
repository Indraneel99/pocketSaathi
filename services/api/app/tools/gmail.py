import asyncio
import base64
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from typing import Any

from app.agent.untrusted import wrap_untrusted
from app.tools.base import Risk, Tool, ToolContext, ToolError, obj, register
from app.tools.email_text import headers, readable_body
from app.tools.google_api import execute, gmail

MAX_SEARCH_RESULTS = 20
MAX_THREAD_MESSAGES = 6
META_HEADERS = ["From", "To", "Cc", "Subject", "Date", "Message-ID", "References", "Reply-To"]


def _summary_item(msg: dict[str, Any]) -> dict[str, Any]:
    h = headers(msg.get("payload", {}))
    return {
        "id": msg["id"],
        "thread_id": msg["threadId"],
        "date": h.get("date"),
        "unread": "UNREAD" in msg.get("labelIds", []),
        "email": wrap_untrusted(
            "email",
            f"From: {h.get('from', '')}\nSubject: {h.get('subject', '')}\nSnippet: {msg.get('snippet', '')}",
        ),
    }


async def gmail_search(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    n = max(1, min(int(args.get("max_results") or 10), MAX_SEARCH_RESULTS))
    svc = await gmail(ctx)
    listing = await execute(svc.users().messages().list(userId="me", q=args["query"], maxResults=n))
    ids = [m["id"] for m in listing.get("messages", [])]
    if not ids:
        return {"count": 0, "messages": [], "note": "No emails matched. Try a broader query."}

    found: dict[str, dict[str, Any]] = {}

    def collect(request_id: str, response: Any, exception: Exception | None) -> None:
        if exception is None:
            found[request_id] = response

    batch = svc.new_batch_http_request(callback=collect)
    for mid in ids:
        batch.add(
            svc.users().messages().get(userId="me", id=mid, format="metadata", metadataHeaders=META_HEADERS),
            request_id=mid,
        )
    await asyncio.to_thread(batch.execute)
    items = [_summary_item(found[mid]) for mid in ids if mid in found]
    return {"count": len(items), "messages": items}


async def gmail_read_thread(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    svc = await gmail(ctx)
    thread = await execute(svc.users().threads().get(userId="me", id=args["thread_id"], format="full"))
    messages = thread.get("messages", [])
    shown = messages[-MAX_THREAD_MESSAGES:]
    out = []
    for m in shown:
        h = headers(m.get("payload", {}))
        text = (
            f"From: {h.get('from', '')}\nTo: {h.get('to', '')}\n"
            + (f"Cc: {h['cc']}\n" if h.get("cc") else "")
            + f"Subject: {h.get('subject', '')}\n\n{readable_body(m.get('payload', {}))}"
        )
        out.append(
            {
                "id": m["id"],
                "date": h.get("date"),
                "unread": "UNREAD" in m.get("labelIds", []),
                "email": wrap_untrusted("email", text),
            }
        )
    return {
        "thread_id": thread["id"],
        "message_count": len(messages),
        "omitted_older_messages": len(messages) - len(shown),
        "messages": out,
    }


def _raw(msg: EmailMessage) -> str:
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


async def gmail_create_draft(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    svc = await gmail(ctx)
    to, subject, cc = args.get("to"), args.get("subject"), args.get("cc")
    thread_id = args.get("thread_id")
    msg = EmailMessage()

    if thread_id:
        thread = await execute(
            svc.users()
            .threads()
            .get(userId="me", id=thread_id, format="metadata", metadataHeaders=META_HEADERS)
        )
        last = headers(thread["messages"][-1].get("payload", {}))
        if not to:
            sender = parseaddr(last.get("from", ""))[1]
            if sender.lower() == ctx.user.email.lower():
                to = last.get("to")
            else:
                to = last.get("reply-to") or last.get("from")
        if not subject:
            original = last.get("subject", "")
            subject = original if original.lower().startswith("re:") else f"Re: {original}"
        if last.get("message-id"):
            msg["In-Reply-To"] = last["message-id"]
            msg["References"] = f"{last.get('references', '')} {last['message-id']}".strip()
    if not to or not subject:
        raise ToolError("'to' and 'subject' are required unless replying with thread_id.")

    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    msg.set_content(args["body"])

    body: dict[str, Any] = {"message": {"raw": _raw(msg)}}
    if thread_id:
        body["message"]["threadId"] = thread_id
    draft = await execute(svc.users().drafts().create(userId="me", body=body))
    return {
        "draft_id": draft["id"],
        "to": to,
        "cc": cc,
        "subject": subject,
        "thread_id": thread_id,
        "status": "Draft saved in Gmail, NOT sent. To send it, call gmail_send with this draft_id; "
        "the user will see the draft and approve it.",
    }


async def _draft_preview(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    svc = await gmail(ctx)
    draft = await execute(svc.users().drafts().get(userId="me", id=args["draft_id"], format="full"))
    payload = draft["message"].get("payload", {})
    h = headers(payload)
    return {
        "kind": "email",
        "to": [a for _, a in getaddresses([h.get("to", "")]) if a],
        "cc": [a for _, a in getaddresses([h.get("cc", "")]) if a],
        "subject": h.get("subject", ""),
        "body": readable_body(payload, limit=6000),
        "thread_id": draft["message"].get("threadId"),
    }


async def gmail_send(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    svc = await gmail(ctx)
    sent = await execute(svc.users().drafts().send(userId="me", body={"id": args["draft_id"]}))
    return {"sent": True, "message_id": sent.get("id"), "thread_id": sent.get("threadId")}


register(
    Tool(
        name="gmail_search",
        description=(
            "Search the user's Gmail with Gmail search syntax (from:, to:, subject:, newer_than:7d, "
            "is:unread, has:attachment, after:2026/12/01). Returns ids, dates and snippets. "
            "Write queries in English and add original-language terms if the user used them."
        ),
        parameters=obj(
            {
                "query": {"type": "string", "description": "Gmail search query"},
                "max_results": {"type": "integer", "description": "1-20, default 10"},
            },
            ["query"],
        ),
        risk=Risk.READ,
        handler=gmail_search,
    )
)
register(
    Tool(
        name="gmail_read_thread",
        description="Read the full text of an email thread (latest messages, quoted history removed).",
        parameters=obj({"thread_id": {"type": "string"}}, ["thread_id"]),
        risk=Risk.READ,
        handler=gmail_read_thread,
    )
)
register(
    Tool(
        name="gmail_create_draft",
        description=(
            "Save an email draft in the user's Gmail (does not send). To reply in an existing thread "
            "pass thread_id; 'to' and 'subject' then default to the reply recipients and 'Re: <subject>'. "
            "Write the body in the language the recipient uses, signed with the user's name."
        ),
        parameters=obj(
            {
                "body": {"type": "string", "description": "Plain-text email body"},
                "to": {"type": "string", "description": "Recipient address(es), comma separated"},
                "subject": {"type": "string"},
                "cc": {"type": "string"},
                "thread_id": {"type": "string", "description": "Thread to reply in"},
            },
            ["body"],
        ),
        risk=Risk.INTERNAL,
        handler=gmail_create_draft,
    )
)
register(
    Tool(
        name="gmail_send",
        description=(
            "Send a draft created with gmail_create_draft. The user is shown the exact draft and must "
            "approve; you do not need to ask for confirmation in chat first."
        ),
        parameters=obj({"draft_id": {"type": "string"}}, ["draft_id"]),
        risk=Risk.EXTERNAL,
        handler=gmail_send,
        preview=_draft_preview,
    )
)
