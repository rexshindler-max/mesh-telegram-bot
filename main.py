import os
import asyncio
import sqlite3
from datetime import date, timedelta

from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton
from cryptography.fernet import Fernet
from mosdiary import MOSDiaryClient

BOT_TOKEN = os.environ["BOT_TOKEN"]
USER_ID = int(os.environ["ALLOWED_USER_ID"])
FERNET_KEY = os.environ["FERNET_KEY"]

cipher = Fernet(FERNET_KEY)
dp = Dispatcher()
auth_task = None

db = sqlite3.connect("mesh.db")
db.execute("""
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    access TEXT,
    refresh TEXT
)
""")
db.commit()


def allowed(message):
    return message.from_user.id == USER_ID


def save_tokens(access, refresh):
    db.execute(
        "DELETE FROM sessions"
    )
    db.execute(
        "INSERT INTO sessions (access, refresh) VALUES (?, ?)",
        (
            cipher.encrypt(access.encode()).decode(),
            cipher.encrypt(refresh.encode()).decode()
        )
    )
    db.commit()


def load_tokens():
    row = db.execute(
        "SELECT access, refresh FROM sessions LIMIT 1"
    ).fetchone()

    if not row:
        return None

    return (
        cipher.decrypt(row[0].encode()).decode(),
        cipher.decrypt(row[1].encode()).decode()
    )


def keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Мои оценки", callback_data="marks")],
        [InlineKeyboardButton(text="📅 Расписание", callback_data="schedule")],
        [InlineKeyboardButton(text="📚 Домашние задания", callback_data="homework")],
        [InlineKeyboardButton(text="🔐 Подключить МЭШ", callback_data="connect")]
    ])


@dp.message(Command("start"))
async def start(message: Message):
    if not allowed(message):
        return

    await message.answer(
        "👋 Привет! Это твой личный помощник МЭШ.\n\n"
        "Здесь ты сможешь смотреть оценки, расписание "
        "и домашние задания.",
        reply_markup=keyboard()
    )


async def connect_mesh(message):
    await message.answer("🔄 Создаю защищённое подключение к МЭШ...")

    try:
        async with MOSDiaryClient() as diary:
            login_url, expires = await diary.start_qr_login()

            await message.answer(
                "🔐 Для подключения открой ссылку и подтверди вход через Mos ID:\n\n"
                f"{login_url}\n\n"
                "После подтверждения бот автоматически продолжит настройку."
            )

            access, refresh = await diary.wait_qr_login(expires)
            save_tokens(access, refresh)

            await message.answer(
                "✅ МЭШ успешно подключён!",
                reply_markup=keyboard()
            )

    except Exception as error:
        print("Ошибка авторизации:", type(error).__name__)
        await message.answer(
            "❌ Не удалось подключиться. Попробуй ещё раз командой /connect."
        )


@dp.message(Command("connect"))
async def connect_command(message: Message):
    global auth_task

    if not allowed(message):
        return

    if auth_task and not auth_task.done():
        await message.answer("⏳ Подключение уже выполняется.")
        return

    auth_task = asyncio.create_task(connect_mesh(message))


async def get_diary():
    tokens = load_tokens()

    if not tokens:
        return None

    return MOSDiaryClient(
        aupd_token=tokens[0],
        aupd_refresh_token=tokens[1]
    )


@dp.callback_query(lambda c: c.data == "connect")
async def connect_button(callback):
    await callback.answer()

    if callback.from_user.id != USER_ID:
        return

    if auth_task and not auth_task.done():
        await callback.message.answer("⏳ Подключение уже выполняется.")
        return

    global auth_task
    auth_task = asyncio.create_task(connect_mesh(callback.message))


@dp.callback_query(lambda c: c.data in ["marks", "schedule", "homework"])
async def data_buttons(callback):
    await callback.answer()

    if callback.from_user.id != USER_ID:
        return

    diary = await get_diary()

    if not diary:
        await callback.message.answer(
            "Сначала подключи МЭШ командой /connect."
        )
        return

    today = date.today()

    try:
        async with diary:
            if callback.data == "marks":
                items = await diary.get_date_marks(
                    today - timedelta(days=30), today
                )
                title = "📊 Оценки за последние 30 дней"

            elif callback.data == "schedule":
                items = await diary.get_schedule_events(
                    today, today + timedelta(days=7)
                )
                title = "📅 Расписание на неделю"

            else:
                items = await diary.get_homework(
                    today, today + timedelta(days=7)
                )
                title = "📚 Домашние задания"

            lines = [title, ""]

            for item in items[:30]:
                data = item.model_dump(mode="json")
                lines.append(str(data)[:500])

            if not items:
                lines.append("Пока ничего не найдено.")

            await callback.message.answer(
                "\n".join(lines)[:4000]
            )

    except Exception as error:
        print("Ошибка МЭШ:", type(error).__name__)
        await callback.message.answer(
            "❌ Ошибка получения данных. Возможно, требуется переподключение."
        )


async def main():
    bot = Bot(token=BOT_TOKEN)

    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
