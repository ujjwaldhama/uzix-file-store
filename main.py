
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
STORAGE_CHANNEL = int(
    os.getenv("STORAGE_CHANNEL", "-1005953082897")
)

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
            ON CONFLICT(key) DO UPDATE SET value=excluded.value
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

    delete_label = (
        f"{delete_time // 60} minutes"
        if delete_time >= 60 and delete_time % 60 == 0
        else f"{delete_time} seconds" if delete_time else "Never"
    )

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


async def force_join_message(update):
    buttons = []

    for channel in get_channels():
        try:
            chat = await update.get_bot().get_chat(channel)
            if chat.username:
                buttons.append([
                    InlineKeyboardButton(
                        f"Join {chat.title}",
                        url=f"https://t.me/{chat.username}"
                    )
                ])
        except TelegramError:
            pass

    buttons.append([
        InlineKeyboardButton(
            "✅ I've Joined - Verify",
            callback_data="verify"
        )
    ])

    await update.message.reply_text(
        "🔒 Access Required!\n\n"
        "Please join all required channels and verify.",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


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

    context.job_queue.run_once(
        delete_delivered_message,
        when=timedelta(seconds=seconds),
        data={
            "chat_id": chat_id,
            "message_id": message_id,
        },
        name=f"delete_{chat_id}_{message_id}"
    )


# ================= START =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    if context.args:
        if not await check_membership(
            context.bot, user.id
        ):
            await force_join_message(update)
            return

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
                chat_id=update.effective_chat.id,
                from_chat_id=STORAGE_CHANNEL,
                message_id=item["message_id"],
                protect_content=protection()
            )

            await schedule_delete(
                context,
                update.effective_chat.id,
                sent.message_id
            )

        except TelegramError:
            logger.exception("File delivery failed")
            await update.message.reply_text(
                "❌ File delivery failed. Please contact admin."
            )

        return

    if is_admin(user.id):
        await update.message.reply_text(
            "👑 Welcome Admin!\n\n"
            "Send me any supported file to create a link.",
            reply_markup=main_menu()
        )
    else:
        await update.message.reply_text(
            "👋 Welcome to UZIX File Store!",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(
                    "📢 Verify Membership",
                    callback_data="verify"
                )]
            ])
        )


# ================= FILE UPLOAD =================

async def receive_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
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
            msg.document.file_name
            if msg.document else
            msg.video.file_name
            if msg.video else
            "Telegram Media"
        )

        with db() as con:
            con.execute(
                "INSERT INTO files(code, message_id, file_name) VALUES (?, ?, ?)",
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

async def addchannel(update: Update, context: ContextTypes.DEFAULT_TYPE):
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


async def removechannel(update: Update, context: ContextTypes.DEFAULT_TYPE):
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

async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    user_id = query.from_user.id
    data = query.data

    if data == "verify":
        if await check_membership(context.bot, user_id):
            await query.edit_message_text(
                "✅ Membership verified! Send /start again to continue."
            )
        else:
            buttons = []
            for channel in get_channels():
                try:
                    chat = await context.bot.get_chat(channel)
                    if chat.username:
                        buttons.append([
                            InlineKeyboardButton(
                                f"Join {chat.title}",
                                url=f"https://t.me/{chat.username}"
                            )
                        ])
                except TelegramError:
                    pass

            buttons.append([
                InlineKeyboardButton(
                    "✅ Verify Again",
                    callback_data="verify"
                )
            ])

            await query.edit_message_reply_markup(
                reply_markup=InlineKeyboardMarkup(buttons)
            )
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
        set_setting("force_join", "0" if current else "1")
        await query.edit_message_reply_markup(
            reply_markup=admin_menu()
        )

    elif data == "delete_menu":
        keyboard = [
            [InlineKeyboardButton("1 minute", callback_data="del_60"),
             InlineKeyboardButton("5 minutes", callback_data="del_300")],
            [InlineKeyboardButton("15 minutes", callback_data="del_900"),
             InlineKeyboardButton("30 minutes", callback_data="del_1800")],
            [InlineKeyboardButton("1 hour", callback_data="del_3600"),
             InlineKeyboardButton("6 hours", callback_data="del_21600")],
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
                "SELECT code, file_name FROM files ORDER BY created_at DESC LIMIT 20"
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

    app.add_handler(CallbackQueryHandler(buttons))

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
