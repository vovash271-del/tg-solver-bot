import asyncio, base64, html, logging, os, re
from collections import defaultdict
from io import BytesIO
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from pypdf import PdfReader

BOT_TOKEN, OR_TOKEN = os.getenv("BOT_TOKEN"), os.getenv("OPENROUTER_TOKEN")
MODELS = [
    ("google/gemma-4-31b-it:free", "1. Gemma 4 31B"),
    ("nvidia/nemotron-3.5-super-vl:free", "2. Nemotron VL"),
    ("google/gemma-4-26b-a4b-it:free", "3. Gemma 4 26B"),
    ("nvidia/nemotron-3-nano-omni:free", "4. Nemotron Omni"),
    ("z-ai/glm-5.3:free", "5. GLM 5.3"),
    ("nvidia/nemotron-3-ultra:free", "6. Nemotron Ultra"),
    ("nvidia/nemotron-3.5-lightning:free", "7. Nemotron Fast"),
    ("langchain/raven-1:free", "8. Raven 1"),
    ("openrouter/free", "9. Авто OpenRouter"),
    ("pollinations", "10. Резерв (0 ₽)"),
]
OR_URL = "".join(["https://", "openrouter.", "ai/", "api/", "v1/", "chat/", "completions"])
BACKUP_URL = "".join(["https://", "text.", "pollinations.", "ai/", "openai"])
PROMPTS = {
    "full": "Ты — внимательный преподаватель. Отвечай на русском. Внимательно читай текст и варианты на фото, решай пошагово и выделяй ответ.",
    "short": "Ты — внимательный эксперт. Отвечай на русском. Проверь решение про себя, но напиши только номер и точный правильный ответ."
}

logging.basicConfig(level=logging.INFO)
bot, dp = Bot(token=BOT_TOKEN), Dispatcher()
history, mode, model_idx, albums = defaultdict(list), defaultdict(lambda: "full"), defaultdict(int), defaultdict(list)

def menu(uid: int) -> ReplyKeyboardMarkup:
    m_btn = "⚡ Краткий ответ" if mode[uid] == "full" else "📖 Подробный разбор"
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text=m_btn), KeyboardButton(text=f"🧠 {MODELS[model_idx[uid]][1]}")],
        [KeyboardButton(text="💡 Объясни проще"), KeyboardButton(text="🧹 Новый чат")]
    ], resize_keyboard=True)

def to_html(t: str) -> str:
    t = html.escape(t)
    t = re.sub(r"```(?:\w+)?\n(.*?)```", r"<pre>\1</pre>", t, flags=re.DOTALL)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", re.sub(r"`([^`]+)`", r"<code>\1</code>", t))

async def send_reply(msg: Message, text: str):
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)] or ["Пустой ответ"]
    for i, c in enumerate(chunks):
        kb = menu(msg.from_user.id) if i == len(chunks) - 1 else None
        try:
            await msg.answer(to_html(c), parse_mode="HTML", reply_markup=kb)
        except Exception:
            await msg.answer(c, reply_markup=kb)

async def ask_ai(uid: int, prompt: str, imgs: list[bytes] = None) -> str:
    content = [{"type": "text", "text": prompt}] + (
        [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(im).decode()}"}} for im in imgs] if imgs else []
    )
    msgs = [{"role": "system", "content": PROMPTS[mode[uid]]}] + history[uid] + [{"role": "user", "content": content}]
    hdr = {"Authorization": f"Bearer {OR_TOKEN}", "Content-Type": "application/json"}
    order = [MODELS[model_idx[uid]][0]] + [m[0] for m in MODELS if m[0] != MODELS[model_idx[uid]][0]]

    async with aiohttp.ClientSession() as s:
        for slug in order:
            if slug == "pollinations":
                async with s.post(BACKUP_URL, json={"model": "openai", "messages": msgs, "temperature": 0.1}) as r2:
                    if r2.status == 200:
                        ans = (await r2.json())["choices"][0]["message"]["content"]
                        history[uid] = (history[uid] + [{"role": "user", "content": prompt}, {"role": "assistant", "content": ans}])[-6:]
                        return ans
                continue
            if not OR_TOKEN:
                continue
            async with s.post(OR_URL, headers=hdr, json={"model": slug, "messages": msgs, "temperature": 0.1}) as r:
                if r.status == 200:
                    data = await r.json()
                    if "choices" in data:
                        ans = data["choices"][0]["message"]["content"]
                        history[uid] = (history[uid] + [{"role": "user", "content": prompt}, {"role": "assistant", "content": ans}])[-6:]
                        return ans

    return "⏳ Все 10 бесплатных серверов сейчас заняты. Подожди 30 секунд и отправь задачу ещё раз."

@dp.message(CommandStart())
async def start(m: Message):
    history[m.from_user.id].clear()
    await m.answer("Привет! Отправь текст, фото (можно альбомом) или PDF.", reply_markup=menu(m.from_user.id))

@dp.message(F.text.in_({"⚡ Краткий ответ", "📖 Подробный разбор"}))
async def toggle_mode(m: Message):
    uid = m.from_user.id
    mode[uid] = "short" if mode[uid] == "full" else "full"
    await m.answer(f"Режим: <b>{'⚡ Краткий ответ' if mode[uid] == 'short' else '📖 Подробный разбор'}</b>", parse_mode="HTML", reply_markup=menu(uid))

@dp.message(F.text.startswith("🧠 "))
async def toggle_model(m: Message):
    uid = m.from_user.id
    model_idx[uid] = (model_idx[uid] + 1) % len(MODELS)
    await m.answer(f"Модель: <b>{MODELS[model_idx[uid]][1]}</b>", parse_mode="HTML", reply_markup=menu(uid))

@dp.message(F.text == "🧹 Новый чат")
async def clear(m: Message):
    history[m.from_user.id].clear()
    await m.answer("🧹 Память очищена!", reply_markup=menu(m.from_user.id))

@dp.message(F.text == "💡 Объясни проще")
async def simpler(m: Message):
    w = await m.answer("Сек, упрощаю...")
    ans = await ask_ai(m.from_user.id, "Объясни это же решение максимально просто, на пальцах.")
    await w.delete()
    await send_reply(m, ans)

async def process_media(m: Message, prompt: str, imgs: list[bytes] = None):
    w = await m.answer("Сек...")
    try:
        ans = await ask_ai(m.from_user.id, prompt, imgs)
        await w.delete()
        await send_reply(m, ans)
    except Exception as e:
        await w.edit_text(f"❌ Ошибка: {e}")

@dp.message(F.photo)
async def on_photo(m: Message):
    if m.media_group_id:
        albums[m.media_group_id].append(m)
        if len(albums[m.media_group_id]) > 1: return
        await asyncio.sleep(1.5)
        msgs = sorted(albums.pop(m.media_group_id), key=lambda x: x.message_id)
        imgs, pr = [], next((x.caption for x in msgs if x.caption), "Реши все задания со всех страниц по порядку.")
        for x in msgs:
            b = BytesIO(); await bot.download(x.photo[-1], destination=b); imgs.append(b.getvalue())
        return await process_media(m, pr, imgs)
    b = BytesIO(); await bot.download(m.photo[-1], destination=b)
    await process_media(m, m.caption or "Внимательно прочитай и реши задания на фото.", [b.getvalue()])

@dp.message(F.document)
async def on_doc(m: Message):
    mime, name = m.document.mime_type or "", (m.document.file_name or "").lower()
    b = BytesIO(); await bot.download(m.document, destination=b)
    if mime.startswith("image/"):
        await process_media(m, m.caption or "Внимательно прочитай и реши задания на фото.", [b.getvalue()])
    elif mime == "application/pdf" or name.endswith(".pdf"):
        txt = "\n".join(p.extract_text() or "" for p in PdfReader(b).pages).strip()
        if not txt: return await m.answer("⚠️ Это скан без текста. Пришли его как фото!")
        await process_media(m, f"{m.caption or 'Реши задания из PDF:'}\n\n{txt[:12000]}")

@dp.message(F.text)
async def on_text(m: Message):
    await process_media(m, m.text)

async def main():
    app = web.Application()
    app.router.add_get("/", lambda r: web.Response(text="Bot is running!"))
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 8080))).start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
