
import os
import sqlite3
import secrets
import logging
from datetime import timedelta

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ================= CONFIG =================

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ADMIN_ID = int(os.getenv("ADMIN_ID", "7713141047"))
STORAGE_CHANNEL = int(os.getenv("STORAGE_CHANNEL", "-1005953082897"))
DB_PATH = os.getenv("DB_PATH", "uzix.db")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("UZIX")


# ================= DATABASE =================

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS files (
                code TEXT PRIMARY KEY,
                message_id INTEGER NOT NULL,
                file_name TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS channels (
                channel TEXT PRIMARY KEY
            )
        """)

        defaults = {
            "protect": "1",
            "auto_delete": "0",
            "force_join": "0",
            "start_message": "👋 Welcome to UZIX File Store!"
        }

        for key, value in defaults.items():
            con.execute(
                "INSERT OR IGNORE INTO settings VALUES (?, ?)",
                (key, value)
            )


def get_setting(key):
    with db() as con:
        row = con.execute(
            "SELECT value FROM settings WHERE key=?",
            (key,)
        ).fetchone()

        return row["value"] if row else None


def set_setting(key, value):
    with db() as con:
        con.execute("""
            INSERT INTO settings(key, value)
            VALUES (?, ?)
            ON CONFLICT(key)
            DO UPDATE SET value=excluded.value
        """, (key, str(value)))


# ================= HELPERS =================

def is_admin(user_id):
    return user_id == ADMIN_ID


def protection():
    return get_setting("protect") == "1"


def main_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📁 My Files", callback_data="files")],
        [InlineKeyboardButton("⚙️ Admin Settings", callback_data="settings")],
        [InlineKeyboardButton("ℹ️ Help", callback_data="help")],
    ])


def admin_menu():
    protect = "ON 🟢" if protection() else "OFF 🔴"
    force = get_setting("force_join") == "1"
    delete_time = int(get_setting("auto_delete") or 0)

    if delete_time >= 3600 and delete_time % 3600 == 0:
        delete_label = f"{delete_time // 3600} hours"
    elif delete_time >= 60 and delete_time % 60 == 0:
        delete_label = f"{delete_time // 60} minutes"
    elif delete_time:
        delete_label = f"{delete_time} seconds"
    else:
        delete_label = "Never"

    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            f"🛡 No Saving / Sharing: {protect}",
            callback_data="protect"
        )],
        [InlineKeyboardButton(
            f"⏱ Auto Delete: {delete_label}",
            callback_data="delete_menu"
        )],
        [InlineKeyboardButton(
            f"📢 Force Join: {'ON' if force else 'OFF'}",
            callback_data="force"
        )],
        [InlineKeyboardButton(
            "➕ Add Force Join Channel",
            callback_data="add_channel"
        )],
        [InlineKeyboardButton(
            "📋 View / Remove Channels",
            callback_data="channels"
        )],
        [InlineKeyboardButton(
            "💬 Set Start Message",
            callback_data="set_start_message"
        )],
        [InlineKeyboardButton("🔙 Back", callback_data="home")],
    ])


# ================= FORCE JOIN =================

def get_channels():
    with db() as con:
        rows = con.execute(
            "SELECT channel FROM channels ORDER BY channel"
        ).fetchall()

        return [row["channel"] for row in rows]


async def check_membership(bot, user_id):
    if get_setting("force_join") != "1":
        return True

    channels = get_channels()

    for channel in channels:
        try:
            member = await bot.get_chat_member(
                chat_id=channel,
                user_id=user_id
            )

            if member.status in ("left", "kicked"):
                return False

        except TelegramError:
            logger.exception("Force join verification failed")
            return False

    return True


async def send_force_join(chat, bot):
    buttons = []

    for channel in get_channels():
        try:
            channel_chat = await bot.get_chat(channel)

            if channel_chat.username:
                buttons.append([
                    InlineKeyboardButton(
                        f"Join {channel_chat.title}",
                        url=f"https://t.me/{channel_chat.username}"
                    )
                ])

        except TelegramError:
            logger.exception("Could not load force join channel")

    buttons.append([
        InlineKeyboardButton(
            "✅ I've Joined - Verify",
            callback_data="verify"
        )
    ])

    await chat.reply_text(
        "🔒 Access Required!\n\n"
        "Please join all required channels and verify your membership.",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def force_join_message(update, context):
    await send_force_join(update.effective_message, context.bot)


# ================= AUTO DELETE =================

async def delete_delivered_message(context):
    data = context.job.data

    try:
        await context.bot.delete_message(
            chat_id=data["chat_id"],
            message_id=data["message_id"]
        )

    except TelegramError:
        logger.warning("Auto delete could not remove message")


async def schedule_delete(context, chat_id, message_id):
    seconds = int(get_setting("auto_delete") or 0)

    if seconds <= 0:
        return

    if context.job_queue is None:
        logger.error("JobQueue is unavailable")
        return

    context.job_queue.run_once(
        delete_delivered_message,
        when=timedelta(seconds=seconds),
        data={
            "chat_id": chat_id,
            "message_id": message_id
        },
        name=f"delete_{chat_id}_{message_id}"
    )


# ================= CUSTOM START MESSAGE =================

async def save_start_message(update, context):
    if not context.user_data.get("awaiting_start_message"):
        return

    if not is_admin(update.effective_user.id):
        return

    new_message = (update.message.text or "").strip()

    if not new_message:
        await update.message.reply_text(
            "❌ Message cannot be empty. Send it again."
        )
        return

    set_setting("start_message", new_message)

    context.user_data["awaiting_start_message"] = False

    await update.message.reply_text(
        "✅ Custom Start Message saved successfully!",
        reply_markup=admin_menu()
    )


async def cancel(update, context):
    if not is_admin(update.effective_user.id):
        return

    if context.user_data.get("awaiting_start_message"):
        context.user_data["awaiting_start_message"] = False
        await update.message.reply_text(
            "❎ Start Message setup cancelled.",
            reply_markup=admin_menu()
        )


# ================= START =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat

    if is_admin(user.id) and not context.args:
        await update.message.reply_text(
            "👑 Welcome Admin!\n\n"
            "Send me any supported file to create a link.",
            reply_markup=main_menu()
        )
        return

    if not await check_membership(context.bot, user.id):
        await force_join_message(update, context)
        return

    if context.args:
        code = context.args[0]

        with db() as con:
            item = con.execute(
                "SELECT * FROM files WHERE code=?",
                (code,)
            ).fetchone()

        if not item:
            await update.message.reply_text(
                "❌ Invalid or expired file link."
            )
            return

        try:
            sent = await context.bot.copy_message(
                chat_id=chat.id,
                from_chat_id=STORAGE_CHANNEL,
                message_id=item["message_id"],
                protect_content=protection()
            )

            await schedule_delete(
                context,
                chat.id,
                sent.message_id
            )

        except TelegramError:
            logger.exception("File delivery failed")

            await update.message.reply_text(
                "❌ File delivery failed. Please contact admin."
            )

        return

    welcome_text = (
        get_setting("start_message")
        or "👋 Welcome to UZIX File Store!"
    )

    await update.message.reply_text(welcome_text)


# ================= FILE UPLOAD =================

async def receive_file(update, context):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text(
            "⛔ Only admin can upload files."
        )
        return

    msg = update.message

    try:
        copied = await context.bot.copy_message(
            chat_id=STORAGE_CHANNEL,
            from_chat_id=msg.chat_id,
            message_id=msg.message_id
        )

        code = secrets.token_urlsafe(12)

        file_name = (
            msg.document.file_name if msg.document else
            msg.video.file_name if msg.video else
            "Telegram Media"
        )

        with db() as con:
            con.execute(
                "INSERT INTO files(code, message_id, file_name) "
                "VALUES (?, ?, ?)",
                (code, copied.message_id, file_name)
            )

        bot = await context.bot.get_me()
        link = f"https://t.me/{bot.username}?start={code}"

        await msg.reply_text(
            f"✅ FILE SAVED!\n\n"
            f"📄 Name: {file_name}\n"
            f"🔗 Link:\n{link}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔗 Open Link", url=link)]
            ])
        )

    except TelegramError:
        logger.exception("Upload failed")

        await msg.reply_text(
            "❌ Upload failed. Check storage channel permissions."
        )


# ================= ADMIN COMMANDS =================

async def addchannel(update, context):
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /addchannel @channelusername"
        )
        return

    channel = context.args[0]

    try:
        chat = await context.bot.get_chat(channel)

        member = await context.bot.get_chat_member(
            chat.id,
            context.bot.id
        )

        if member.status not in ("administrator", "creator"):
            await update.message.reply_text(
                "❌ Make the bot an admin in that channel first."
            )
            return

        with db() as con:
            con.execute(
                "INSERT OR IGNORE INTO channels VALUES (?)",
                (str(chat.id),)
            )

        await update.message.reply_text(
            f"✅ Added: {chat.title}"
        )

    except TelegramError:
        await update.message.reply_text(
            "❌ Channel not found or bot lacks access."
        )


async def removechannel(update, context):
    if not is_admin(update.effective_user.id):
        return

    if not context.args:
        await update.message.reply_text(
            "Usage: /removechannel @channelusername"
        )
        return

    try:
        chat = await context.bot.get_chat(context.args[0])

        with db() as con:
            con.execute(
                "DELETE FROM channels WHERE channel=?",
                (str(chat.id),)
            )

        await update.message.reply_text("✅ Channel removed.")

    except TelegramError:
        await update.message.reply_text("❌ Channel not found.")


# ================= BUTTONS =================

async def buttons(update, context):
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    data = query.data

    if data == "verify":
        if await check_membership(context.bot, user_id):
            await query.edit_message_text(
                "✅ Membership verified!\n\n"
                "Now send /start again to continue."
            )
        else:
            await send_force_join(query.message, context.bot)

        return

    if not is_admin(user_id):
        await query.answer("Admin only.", show_alert=True)
        return

    if data == "home":
        await query.edit_message_text(
            "👑 UZIX File Store Admin Panel",
            reply_markup=main_menu()
        )

    elif data == "settings":
        await query.edit_message_text(
            "⚙️ Admin Settings",
            reply_markup=admin_menu()
        )

    elif data == "set_start_message":
        context.user_data["awaiting_start_message"] = True

        current = (
            get_setting("start_message")
            or "(No message set)"
        )

        await query.edit_message_text(
            "💬 SET CUSTOM START MESSAGE\n\n"
            "Send your new welcome message now.\n\n"
            "Current message:\n"
            f"{current}\n\n"
            "Send /cancel to cancel.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(
                    "🔙 Back",
                    callback_data="settings"
                )]
            ])
        )

    elif data == "protect":
        set_setting(
            "protect",
            "0" if protection() else "1"
        )

        await query.edit_message_reply_markup(
            reply_markup=admin_menu()
        )

    elif data == "force":
        current = get_setting("force_join") == "1"

        set_setting(
            "force_join",
            "0" if current else "1"
        )

        await query.edit_message_reply_markup(
            reply_markup=admin_menu()
        )

    elif data == "delete_menu":
        keyboard = [
            [
                InlineKeyboardButton("1 minute", callback_data="del_60"),
                InlineKeyboardButton("5 minutes", callback_data="del_300")
            ],
            [
                InlineKeyboardButton("15 minutes", callback_data="del_900"),
                InlineKeyboardButton("30 minutes", callback_data="del_1800")
            ],
            [
                InlineKeyboardButton("1 hour", callback_data="del_3600"),
                InlineKeyboardButton("6 hours", callback_data="del_21600")
            ],
            [InlineKeyboardButton("24 hours", callback_data="del_86400")],
            [InlineKeyboardButton("Never", callback_data="del_0")],
            [InlineKeyboardButton("🔙 Back", callback_data="settings")]
        ]

        await query.edit_message_text(
            "⏱ Choose Auto Delete Time:",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data.startswith("del_"):
        seconds = int(data.split("_")[1])

        set_setting("auto_delete", seconds)

        await query.edit_message_text(
            "✅ Auto Delete setting updated.",
            reply_markup=admin_menu()
        )

    elif data == "add_channel":
        await query.edit_message_text(
            "➕ Add a public channel:\n\n"
            "Send this command in bot chat:\n"
            "/addchannel @channelusername"
        )

    elif data == "channels":
        channels = get_channels()

        text = "📢 Force Join Channels:\n\n"
        text += "\n".join(channels) if channels else "No channels added."

        text += "\n\nTo remove: /removechannel @channelusername"

        await query.edit_message_text(
            text,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 Back", callback_data="settings")]
            ])
        )

    elif data == "files":
        with db() as con:
            rows = con.execute(
                "SELECT code, file_name FROM files "
                "ORDER BY created_at DESC LIMIT 20"
            ).fetchall()

        if not rows:
            await query.message.reply_text("No files uploaded yet.")
        else:
            bot = await context.bot.get_me()

            text = "📁 Recent Files:\n\n"

            for row in rows:
                text += (
                    f"📄 {row['file_name']}\n"
                    f"https://t.me/{bot.username}?start={row['code']}\n\n"
                )

            await query.message.reply_text(text)

    elif data == "help":
        await query.message.reply_text(
            "UZIX File Store\n\n"
            "Admin: Send a file to generate a link.\n"
            "Users: Open the link and press Start."
        )


# ================= MAIN =================

def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing.")

    init_db()

    app = Application.builder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("addchannel", addchannel))
    app.add_handler(CommandHandler("removechannel", removechannel))
    app.add_handler(CommandHandler("cancel", cancel))

    app.add_handler(CallbackQueryHandler(buttons))

    # Custom start message input
    app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND,
        save_start_message
    ))

    # File uploads
    app.add_handler(MessageHandler(
        filters.Document.ALL
        | filters.VIDEO
        | filters.PHOTO
        | filters.AUDIO
        | filters.VOICE
        | filters.ANIMATION
        | filters.VIDEO_NOTE,
        receive_file
    ))

    logger.info("UZIX File Store started.")
    app.run_polling()


if __name__ == "__main__":
    main()
