import asyncio
import base64
import logging
import os
from collections import defaultdict
from io import BytesIO
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

BOT_TOKEN = os.getenv("BOT_TOKEN")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
MODEL_NAME = "openai/gpt-4o"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

API_URL = "".join(["https://", "models.", "github.", "ai/", "inference/", "chat/", "completions"])

PROMPTS = {
    "full": "Ты — умный помощник. Решай задачи пошагово, объясняй логику простым языком и четко выделяй финальный ответ.",
    "short": "Ты — умный помощник. Дай только максимально краткое решение (1–2 строчки) и сразу точный финальный ответ без лишней воды."
}

user_history = defaultdict(list)
user_mode = defaultdict(lambda: "full")  # По умолчанию подробный разбор

def get_kb(user_id: int) -> InlineKeyboardMarkup:
    mode_btn = "⚡ Вкл. краткий ответ" if user_mode[user_id] == "full" else "📖 Вкл. подробный разбор"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=mode_btn, callback_data="toggle_mode")],
        [
            InlineKeyboardButton(text="💡 Объясни проще", callback_data="simpler"),
            InlineKeyboardButton(text="🧹 Новый диалог", callback_data="clear")
        ]
    ])

async def ask_github_ai(user_id: int, prompt: str, image_bytes: bytes = None) -> str:
    user_content = [{"type": "text", "text": prompt}]
    if image_bytes:
        b64 = base64.b64encode(image_bytes).decode("utf-8")
        user_content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    user_history[user_id].append({"role": "user", "content": user_content})
    user_history[user_id] = user_history[user_id][-6:]

    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
    }
    payload = {
        "model": MODEL_NAME,
        "messages": [{"role": "system", "content": PROMPTS[user_mode[user_id]]}] + user_history[user_id],
        "temperature": 0.3,
        "max_tokens": 2000,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(API_URL, headers=headers, json=payload) as resp:
            if resp.status != 200:
                return f"⚠️ Ошибка API ({resp.status}): {await resp.text()}"
            data = await resp.json()
            answer = data["choices"][0]["message"]["content"]
            answer = "Сек" if answer.strip() == "OK" else answer
            user_history[user_id].append({"role": "assistant", "content": answer})
            return answer

@dp.message(CommandStart())
async def cmd_start(message: Message):
    uid = message.from_user.id
    user_history[uid].clear()
    await message.answer("Привет! Отправь текст задачи или фото. Режим можно менять кнопкой ниже:", reply_markup=get_kb(uid))

@dp.callback_query(F.data == "toggle_mode")
async def cb_toggle_mode(callback: CallbackQuery):
    uid = callback.from_user.id
    user_mode[uid] = "short" if user_mode[uid] == "full" else "full"
    label = "⚡ Краткий ответ" if user_mode[uid] == "short" else "📖 Подробный разбор"
    await callback.answer(f"Режим: {label}")
    await callback.message.edit_reply_markup(reply_markup=get_kb(uid))

@dp.callback_query(F.data == "clear")
async def cb_clear(callback: CallbackQuery):
    uid = callback.from_user.id
    user_history[uid].clear()
    await callback.answer("Контекст очищен!")
    await callback.message.answer("🧹 Память очищена. Жду новую задачу!", reply_markup=get_kb(uid))

@dp.callback_query(F.data == "simpler")
async def cb_simpler(callback: CallbackQuery):
    uid = callback.from_user.id
    await callback.answer("Упрощаю...")
    wait_msg = await callback.message.answer("Сек, объясняю проще...")
    answer = await ask_github_ai(uid, "Объясни это же решение максимально просто, на пальцах.")
    await wait_msg.edit_text(answer[:4000], reply_markup=get_kb(uid))

@dp.message(F.photo)
async def handle_photo(message: Message):
    uid = message.from_user.id
    wait_msg = await message.answer("Сек, изучаю фото...")
    file_io = BytesIO()
    await bot.download(message.photo[-1], destination=file_io)
    prompt = message.caption or "Реши задание на картинке."
    try:
        answer = await ask_github_ai(uid, prompt, file_io.getvalue())
        await wait_msg.edit_text(answer[:4000], reply_markup=get_kb(uid))
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка: {e}")

@dp.message(F.text)
async def handle_text(message: Message):
    uid = message.from_user.id
    wait_msg = await message.answer("Сек...")
    try:
        answer = await ask_github_ai(uid, message.text)
        await wait_msg.edit_text(answer[:4000], reply_markup=get_kb(uid))
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка: {e}")

async def health_check(request):
    return web.Response(text="Bot is running!")

async def main():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 8080))).start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
