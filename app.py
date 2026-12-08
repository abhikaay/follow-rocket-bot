import os
import sys
import re
import time
import glob
import asyncio
import logging
import subprocess
import threading
import urllib.request
from datetime import datetime

import gradio as gr
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode, ChatAction
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from solver import solve_shortlink_with_browser

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
URL_REGEX = re.compile(
    r"https?://(?:www\.)?[-a-zA-Z0-9@:%._\+~#=]{1,256}\.[a-zA-Z0-9()]{1,6}\b[-a-zA-Z0-9()@:%_\+.~#?&//=]*"
)

LOG_BUFFER = []


def add_log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    LOG_BUFFER.append(line)
    if len(LOG_BUFFER) > 50:
        LOG_BUFFER.pop(0)


def start_cf_solver():
    """Start pre-built B00H0O/cloudflare-solver on http://localhost:407."""
    bin_path = "/opt/cloudflare-solver/target/release/turnstile-solver"
    if not os.path.exists(bin_path):
        add_log("CF-Solver binary not found at /opt/cloudflare-solver.")
        return

    chrome_candidates = (
        glob.glob("/ms-playwright/chromium-*/chrome-linux/chrome")
        + glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux/chrome"))
        + glob.glob("/usr/bin/chromium*")
        + glob.glob("/usr/bin/google-chrome*")
    )
    if not chrome_candidates:
        add_log("CF-Solver: Chromium binary not found for CHROME_BIN.")
        return

    chrome_bin = chrome_candidates[0]
    add_log(f"CF-Solver: Starting with CHROME_BIN={chrome_bin}")
    try:
        env = os.environ.copy()
        env["CHROME_BIN"] = chrome_bin
        subprocess.Popen(
            [bin_path],
            cwd="/opt/cloudflare-solver",
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(10):
            try:
                with urllib.request.urlopen("http://localhost:407/health", timeout=1) as r:
                    if r.status == 200:
                        add_log("CF-Solver (B00H0O/cloudflare-solver) LIVE on :407!")
                        return
            except Exception:
                time.sleep(0.5)
        add_log("CF-Solver started (health check pending).")
    except Exception as e:
        add_log(f"CF-Solver startup error: {e}")


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    welcome_text = (
        "🤖 *Follow Rocket Cloud Captcha Bypasser*\n\n"
        "Main Cloud Headless Chromium + B00H0O/cloudflare-solver par chal raha hoon!\n\n"
        "🔗 *Supported Links:*\n"
        "• GPLinks / AroLinks / Droplink\n"
        "• VPLink / ShrinkMe / Ouo.io\n"
        "• TinyURL / Bitly / Direct Links\n\n"
        "👉 *Koi bhi shortlink yahan send karein!*"
    )
    await update.message.reply_text(welcome_text, parse_mode=ParseMode.MARKDOWN)


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "💡 Bas kisi bhi ad-link ya shortlink ko yahan paste karein. Cloud browser countdown aur captcha solve karke final link dega!"
    )


async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text or ""
    urls = URL_REGEX.findall(text)
    if not urls:
        await update.message.reply_text("⚠️ Kripya valid shortlink URL send karein.")
        return

    url = urls[0]
    add_log(f"Received URL from Telegram: {url}")

    status_msg = await update.message.reply_text(
        f"⚡ *Cloud Browser Starting...*\n`{url}`\n\n⏳ Connecting to headless Chromium...",
        parse_mode=ParseMode.MARKDOWN,
    )

    async def progress_cb(msg_text: str):
        try:
            await status_msg.edit_text(
                f"⚡ *Bypassing Link...*\n`{url}`\n\n{msg_text}",
                parse_mode=ParseMode.MARKDOWN,
            )
        except Exception:
            pass

    try:
        await context.bot.send_chat_action(
            chat_id=update.effective_chat.id, action=ChatAction.TYPING
        )
        res = await solve_shortlink_with_browser(url, progress_cb=progress_cb, log_cb=add_log)

        if res.get("status") == "success":
            dest = res["destination_url"]
            elapsed = res["elapsed_time"]
            method = res.get("method", "Cloud Chromium")
            add_log(f"SUCCESS ({elapsed}s): {url} -> {dest}")

            reply_text = (
                "✅ *LINK BYPASSED SUCCESSFULLY!*\n\n"
                f"⏱️ *Time:* `{elapsed}s`\n"
                f"🛡️ *Engine:* `{method}`\n\n"
                f"🎯 *Original:* `{url}`\n\n"
                f"🚀 *Direct Destination:*\n{dest}"
            )
            markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton("🔗 Open Direct Link", url=dest)]]
            )
            await status_msg.edit_text(
                reply_text,
                reply_markup=markup,
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
        else:
            reason = res.get("reason", "Could not bypass within timeout.")
            add_log(f"FAILED: {url} -> {reason}")
            await status_msg.edit_text(
                f"❌ *Bypass Failed*\n\nLink: `{url}`\nReason: {reason}",
                parse_mode=ParseMode.MARKDOWN,
                disable_web_page_preview=True,
            )
    except Exception as e:
        add_log(f"ERROR handling {url}: {e}")
        await status_msg.edit_text(f"❌ Error: {e}")


async def bot_runner():
    if not BOT_TOKEN:
        add_log("ERROR: BOT_TOKEN environment variable is not set!")
        return

    start_cf_solver()

    add_log("Starting Telegram Bot polling on Render...")
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), handle_link))

    async with app:
        await app.start()
        await app.updater.start_polling(drop_pending_updates=True)
        add_log("Telegram Bot is LIVE & LISTENING 24/7!")
        while True:
            await asyncio.sleep(3600)


def start_bot_thread():
    def _run():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(bot_runner())

    t = threading.Thread(target=_run, daemon=True)
    t.start()


start_bot_thread()


async def test_ui_bypass(url: str):
    if not url or not url.strip():
        return "Please enter a valid URL."
    res = await solve_shortlink_with_browser(url.strip(), log_cb=add_log)
    if res.get("status") == "success":
        return f"✅ Success ({res['elapsed_time']}s):\n{res['destination_url']}"
    return f"❌ Failed ({res.get('elapsed_time', 0)}s): {res.get('reason')}"


def get_logs():
    return "\n".join(LOG_BUFFER) or "Waiting for logs..."


with gr.Blocks(title="Follow Rocket Cloud Bypasser") as demo:
    gr.Markdown("# 🚀 Follow Rocket Cloud Captcha & Shortlink Bypasser")
    gr.Markdown("Status: **Telegram Bot Running on Render** (`@followrocketbot`)")
    with gr.Row():
        url_in = gr.Textbox(label="Test Shortlink URL", placeholder="https://gplinks.co/...")
        btn = gr.Button("Bypass Link", variant="primary")
    out = gr.Textbox(label="Result", lines=3)
    btn.click(test_ui_bypass, inputs=url_in, outputs=out)

    logs_box = gr.Textbox(label="Live Bot Logs", value=get_logs, lines=12)
    refresh_btn = gr.Button("Refresh Logs")
    refresh_btn.click(get_logs, outputs=logs_box)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    demo.launch(server_name="0.0.0.0", server_port=port)
