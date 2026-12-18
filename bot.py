import asyncio, base64, html, logging, os, re
from collections import defaultdict
from io import BytesIO
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton
from pypdf import PdfReader

BOT_TOKEN, CF_ID, CF_TOKEN = os.getenv("BOT_TOKEN"), os.getenv("CF_ACCOUNT_ID"), os.getenv("CF_TOKEN")
SCOUT, BRAIN = "@cf/meta/llama-4-scout-17b-16e-instruct", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"
MODELS = [
    ("combo", "1. 🏆 Глаза + Мозг 70B", True),
    ("@cf/google/gemma-3-12b-it", "2. Gemma 3 12B Vision", True),
    ("@cf/mistralai/mistral-small-3.1-24b-instruct", "3. Mistral Small 24B", True),
    (SCOUT, "4. Llama 4 Scout Vision", True),
    (BRAIN, "5. Llama 3.3 70B (Текст)", False),
]
BASE_URL = f"{''.join(['https://', 'api.', 'cloudflare.', 'com/', 'client/', 'v4/', 'accounts/'])}{CF_ID}/ai/v1/chat/completions"
PROMPTS = {
    "full": "Ты — внимательный преподаватель. Отвечай на русском. Внимательно разбери каждый вопрос и четко выдели ответ.",
    "short": "Ты — внимательный эксперт. Отвечай на русском. Проверь решение про себя, но напиши только номер и точный ответ."
}

logging.basicConfig(level=logging.INFO)
bot, dp = Bot(token=BOT_TOKEN), Dispatcher()
history, mode, model_idx, albums, last_req = defaultdict(list), defaultdict(lambda: "full"), defaultdict(int), defaultdict(list), {}

def main_menu(uid: int) -> ReplyKeyboardMarkup:
    m_btn = "⚡ Краткий ответ" if mode[uid] == "full" else "📖 Подробный разбор"
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=m_btn), KeyboardButton(text=f"🧠 {MODELS[model_idx[uid]][1]}")], [KeyboardButton(text="🧹 Новый чат")]], resize_keyboard=True)

def answer_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏆 Глаза + Мозг 70B", callback_data="set_combo"), InlineKeyboardButton(text="🔄 Перерешать", callback_data="retry")]])

def to_html(t: str) -> str:
    t = re.sub(r"```(?:\w+)?\n(.*?)```", r"<pre>\1</pre>", html.escape(t), flags=re.DOTALL)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", re.sub(r"`([^`]+)`", r"<code>\1</code>", t))

async def send_reply(msg: Message, text: str):
    chunks = [text[i:i + 3800] for i in range(0, len(text), 3800)] or ["Пустой ответ"]
    for i, c in enumerate(chunks):
        ikb = answer_kb() if i == len(chunks) - 1 else None
        try: await msg.answer(to_html(c), parse_mode="HTML", reply_markup=ikb)
        except Exception: await msg.answer(c, reply_markup=ikb)

async def call_cf(s: aiohttp.ClientSession, slug: str, messages: list) -> tuple[int, str]:
    hdr = {"Authorization": f"Bearer {CF_TOKEN}", "Content-Type": "application/json"}
    async with s.post(BASE_URL, headers=hdr, json={"model": slug, "messages": messages, "temperature": 0.1, "max_tokens": 2048}) as r:
        data = await r.json()
        return (200, data["choices"][0]["message"]["content"]) if (r.status == 200 and "choices" in data) else (r.status, str(data)[:250])

async def ask_ai(uid: int, prompt: str, imgs: list[bytes] = None) -> str:
    slug, _, has_vision = MODELS[model_idx[uid]]
    async with aiohttp.ClientSession() as s:
        if imgs and (slug == "combo" or not has_vision):
            ocr = [{"type": "text", "text": "Перепиши с фото весь текст, условия, формулы и варианты ответов слово в слово, не решая."}] + [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(im).decode()}"}} for im in imgs]
            st, txt = await call_cf(s, SCOUT, [{"role": "user", "content": ocr}])
            if st != 200: return f"⚠️ Ошибка чтения фото ({st}): {txt}"
            prompt = f"{prompt}\n\nТекст с фото:\n{txt}"
            imgs = None
        content = [{"type": "text", "text": prompt}] + ([{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(im).decode()}"}} for im in imgs] if imgs else [])
        msgs = [{"role": "system", "content": PROMPTS[mode[uid]]}] + history[uid] + [{"role": "user", "content": content}]
        target = BRAIN if slug == "combo" else slug
        st, ans = await call_cf(s, target, msgs)
        if st != 200 and target != SCOUT: st, ans = await call_cf(s, SCOUT, msgs)
        if st == 200:
            history[uid] = (history[uid] + [{"role": "user", "content": prompt}, {"role": "assistant", "content": ans}])[-6:]
            return ans
        return f"⚠️ Ошибка ({st}): {ans}"

@dp.message(CommandStart())
async def start(m: Message):
    history[m.from_user.id].clear()
    await m.answer("Привет! Отправь текст, фото (файлом или альбомом) или PDF.", reply_markup=main_menu(m.from_user.id))

@dp.message(F.text.in_({"⚡ Краткий ответ", "📖 Подробный разбор"}))
async def toggle_mode(m: Message):
    uid = m.from_user.id; mode[uid] = "short" if mode[uid] == "full" else "full"
    await m.answer(f"Режим: <b>{'⚡ Краткий ответ' if mode[uid] == 'short' else '📖 Подробный разбор'}</b>", parse_mode="HTML", reply_markup=main_menu(uid))

@dp.message(F.text.startswith("🧠 "))
async def open_models(m: Message):
    rows = [[InlineKeyboardButton(text="🩺 Проверить модели", callback_data="health_test")]] + [[InlineKeyboardButton(text=x[1], callback_data=f"set_m:{i}")] for i, x in enumerate(MODELS)]
    await m.answer("Выбери режим или запусти проверку:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

@dp.callback_query(F.data == "health_test")
async def run_health_test(cb: CallbackQuery):
    await cb.answer("Проверяю..."); w = await cb.message.answer("🩺 Тестирую модели Cloudflare, сек...")
    async def chk(s, slug, lbl):
        try: st, _ = await call_cf(s, slug, [{"role": "user", "content": "1+1="}]); return f"✅ {lbl}" if st == 200 else f"❌ {lbl} ({st})"
        except Exception: return f"❌ {lbl} (таймаут)"
    async with aiohttp.ClientSession() as s: res = await asyncio.gather(*(chk(s, m[0], m[1]) for m in MODELS[1:]))
    await w.edit_text("<b>Результат проверки:</b>\n\n" + "\n".join(res), parse_mode="HTML")

@dp.callback_query(F.data.startswith("set_m:"))
async def set_model(cb: CallbackQuery):
    uid = cb.from_user.id; model_idx[uid] = int(cb.data.split(":")[1]); await cb.answer("Выбрано!"); await cb.message.delete()
    await cb.message.answer(f"Активно: <b>{MODELS[model_idx[uid]][1]}</b>", parse_mode="HTML", reply_markup=main_menu(uid))

@dp.callback_query(F.data == "set_combo")
async def cb_set_combo(cb: CallbackQuery):
    uid = cb.from_user.id; model_idx[uid] = 0; await cb.answer("Включено!")
    await cb.message.answer("🏆 Включена связка <b>Глаза + Мозг 70B</b>.", parse_mode="HTML", reply_markup=main_menu(uid))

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
    last_req[uid] = (prompt, imgs); w = await m.answer("Сек, решаю...")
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
