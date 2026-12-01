import os
import asyncio
import sqlite3
from datetime import datetime
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton, BotCommand
from gigachat import GigaChat

# --- НАСТРОЙКИ ---
TG_TOKEN = os.environ.get("TG_TOKEN")
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY")

bot = Bot(token=TG_TOKEN)
dp = Dispatcher()

# Память диалога с ИИ для каждого пользователя
ai_dialogs = {}

# --- БАЗА ДАННЫХ ---
conn = sqlite3.connect("finance.db")
cursor = conn.cursor()
cursor.execute("""
    CREATE TABLE IF NOT EXISTS records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        amount REAL,
        category TEXT,
        date TEXT
    )
""")
conn.commit()

# --- КНОПКИ ---
kb = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📊 За месяц"), KeyboardButton(text="📅 За год")],
        [KeyboardButton(text="🧠 ИИ-совет по тратам")],
        [KeyboardButton(text="🗑 Очистить расходы"), KeyboardButton(text="🗑 Очистить доходы")]
    ],
    resize_keyboard=True
)

def ask_gigachat_messages(messages_list):
    with GigaChat(credentials=OPENROUTER_API_KEY, verify_ssl_certs=False) as giga:
        models = giga.get_models()
        model_name = models.data[0].id_
        response = giga.chat({
            "model": model_name,
            "messages": messages_list,
            "temperature": 0.85
        })
        return response.choices[0].message.content

@dp.message(CommandStart())
async def start(message: Message):
    ai_dialogs.pop(message.from_user.id, None)
    await message.answer(
        "Привет! Я твой финансовый помощник.\n\n"
        "Как записывать:\n"
        "• Расход: -150 шоколадки (или просто -150)\n"
        "• Доход: +5000 подработка (или просто +5000)\n\n"
        "Нажимай кнопки снизу, чтобы увидеть итоги, спросить совет у ИИ (после совета ему можно задавать уточняющие вопросы!) или очистить записи.",
        reply_markup=kb
    )

@dp.message(F.text.in_(["📊 За месяц", "📅 За год"]))
async def show_stats(message: Message):
    period = "%Y-%m" if "месяц" in message.text else "%Y"
    current_date = datetime.now().strftime(period)
    
    cursor.execute(
        "SELECT amount, category FROM records WHERE user_id = ? AND strftime(?, date) = ?",
        (message.from_user.id, period, current_date)
    )
    rows = cursor.fetchall()
    
    if not rows:
        await message.answer("За этот период записей пока нет.")
        return

    income = sum(amount for amount, _ in rows if amount > 0)
    expense = sum(abs(amount) for amount, _ in rows if amount < 0)
    
    cats = {}
    for amount, cat in rows:
        if amount < 0:
            cats[cat] = cats.get(cat, 0) + abs(amount)
            
    sorted_cats = sorted(cats.items(), key=lambda item: item[1], reverse=True)
    cats_text = "\n".join([f"• {c}: {s:.0f} ₽" for c, s in sorted_cats]) or "Нет расходов"

    await message.answer(
        f"📈 Статистика ({message.text.lower()}):\n"
        f"Доходы: +{income:.0f} ₽\n"
        f"Расходы: -{expense:.0f} ₽\n"
        f"Баланс: {income - expense:.0f} ₽\n\n"
        f"Куда ушли деньги:\n{cats_text}"
    )

@dp.message(F.text == "🗑 Очистить расходы")
async def clear_expenses(message: Message):
    cursor.execute("DELETE FROM records WHERE user_id = ? AND amount < 0", (message.from_user.id,))
    deleted = cursor.rowcount
    conn.commit()
    if deleted:
        await message.answer(f"🗑 Готово! Все твои расходы очищены (удалено записей: {deleted}).")
    else:
        await message.answer("У тебя и так нет записанных расходов.")

@dp.message(F.text == "🗑 Очистить доходы")
async def clear_incomes(message: Message):
    cursor.execute("DELETE FROM records WHERE user_id = ? AND amount > 0", (message.from_user.id,))
    deleted = cursor.rowcount
    conn.commit()
    if deleted:
        await message.answer(f"🗑 Готово! Все твои доходы очищены (удалено записей: {deleted}).")
    else:
        await message.answer("У тебя и так нет записанных доходов.")

@dp.message(F.text == "🧠 ИИ-совет по тратам")
async def ai_advice(message: Message):
    current_year = datetime.now().strftime("%Y")
    cursor.execute(
        "SELECT amount, category FROM records WHERE user_id = ? AND strftime('%Y', date) = ? AND amount < 0",
        (message.from_user.id, current_year)
    )
    rows = cursor.fetchall()
    
    if not rows:
        await message.answer("Сначала запиши хотя бы пару расходов, чтобы мне было что анализировать!")
        return

    cats = {}
    for amount, cat in rows:
        cats[cat] = cats.get(cat, 0) + abs(amount)
    summary = ", ".join([f"{c}: {s:.0f} руб." for c, s in cats.items()])

    wait_msg = await message.answer("🤔 Думаю над твоими тратами...")

    prompt = (
        f"Вот мои расходы за год по категориям: {summary}. "
        "Определи самую затратную категорию и посчитай, сколько денег на неё ушло. "
        "Дай живой, нешаблонный и практичный совет на русском языке, как сократить эти импульсивные траты "
        "и на какие конкретные полезные цели, впечатления, хобби или накопления лучше пустить сэкономленные деньги. "
        "Каждый раз предлагай свежие, нестандартные идеи без заезженных фраз. Отвечай коротко и по делу, в 4–5 предложениях."
    )

    history = [{"role": "user", "content": prompt}]

    try:
        answer_text = await asyncio.to_thread(ask_gigachat_messages, history)
        history.append({"role": "assistant", "content": answer_text})
        ai_dialogs[message.from_user.id] = history
        await wait_msg.edit_text(
            f"💡 Совет от GigaChat:\n\n{answer_text}\n\n"
            "💬 _Можешь написать сюда любой уточняющий вопрос по этому совету!_",
            parse_mode="Markdown"
        )
    except Exception as e:
        await wait_msg.edit_text(f"Ошибка GigaChat: {e}")

@dp.message()
async def handle_text(message: Message):
    if not message.text:
        return
    text = message.text.strip()
    parts = text.split(maxsplit=1)
    amount_str = parts[0]

    # Если начинается с + или - -> записываем доход/расход
    if amount_str.startswith("+") or amount_str.startswith("-"):
        category_raw = parts[1] if len(parts) > 1 else "без категории"
        try:
            amount = float(amount_str.replace(",", "."))
            category = category_raw.lower().strip()
            date_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            cursor.execute(
                "INSERT INTO records (user_id, amount, category, date) VALUES (?, ?, ?, ?)",
                (message.from_user.id, amount, category, date_str)
            )
            conn.commit()

            kind = "Доход" if amount > 0 else "Расход"
            await message.answer(f"✅ {kind} записан: {abs(amount):.0f} ₽ ({category})")
        except ValueError:
            await message.answer("Сумма должна быть числом. Пример: -120 кофе или просто -120")
        return

    # Если до этого брали совет ИИ -> отвечаем как продолжение диалога
    user_id = message.from_user.id
    if user_id in ai_dialogs:
        wait_msg = await message.answer("🤔 Думаю над ответом...")
        history = ai_dialogs[user_id]
        history.append({"role": "user", "content": text})
        # Храним последние 10 сообщений, чтобы не перегружать память
        if len(history) > 10:
            history = [history[0]] + history[-9:]
            ai_dialogs[user_id] = history

        try:
            answer_text = await asyncio.to_thread(ask_gigachat_messages, history)
            history.append({"role": "assistant", "content": answer_text})
            await wait_msg.edit_text(f"💡 {answer_text}")
        except Exception as e:
            await wait_msg.edit_text(f"Ошибка GigaChat: {e}")
        return

    # Если диалог с ИИ ещё не открыт и нет знака + или -
    await message.answer(
        "Напиши сумму со знаком + или - (например: -250 шоколадки или просто -250),\n"
        "либо нажми «🧠 ИИ-совет по тратам», чтобы пообщаться с ИИ."
    )

# --- МИНИ-САЙТ ДЛЯ ПИНГА ---
async def handle_ping(request):
    return web.Response(text="Bot is alive!")

async def start_web_server():
    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

async def main():
    await start_web_server()
    await bot.set_my_commands([
        BotCommand(command="start", description="Запустить бота и открыть меню")
    ])
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
