import asyncio, base64, html, logging, os, re
from collections import defaultdict
from io import BytesIO
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton
from pypdf import PdfReader

BOT_TOKEN, SF_TOKEN = os.getenv("BOT_TOKEN"), os.getenv("SILICONFLOW_TOKEN")
MODELS = [
    ("auto", "1. ⚡ Авто-выбор", True),
    ("Qwen/Qwen2.5-VL-72B-Instruct", "2. Qwen 2.5 VL 72B", True),
    ("THUDM/GLM-4.1V-9B-Thinking", "3. GLM-4.1V Thinking", True),
    ("deepseek-ai/DeepSeek-V4.1-Flash", "4. DeepSeek V4.1", False),
    ("Qwen/Qwen2.5-7B-Instruct", "5. Qwen 2.5 7B (Free)", False),
    ("THUDM/glm-4-9b-chat", "6. GLM-4 9B (Free)", False),
    ("deepseek-ai/DeepSeek-R1-Distill-Qwen-7B", "7. DeepSeek R1 7B (Free)", False),
    ("Qwen/Qwen3-8B", "8. Qwen 3 8B (Free)", False),
    ("zai-org/GLM-5.3-Flash", "9. GLM-5.3 Flash", True),
    ("deepseek-ai/DeepSeek-V4.1-Hash-1214", "10. DeepSeek V4.1 Hash", True),
]
API_URL = "".join(["https://", "api.", "siliconflow.", "com/", "v1/", "chat/", "completions"])
PROMPTS = {
    "full": "Ты — преподаватель. Отвечай на русском. Внимательно читай текст и варианты на фото, решай пошагово и выделяй ответ.",
    "short": "Ты — эксперт. Отвечай на русском. Проверь решение про себя, но напиши только номер и точный правильный ответ."
}

logging.basicConfig(level=logging.INFO)
bot, dp = Bot(token=BOT_TOKEN), Dispatcher()
history, mode, model_idx, albums, last_req, working_models = defaultdict(list), defaultdict(lambda: "full"), defaultdict(int), defaultdict(list), {}, set()

def main_menu(uid: int) -> ReplyKeyboardMarkup:
    m_btn = "⚡ Краткий ответ" if mode[uid] == "full" else "📖 Подробный разбор"
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=m_btn), KeyboardButton(text=f"🧠 {MODELS[model_idx[uid]][1]}")], [KeyboardButton(text="🧹 Новый чат")]], resize_keyboard=True)

def answer_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="⚡ Авто-выбор", callback_data="set_auto"), InlineKeyboardButton(text="🔄 Перерешать", callback_data="retry")]])

def models_kb() -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="🩺 Проверить все 10 моделей", callback_data="health_test")]] + [[InlineKeyboardButton(text=m[1], callback_data=f"set_m:{i}")] for i, m in enumerate(MODELS)]
    return InlineKeyboardMarkup(inline_keyboard=rows)

def to_html(t: str) -> str:
    t = re.sub(r"```(?:\w+)?\n(.*?)```", r"<pre>\1</pre>", html.escape(t), flags=re.DOTALL)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", re.sub(r"`([^`]+)`", r"<code>\1</code>", t))

async def send_reply(msg: Message, text: str):
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)] or ["Пустой ответ"]
    for i, c in enumerate(chunks):
        ikb = answer_kb() if i == len(chunks) - 1 else None
        try: await msg.answer(to_html(c), parse_mode="HTML", reply_markup=ikb)
        except Exception: await msg.answer(c, reply_markup=ikb)

async def ask_ai(uid: int, prompt: str, imgs: list[bytes] = None) -> str:
    content = [{"type": "text", "text": prompt}] + ([{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(im).decode()}"}} for im in imgs] if imgs else [])
    msgs = [{"role": "system", "content": PROMPTS[mode[uid]]}] + history[uid] + [{"role": "user", "content": content}]
    hdr = {"Authorization": f"Bearer {SF_TOKEN}", "Content-Type": "application/json"}
    slug, _, has_vision = MODELS[model_idx[uid]]

    if slug == "auto" or (imgs and not has_vision):
        pool = [m[0] for m in MODELS[1:] if (not imgs or m[2])]
        candidates = [s for s in pool if s in working_models] or pool if working_models else pool
    else:
        candidates = [slug]

    last_err = ""
    async with aiohttp.ClientSession() as s:
        for cand in candidates:
            async with s.post(API_URL, headers=hdr, json={"model": cand, "messages": msgs, "temperature": 0.1}) as r:
                data = await r.json()
                if r.status == 200 and "choices" in data:
                    ans = data["choices"][0]["message"]["content"]
                    history[uid] = (history[uid] + [{"role": "user", "content": prompt}, {"role": "assistant", "content": ans}])[-6:]
                    return ans
                last_err = f"({r.status}): {data.get('message', data)}"
    return f"⚠️ Ошибка {last_err}"

@dp.message(CommandStart())
async def start(m: Message):
    history[m.from_user.id].clear()
    await m.answer("Привет! Отправь текст, фото (можно альбомом) или PDF.", reply_markup=main_menu(m.from_user.id))

@dp.message(F.text.in_({"⚡ Краткий ответ", "📖 Подробный разбор"}))
async def toggle_mode(m: Message):
    uid = m.from_user.id; mode[uid] = "short" if mode[uid] == "full" else "full"
    await m.answer(f"Режим: <b>{'⚡ Краткий ответ' if mode[uid] == 'short' else '📖 Подробный разбор'}</b>", parse_mode="HTML", reply_markup=main_menu(uid))

@dp.message(F.text.startswith("🧠 "))
async def open_models(m: Message):
    await m.answer("Выбери нейросеть или запусти авто-проверку:", reply_markup=models_kb())

@dp.callback_query(F.data == "health_test")
async def run_health_test(cb: CallbackQuery):
    await cb.answer("Проверяю 10 моделей..."); w = await cb.message.answer("🩺 Тестирую все модели на вашем ключе, сек...")
    hdr = {"Authorization": f"Bearer {SF_TOKEN}", "Content-Type": "application/json"}; working_models.clear()
    async def check_one(s, slug, label):
        try:
            async with s.post(API_URL, headers=hdr, json={"model": slug, "messages": [{"role": "user", "content": "1+1="}], "max_tokens": 5}, timeout=12) as r:
                if r.status == 200: working_models.add(slug); return f"✅ {label}"
                return f"❌ {label} (ошибка {r.status})"
        except Exception: return f"❌ {label} (таймаут)"
    async with aiohttp.ClientSession() as s: results = await asyncio.gather(*(check_one(s, m[0], m[1]) for m in MODELS[1:]))
    await w.edit_text("<b>Результат проверки:</b>\n\n" + "\n".join(results) + "\n\n<i>⚡ Авто-выбор теперь использует только ✅!</i>", parse_mode="HTML")

@dp.callback_query(F.data.startswith("set_m:"))
async def set_model(cb: CallbackQuery):
    uid = cb.from_user.id; model_idx[uid] = int(cb.data.split(":")[1])
    await cb.answer("Модель выбрана!"); await cb.message.delete()
    await cb.message.answer(f"Активна модель: <b>{MODELS[model_idx[uid]][1]}</b>", parse_mode="HTML", reply_markup=main_menu(uid))

@dp.callback_query(F.data == "set_auto")
async def cb_set_auto(cb: CallbackQuery):
    uid = cb.from_user.id; model_idx[uid] = 0; await cb.answer("Авто-выбор включён!")
    await cb.message.answer("⚡ Включён <b>Авто-выбор</b>.", parse_mode="HTML", reply_markup=main_menu(uid))

@dp.message(F.text == "🧹 Новый чат")
async def clear(m: Message):
    history[m.from_user.id].clear(); await m.answer("🧹 Память очищена!", reply_markup=main_menu(m.from_user.id))

@dp.callback_query(F.data == "retry")
async def cb_retry(cb: CallbackQuery):
    uid = cb.from_user.id
    if uid not in last_req: return await cb.answer("Нет задачи для повтора", show_alert=True)
    await cb.answer("Перерешиваю...")
    if history[uid] and history[uid][-1]["role"] == "assistant": history[uid] = history[uid][:-2]
    await process_media(cb.message, uid, *last_req[uid])

async def process_media(m: Message, uid: int, prompt: str, imgs: list[bytes] = None):
    last_req[uid] = (prompt, imgs); w = await m.answer("Сек...")
    try: ans = await ask_ai(uid, prompt, imgs); await w.delete(); await send_reply(m, ans)
    except Exception as e: await w.edit_text(f"❌ Ошибка: {e}")

@dp.message(F.photo)
async def on_photo(m: Message):
    uid = m.from_user.id
    if m.media_group_id:
        albums[m.media_group_id].append(m)
        if len(albums[m.media_group_id]) > 1: return
        await asyncio.sleep(1.5); msgs = sorted(albums.pop(m.media_group_id), key=lambda x: x.message_id)
        imgs, pr = [], next((x.caption for x in msgs if x.caption), "Реши все задания со всех страниц по порядку.")
        for x in msgs: b = BytesIO(); await bot.download(x.photo[-1], destination=b); imgs.append(b.getvalue())
        return await process_media(m, uid, pr, imgs)
    b = BytesIO(); await bot.download(m.photo[-1], destination=b)
    await process_media(m, uid, m.caption or "Внимательно прочитай и реши задания на фото.", [b.getvalue()])

@dp.message(F.document)
async def on_doc(m: Message):
    uid, mime, name = m.from_user.id, m.document.mime_type or "", (m.document.file_name or "").lower()
    b = BytesIO(); await bot.download(m.document, destination=b)
    if mime.startswith("image/"): await process_media(m, uid, m.caption or "Внимательно прочитай и реши задания на фото.", [b.getvalue()])
    elif mime == "application/pdf" or name.endswith(".pdf"):
        txt = "\n".join(p.extract_text() or "" for p in PdfReader(b).pages).strip()
        if not txt: return await m.answer("⚠️ Это скан без текста. Пришли его как фото!")
        await process_media(m, uid, f"{m.caption or 'Реши задания из PDF:'}\n\n{txt[:12000]}")

@dp.message(F.text)
async def on_text(m: Message):
    await process_media(m, m.from_user.id, m.text)

async def main():
    app = web.Application(); app.router.add_get("/", lambda r: web.Response(text="Bot is running!"))
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", 8080))).start()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
