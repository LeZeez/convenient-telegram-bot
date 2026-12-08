import asyncio
import io
from datetime import datetime, timedelta
from uuid import uuid4
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai_harness import FileSystem
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, ContextTypes, JobQueue
from internal.capabilities import get_caps
from internal.thread_data import Turn
from internal.agent import ChatDeps, build_agent
from internal.config import Config, WORKSPACE

# ---------------------------------------------------------------------------
# Send docs
# ---------------------------------------------------------------------------

# it works
async def send_document(ctx: RunContext[ChatDeps], file_path: str, sent_file_name: str, caption: str = ""):
    """
    Send any document to the user in Telegram chat.
    
    Args:
        file_path: the path of the file
        sent_file_name: the name of the file that will appear in Telegram
        caption (optional): the caption that appears above the file
    """

    file_system = [c for c in get_caps(Config.load()) if isinstance(c, FileSystem)][0] # I used the filesystem here so it shares the same permissions as the tool itself
    read_file = file_system.get_toolset().read_file
    is_text = None
    
    result = await read_file(path=file_path, workspace=ctx.workspace) # ModelRetry exception if permission denied, which will make the model retry (sherlock)

    if isinstance(result, (list, tuple)) and len(result) > 1:
        file_content = io.BytesIO(result[1].data) # easier than handling it manually like text
        is_text = False
    else:
        file_content = io.BytesIO((WORKSPACE / file_path).read_bytes()) # from the workspace, same folder read_file checked
        is_text = True

    sent_message = await ctx.deps.update.message.reply_document(
        filename=sent_file_name,
        document=file_content,
        caption=caption
    )
    ctx.deps.sent_message_ids.append(sent_message.id)

    sent = True if sent_message else False
    encoding_type = "text_document" if is_text else "binary_document"

    return {"sent": sent, "encoding_type": encoding_type, "id": sent_message.id}


# ---------------------------------------------------------------------------
# Reminders
# ---------------------------------------------------------------------------


def _get_or_create_reminders(bot_data: dict) -> dict:
    return bot_data.setdefault("reminders", {})

async def write_reminder(context: ContextTypes.DEFAULT_TYPE, reminder: dict, history: list, config: Config):
    """Ask the AI to write the reminder message."""
    deps = ChatDeps(
        chat_id=reminder["chat_id"],
        thread_id=reminder["thread_id"],
        job_queue=context.job_queue,
        bot_data=context.bot_data,
        timezone=config.tzinfo,
    )
    prompt = (
        config.reminders.prompt
        .replace("{{text}}", reminder["text"])
        .replace("{{attempt}}", str(reminder["attempts"]))
        .replace("{{max}}", str(config.reminders.attempts))
    )
    return await build_agent(config).run(prompt, message_history=history, deps=deps)


async def fire_reminder(context: ContextTypes.DEFAULT_TYPE) -> None:
    reminder_id = context.job.name
    config = Config.load()
    reminders = _get_or_create_reminders(context.bot_data)
    reminder = reminders[reminder_id]
    reminder["attempts"] = reminder.get("attempts", 0) + 1
    thread = context.chat_data["threads"][reminder["thread_id"]]

    try:
        result = await asyncio.wait_for(
            write_reminder(context, reminder, thread.history, config),
            timeout=config.reminders.ai_timeout_seconds,
        )
        text, buttons = result.output, None
    # fallback to generic reminder
    except Exception as error:
        print(f"AI could not write the reminder: {error!r}")
        result = None
        text = f"Reminder: {reminder['text']}. Done?"
        buttons = InlineKeyboardMarkup([[
            InlineKeyboardButton("Yes", callback_data=f"reminder:yes:{reminder_id}"),
            InlineKeyboardButton("No", callback_data=f"reminder:no:{reminder_id}"),
        ]])

    if reminder_id not in reminders:
        return  # you replied while the AI was writing

    if reminder["attempts"] < config.reminders.attempts:
        reminder["when"] = datetime.now().astimezone() + timedelta(minutes=config.reminders.repeat_minutes)
        _schedule(context.job_queue, reminder["thread_id"], reminder_id,
                  reminder["chat_id"], reminder["when"], reminder["text"])
    else:
        del reminders[reminder_id]  # give up after this message

    sent_message = await context.bot.send_message(
        reminder["chat_id"], text, message_thread_id=reminder["thread_id"], reply_markup=buttons
    )
    if result:  # so the AI remembers what it asked you
        thread.turns.append(Turn([], [sent_message.id], result.new_messages()))


def remove_reminder(context: ContextTypes.DEFAULT_TYPE, reminder_id: str) -> None:
    for job in context.job_queue.get_jobs_by_name(reminder_id):
        job.schedule_removal()
    _get_or_create_reminders(context.bot_data).pop(reminder_id, None)


def stop_repeating(context: ContextTypes.DEFAULT_TYPE, chat_id: int, thread_id: int | None) -> None:
    """You replied: stop the reminders that already fired in this thread."""
    for reminder_id, reminder in list(_get_or_create_reminders(context.bot_data).items()):
        same_thread = reminder["chat_id"] == chat_id and reminder["thread_id"] == thread_id
        if same_thread and reminder.get("attempts"):
            remove_reminder(context, reminder_id)


async def reminder_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    _, answer, reminder_id = query.data.split(":")
    if answer == "yes":
        remove_reminder(context, reminder_id)
    await query.edit_message_text(f"{query.message.text} {answer}")  # also removes the buttons


def _schedule(
    job_queue: JobQueue, thread_id: int, reminder_id: str, chat_id: int, fire_at: datetime | float, text: str) -> None:
    
    job_queue.run_once(
        fire_reminder,
        when=fire_at,  # a datetime, or seconds from now
        chat_id=chat_id,
        name=reminder_id,  # the name is how we find the job again to cancel it
        data={"text": text, "thread_id": thread_id},
    )


async def set_reminder(ctx: RunContext[ChatDeps], when: datetime, message: str) -> str:
    """Schedule a one-time reminder that will be sent to the user.

    Args:
        when: Local date and time in ISO 8601 without a timezone offset, e.g. 2026-12-02T18:30:00.
        message: The text to send the user at that time.
    """
    if when.tzinfo is None:
        when = when.replace(tzinfo=ctx.deps.timezone)  # local time: attach the configured zone
    else:
        when = when.astimezone(ctx.deps.timezone)  # model added an offset anyway: convert
    if when <= datetime.now(ctx.deps.timezone):
        raise ModelRetry(f"{when.isoformat()} is in the past. Use a future time.")

    reminder_id = uuid4().hex[:6]
    _schedule(ctx.deps.job_queue, ctx.deps.thread_id, reminder_id, ctx.deps.chat_id, when, message)
    _get_or_create_reminders(ctx.deps.bot_data)[reminder_id] = {
        "chat_id": ctx.deps.chat_id,
        "thread_id": ctx.deps.thread_id,
        "when": when,
        "text": message,
    }
    return f"Scheduled reminder {reminder_id} for {when.isoformat()}."


async def list_reminders(ctx: RunContext[ChatDeps]) -> list[dict] | str:
    """List the user's pending reminders with their ids."""
    reminders = _get_or_create_reminders(ctx.deps.bot_data)
    chat_reminders = sorted(
        (
            (reminder_id, reminder)
            for reminder_id, reminder in reminders.items()
            if reminder["chat_id"] == ctx.deps.chat_id
            and reminder["thread_id"] == ctx.deps.thread_id
        ),
        key=lambda item: item[1]["when"],  # sort by the real datetime, not its text
    )
    return [
        {
            "id": reminder_id,
            "when": reminder["when"].astimezone(ctx.deps.timezone).isoformat(),
            "text": reminder["text"],
        }
        for reminder_id, reminder in chat_reminders
    ] or "No pending reminders."


async def cancel_reminder(ctx: RunContext[ChatDeps], reminder_id: str) -> str:
    """Cancel a pending reminder by its id (get ids from list_reminders)."""
    reminders = _get_or_create_reminders(ctx.deps.bot_data)
    reminder = reminders.get(reminder_id)
    if (
        reminder is None
        or reminder["chat_id"] != ctx.deps.chat_id
        or reminder["thread_id"] != ctx.deps.thread_id
    ):  # can't cancel other chats' reminders
        return f"No reminder with id {reminder_id}."

    for job in ctx.deps.job_queue.get_jobs_by_name(reminder_id):
        job.schedule_removal()
    del reminders[reminder_id]
    return f"Cancelled reminder {reminder_id}."


def reschedule_reminders(application: Application) -> None:
    """Call from post_init: turn the saved records back into live timers after a restart."""
    now = datetime.now().astimezone()
    missed_delay = Config.load().reminders.missed_delay_seconds
    for reminder_id, reminder in _get_or_create_reminders(application.bot_data).items():
        # missed schedules fire a few seconds after startup instead of getting dropped
        fire_at = reminder["when"] if reminder["when"] > now else missed_delay
        _schedule(application.job_queue, reminder["thread_id"], reminder_id, reminder["chat_id"], fire_at, reminder["text"])
