"""Dispatcher tools for background browser tasks in the user's computer."""

import uuid
from typing import Any

from sqlalchemy import select

from app.agent import browser_agent
from app.models import Task, TaskStep
from app.tools.base import Risk, Tool, ToolContext, ToolError, obj, register
from app.worker import runner
from app.worker.base import ACTIVE, create_task

RECENT_STEPS = 5


async def _owned_task(ctx: ToolContext, task_id: Any) -> Task:
    try:
        tid = uuid.UUID(str(task_id))
    except ValueError:
        raise ToolError(f"{task_id!r} is not a task id") from None
    task = await ctx.session.get(Task, tid, populate_existing=True)
    if task is None or task.user_id != ctx.user.id:
        raise ToolError("No such task")
    return task


async def start_task(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    queued_behind = await ctx.session.scalar(
        select(Task.id).where(
            Task.user_id == ctx.user.id, Task.kind == browser_agent.KIND, Task.status.in_(ACTIVE)
        )
    )
    task = await create_task(
        ctx.session,
        ctx.user.id,
        browser_agent.KIND,
        args["goal"],
        chat_id=ctx.chat_id,
        context={"details": args.get("details") or ""},
    )
    out = {
        "task_id": str(task.id),
        "status": "started",
        "note": "It runs in the background; the user can watch it in the Computer panel. You will get "
        "an automatic notice with the result when it finishes. Tell the user you have started.",
    }
    if queued_behind is not None:
        out["status"] = "queued"
        out["note"] = "Another browser task is still running; this one starts after it. " + out["note"]
    return out


async def task_status(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    task = await _owned_task(ctx, args["task_id"])
    steps = (
        await ctx.session.scalars(
            select(TaskStep)
            .where(TaskStep.task_id == task.id)
            .order_by(TaskStep.index.desc())
            .limit(RECENT_STEPS)
        )
    ).all()
    out: dict[str, Any] = {
        "task_id": str(task.id),
        "goal": task.goal,
        "status": task.status,
        "steps_taken": task.step_count,
        "recent_steps": [browser_agent.describe_step(s) for s in reversed(steps)],
    }
    question = (task.context or {}).get("question")
    if task.status == "waiting_user" and question:
        out["waiting_for"] = question
    if task.error:
        out["error"] = task.error
    if task.result:
        out["result"] = task.result
    return out


async def task_reply(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    task = await _owned_task(ctx, args["task_id"])
    if not await runner.requeue(
        task.id, from_statuses=("waiting_user",), context={"user_reply": args["reply"]}
    ):
        raise ToolError(f"The task is {task.status}, not waiting for an answer.")
    return {"status": "The task continues with the user's answer."}


async def cancel_task(ctx: ToolContext, args: dict[str, Any]) -> dict[str, Any]:
    task = await _owned_task(ctx, args["task_id"])
    if await runner.cancel(task.id, ctx.user.id) is None:
        raise ToolError(f"The task is already {task.status}.")
    return {"status": "cancelled"}


register(
    Tool(
        name="computer_start_task",
        description=(
            "Start a background task in the user's own web browser for anything that needs a website: "
            "searching the web, checking trains, flights, products or prices, reading a page, filling a "
            "form. Write the goal in English with every detail the task needs (places, dates, names, "
            "what to report back). Submitting, booking or paying always asks the user first."
        ),
        parameters=obj(
            {
                "goal": {"type": "string", "description": "What to achieve, in English"},
                "details": {
                    "type": "string",
                    "description": "Facts from the conversation the task may need (e.g. name, city, preferences)",
                },
            },
            ["goal"],
        ),
        risk=Risk.INTERNAL,
        handler=start_task,
    )
)
register(
    Tool(
        name="computer_task_status",
        description="Check the progress of a browser task.",
        parameters=obj({"task_id": {"type": "string"}}, ["task_id"]),
        risk=Risk.READ,
        handler=task_status,
    )
)
register(
    Tool(
        name="computer_task_reply",
        description=(
            "Pass the user's answer to a browser task that is waiting for them (a question it asked, or "
            "'done, continue' after they took over the browser)."
        ),
        parameters=obj({"task_id": {"type": "string"}, "reply": {"type": "string"}}, ["task_id", "reply"]),
        risk=Risk.INTERNAL,
        handler=task_reply,
    )
)
register(
    Tool(
        name="computer_cancel_task",
        description="Stop a browser task when the user asks to stop or no longer needs it.",
        parameters=obj({"task_id": {"type": "string"}}, ["task_id"]),
        risk=Risk.INTERNAL,
        handler=cancel_task,
    )
)
