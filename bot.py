import asyncio
import base64
import html
import logging
import os
import re
from collections import defaultdict
from io import BytesIO
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from pypdf import PdfReader

BOT_TOKEN = os.getenv("BOT_TOKEN")
POLLINATIONS_TOKEN = os.getenv("POLLINATIONS_TOKEN")

MODELS = [
    ("gemini", "Gemini"),
    ("openai-large", "GPT"),
    ("deepseek", "DeepSeek"),
]

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

API_URL = "".join(["https://", "gen.", "pollinations.", "ai/", "v1/", "chat/", "completions"])

PROMPTS = {
    "full": (
        "Ты — внимательный преподаватель-эксперт. Отвечай на русском языке. "
        "Внимательно прочитай каждое слово и вариант ответа. "
        "Решай задания пошагово, проверяй себя и четко выделяй финальный ответ."
    ),
    "short": (
        "Ты — внимательный эксперт. Отвечай на русском языке. "
        "Внимательно проверь все условия и варианты, но в ответе напиши "
        "только номер задания и точный правильный ответ без лишней воды."
    )
}

user_history = defaultdict(list)
user_mode = defaultdict(lambda: "full")
user_model_idx = defaultdict(int)
album_buffer = defaultdict(list)

def get_menu(user_id: int) -> ReplyKeyboardMarkup:
    mode_btn = "⚡ Краткий ответ" if user_mode[user_id] == "full" else "📖 Подробный разбор"
    model_label = MODELS[user_model_idx[user_id]][1]
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=mode_btn), KeyboardButton(text=f"🧠 Модель: {model_label}")],
            [KeyboardButton(text="💡 Объясни проще"), KeyboardButton(text="🧹 Новый чат")]
        ],
        resize_keyboard=True
    )

def format_html(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"```(?:\w+)?\n(.*?)```", r"<pre>\1</pre>", escaped, flags=re.DOTALL)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped)
    return escaped

async def send_full_answer(message: Message, text: str):
    uid = message.from_user.id
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)] or ["Пустой ответ"]
    for idx, chunk in enumerate(chunks):
        kb = get_menu(uid) if idx == len(chunks) - 1 else None
        try:
            await message.answer(format_html(chunk), parse_mode="HTML", reply_markup=kb)
        except Exception:
            await message.answer(chunk, reply_markup=kb)

async def ask_ai(user_id: int, prompt: str, images: list[bytes] = None) -> str:
    user_content = [{"type": "text", "text": prompt}]
    if images:
        for img in images:
            b64 = base64.b64encode(img).decode("utf-8")
            user_content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    user_history[user_id].append({"role": "user", "content": user_content})
    user_history[user_id] = user_history[user_id][-6:]

    headers = {
        "Authorization": f"Bearer {POLLINATIONS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": MODELS[user_model_idx[user_id]][0],
        "messages": [{"role": "system", "content": PROMPTS[user_mode[user_id]]}] + user_history[user_id],
        "temperature": 0.1,
    }

    async with aiohttp.ClientSession() as session:
        async with session.post(API_URL, headers=headers, json=payload) as resp:
            if resp.status != 200:
                return f"⚠️ Ошибка ({resp.status}): {await resp.text()}"
            data = await resp.json()
            answer = data["choices"][0]["message"]["content"]
            user_history[user_id].append({"role": "assistant", "content": answer})
            return answer

@dp.message(CommandStart())
async def cmd_start(message: Message):
    uid = message.from_user.id
    user_history[uid].clear()
    await message.answer(
        "Привет! Отправь текст, одно или несколько фото сразу (альбомом) либо PDF-файл.",
        reply_markup=get_menu(uid)
    )

@dp.message(F.text.in_({"⚡ Краткий ответ", "📖 Подробный разбор"}))
async def switch_mode(message: Message):
    uid = message.from_user.id
    user_mode[uid] = "short" if user_mode[uid] == "full" else "full"
    status = "⚡ Краткий ответ" if user_mode[uid] == "short" else "📖 Подробный разбор"
    await message.answer(f"Режим переключён на: <b>{status}</b>", parse_mode="HTML", reply_markup=get_menu(uid))

@dp.message(F.text.startswith("🧠 Модель:"))
async def switch_model(message: Message):
    uid = message.from_user.id
    user_model_idx[uid] = (user_model_idx[uid] + 1) % len(MODELS)
    name = MODELS[user_model_idx[uid]][1]
    await message.answer(f"Нейросеть переключена на: <b>{name}</b>", parse_mode="HTML", reply_markup=get_menu(uid))

@dp.message(F.text == "🧹 Новый чат")
async def clear_chat(message: Message):
    uid = message.from_user.id
    user_history[uid].clear()
    await message.answer("🧹 Память очищена. Начинаем новый чат!", reply_markup=get_menu(uid))

@dp.message(F.text == "💡 Объясни проще")
async def explain_simpler(message: Message):
    uid = message.from_user.id
    wait_msg = await message.answer("Сек, объясняю проще...")
    answer = await ask_ai(uid, "Объясни это же решение максимально просто, на пальцах.")
    await wait_msg.delete()
    await send_full_answer(message, answer)

@dp.message(F.photo)
async def handle_photo(message: Message):
    uid = message.from_user.id
    if message.media_group_id:
        mg_id = message.media_group_id
        album_buffer[mg_id].append(message)
        if len(album_buffer[mg_id]) > 1:
            return
        await asyncio.sleep(1.5)
        msgs = sorted(album_buffer.pop(mg_id), key=lambda m: m.message_id)
        wait_msg = await message.answer(f"Сек, изучаю альбом из {len(msgs)} фото...")
        images = []
        prompt = "Внимательно прочитай и реши все задания со всех прикреплённых страниц по порядку."
        for m in msgs:
            if m.caption:
                prompt = m.caption
            buf = BytesIO()
            await bot.download(m.photo[-1], destination=buf)
            images.append(buf.getvalue())
        try:
            answer = await ask_ai(uid, prompt, images)
            await wait_msg.delete()
            await send_full_answer(message, answer)
        except Exception as e:
            await wait_msg.edit_text(f"❌ Ошибка: {e}")
        return

    wait_msg = await message.answer("Сек, внимательно изучаю фото...")
    buf = BytesIO()
    await bot.download(message.photo[-1], destination=buf)
    prompt = message.caption or "Внимательно прочитай и реши все задания на картинке по порядку."
    try:
        answer = await ask_ai(uid, prompt, [buf.getvalue()])
        await wait_msg.delete()
        await send_full_answer(message, answer)
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка: {e}")

@dp.message(F.document)
async def handle_document(message: Message):
    uid = message.from_user.id
    mime = message.document.mime_type or ""
    file_name = (message.document.file_name or "").lower()

    if mime.startswith("image/"):
        wait_msg = await message.answer("Сек, изучаю фото в высоком качестве...")
        buf = BytesIO()
        await bot.download(message.document, destination=buf)
        prompt = message.caption or "Внимательно прочитай и реши все задания на картинке по порядку."
        try:
            answer = await ask_ai(uid, prompt, [buf.getvalue()])
            await wait_msg.delete()
            await send_full_answer(message, answer)
        except Exception as e:
            await wait_msg.edit_text(f"❌ Ошибка: {e}")
    elif mime == "application/pdf" or file_name.endswith(".pdf"):
        wait_msg = await message.answer("Сек, читаю PDF-документ...")
        buf = BytesIO()
        await bot.download(message.document, destination=buf)
        try:
            reader = PdfReader(buf)
            pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
            if not pdf_text:
                await wait_msg.edit_text("⚠️ В этом PDF нет текстового слоя (это скан). Пришли его как скриншот/фото!")
                return
            task = message.caption or "Реши задания из этого документа по порядку:"
            answer = await ask_ai(uid, f"{task}\n\n{pdf_text[:12000]}")
            await wait_msg.delete()
            await send_full_answer(message, answer)
        except Exception as e:
            await wait_msg.edit_text(f"❌ Ошибка чтения PDF: {e}")
    else:
        await message.answer("Поддерживаю фото (обычные, файлом, альбомом) и PDF-документы.", reply_markup=get_menu(uid))

@dp.message(F.text)
async def handle_text(message: Message):
    uid = message.from_user.id
    wait_msg = await message.answer("Сек...")
    try:
        answer = await ask_ai(uid, message.text)
        await wait_msg.delete()
        await send_full_answer(message, answer)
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
