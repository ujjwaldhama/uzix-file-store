
import os
import logging
import secrets

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
STORAGE_CHANNEL = int(os.getenv("STORAGE_CHANNEL", "-1005953082897"))
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Temporary in-memory link store.
# We will add persistent database storage in the next stage.
FILES = {}
PROTECT_CONTENT = True


def main_menu():
    keyboard = [
        [InlineKeyboardButton("📁 My Files", callback_data="myfiles")],
        [InlineKeyboardButton("🛡 No Saving / Sharing: ON", callback_data="toggle")],
        [InlineKeyboardButton("ℹ️ Help", callback_data="help")],
    ]
    return InlineKeyboardMarkup(keyboard)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global PROTECT_CONTENT

    if context.args:
        file_id = context.args[0]

        if file_id in FILES:
            item = FILES[file_id]
            await context.bot.copy_message(
                chat_id=update.effective_chat.id,
                from_chat_id=STORAGE_CHANNEL,
                message_id=item["message_id"],
                protect_content=PROTECT_CONTENT,
            )
            return

        await update.message.reply_text("❌ File link invalid or expired.")
        return

    await update.message.reply_text(
        "👋 Welcome to UZIX File Store!\n\n"
        "Send me a file to create a private sharing link.",
        reply_markup=main_menu(),
    )


async def receive_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if ADMIN_ID and update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("⛔ Only the admin can upload files.")
        return

    msg = update.message

    try:
        copied = await context.bot.copy_message(
            chat_id=STORAGE_CHANNEL,
            from_chat_id=msg.chat_id,
            message_id=msg.message_id,
        )

        code = secrets.token_urlsafe(8)
        FILES[code] = {"message_id": copied.message_id}

        me = await context.bot.get_me()
        link = f"https://t.me/{me.username}?start={code}"

        await msg.reply_text(
            f"✅ File saved successfully!\n\n"
            f"🔗 Your link:\n{link}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔗 Open Link", url=link)]
            ]),
        )

    except Exception:
        logger.exception("Upload failed")
        await msg.reply_text("❌ Upload failed. Check bot channel permissions.")


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global PROTECT_CONTENT

    query = update.callback_query
    await query.answer()

    if query.data == "toggle":
        if ADMIN_ID and query.from_user.id != ADMIN_ID:
            await query.answer("Admin only.", show_alert=True)
            return

        PROTECT_CONTENT = not PROTECT_CONTENT
        status = "ON" if PROTECT_CONTENT else "OFF"

        await query.edit_message_reply_markup(
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton(
                    f"🛡 No Saving / Sharing: {status}",
                    callback_data="toggle",
                )],
                [InlineKeyboardButton("📁 My Files", callback_data="myfiles")],
                [InlineKeyboardButton("ℹ️ Help", callback_data="help")],
            ])
        )

    elif query.data == "myfiles":
        await query.message.reply_text(
            f"📁 Total files stored: {len(FILES)}"
        )

    elif query.data == "help":
        await query.message.reply_text(
            "Send a PDF, video, photo or document to create a link."
        )


async def post_init(application):
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is missing.")


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is missing.")

    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(buttons))
    app.add_handler(MessageHandler(
        filters.Document.ALL | filters.VIDEO | filters.PHOTO | filters.AUDIO,
        receive_file,
    ))

    logger.info("UZIX File Store bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
