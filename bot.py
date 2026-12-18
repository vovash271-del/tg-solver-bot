import asyncio
import base64
import logging
import os
from io import BytesIO
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from openai import AsyncOpenAI

BOT_TOKEN = os.getenv("BOT_TOKEN")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
MODEL_NAME = "openai/gpt-4o"

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

AI_ENDPOINT = "".join(["https://", "models.", "github.", "ai/", "inference"])

ai_client = AsyncOpenAI(
    base_url=AI_ENDPOINT,
    api_key=GITHUB_TOKEN,
)

SYSTEM_PROMPT = (
    "Ты — умный помощник для решения практических и учебных задач. "
    "Решай задачи пошагово, объясняй логику простым языком и четко выделяй финальный ответ."
)

async def ask_github_ai(prompt: str, image_bytes: bytes = None) -> str:
    user_content = [{"type": "text", "text": prompt}]

    if image_bytes:
        base64_image = base64.b64encode(image_bytes).decode("utf-8")
        user_content.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/jpeg;base64,{base64_image}"}
        })

    response = await ai_client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        temperature=0.3,
        max_tokens=2000,
    )
    if isinstance(response, str):
        return response
    return response.choices[0].message.content


@dp.message(CommandStart())
async def cmd_start(message: Message):
    await message.answer("Привет! Я работаю в облаке 24/7. Отправь текст задачи или фото!")

@dp.message(F.photo)
async def handle_photo(message: Message):
    wait_msg = await message.answer("⏳ Изучаю фото и решаю задачу...")
    photo = message.photo[-1]
    file_io = BytesIO()
    await bot.download(photo, destination=file_io)
    image_bytes = file_io.getvalue()

    prompt = message.caption if message.caption else "Реши задание на картинке по шагам."

    try:
        answer = await ask_github_ai(prompt=prompt, image_bytes=image_bytes)
        await wait_msg.edit_text(answer)
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка: {e}")

@dp.message(F.text)
async def handle_text(message: Message):
    wait_msg = await message.answer("⏳ Думаю над решением...")
    try:
        answer = await ask_github_ai(prompt=message.text)
        await wait_msg.edit_text(answer)
    except Exception as e:
        await wait_msg.edit_text(f"❌ Ошибка: {e}")

async def health_check(request):
    return web.Response(text="Bot is running!")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

async def main():
    await start_web_server()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
