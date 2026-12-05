import asyncio
import logging
import sqlite3
from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    Message,
    InlineKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=config.BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher(storage=MemoryStorage())
router = Router()
dp.include_router(router)

DB_PATH = "orders.db"

STATUS_LABELS = {
    "new": "🆕 создан",
    "pending_confirm": "⏳ на проверке",
    "paid": "✅ оплата подтверждена",
    "completed": "🎉 выполнен",
    "rejected": "❌ отклонён",
    "cancelled": "🚫 отменён",
}


# ======================= БАЗА ДАННЫХ =======================

def db_init() -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_number TEXT UNIQUE,
            user_id INTEGER,
            username TEXT,
            method TEXT,
            amount INTEGER,
            price INTEGER,
            roblox_username TEXT,
            status TEXT,
            created_at TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def db_create_order(user_id: int, username: str, method: str, amount: int, price: int):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO orders
           (order_number, user_id, username, method, amount, price,
            roblox_username, status, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        ("", user_id, username, method, amount, price, None, "new",
         datetime.now().strftime("%Y-%m-%d %H:%M")),
    )
    order_id = cur.lastrowid
    order_number = f"#{1000 + order_id}"
    cur.execute("UPDATE orders SET order_number=? WHERE id=?", (order_number, order_id))
    conn.commit()
    conn.close()
    return order_id, order_number


def db_get_order(order_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    conn.close()
    return row


def db_set_status(order_id: int, status: str) -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))
    conn.commit()
    conn.close()


def db_set_roblox_username(order_id: int, name: str) -> None:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE orders SET roblox_username=? WHERE id=?", (name, order_id))
    conn.commit()
    conn.close()


def db_user_orders(user_id: int, limit: int = 10):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    conn.close()
    return rows


# ======================= СОСТОЯНИЯ (FSM) =======================

class OrderStates(StatesGroup):
    waiting_username = State()
    waiting_receipt = State()


class SupportStates(StatesGroup):
    chatting = State()


# ======================= КЛАВИАТУРЫ =======================

def main_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🎮 Пополнить по Username", callback_data="method_username")
    kb.button(text="🎁 Пополнить по гифт-коду", callback_data="method_gift")
    kb.button(text="📦 Мои заказы", callback_data="my_orders")
    kb.button(text="🆘 Поддержка", callback_data="support")
    kb.adjust(1)
    return kb.as_markup()


def price_kb(method: str) -> InlineKeyboardMarkup:
    prices = config.USERNAME_PRICES if method == "username" else config.GIFT_PRICES
    kb = InlineKeyboardBuilder()
    for amount, price in prices.items():
        kb.button(text=f"{amount} Robux — {price} сом", callback_data=f"buy_{method}_{amount}")
    kb.button(text="⬅️ Назад", callback_data="back_main")
    kb.adjust(1)
    return kb.as_markup()


def payment_kb(order_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Я оплатил", callback_data=f"paid_{order_id}")
    kb.button(text="❌ Отменить заказ", callback_data=f"cancel_{order_id}")
    kb.adjust(1)
    return kb.as_markup()


def admin_order_kb(order_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить оплату", callback_data=f"admconf_{order_id}")
    kb.button(text="🎉 Выдано клиенту", callback_data=f"admdone_{order_id}")
    kb.button(text="❌ Отклонить", callback_data=f"admrej_{order_id}")
    kb.adjust(1)
    return kb.as_markup()


# ======================= СТАРТ / МЕНЮ =======================

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        f"👋 Добро пожаловать в <b>{config.SHOP_NAME}</b>!\n\n"
        "Быстрое пополнение Robux 💎\n"
        "Выберите способ пополнения 👇",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "back_main")
async def cb_back_main(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_text(
        f"👋 <b>{config.SHOP_NAME}</b>\n\nВыберите способ пополнения Robux 👇",
        reply_markup=main_menu_kb(),
    )
    await call.answer()


@router.callback_query(F.data == "method_username")
async def cb_method_username(call: CallbackQuery) -> None:
    await call.message.edit_text(
        "🎮 <b>Пополнение по Roblox Username</b>\n\n"
        "Robux зачисляются напрямую на ваш аккаунт Roblox.\n"
        "Выберите количество 👇",
        reply_markup=price_kb("username"),
    )
    await call.answer()


@router.callback_query(F.data == "method_gift")
async def cb_method_gift(call: CallbackQuery) -> None:
    await call.message.edit_text(
        "🎁 <b>Пополнение по гифт-коду</b>\n\n"
        "Вы получите код, который активируете сами на Roblox.\n"
        "Выберите количество 👇",
        reply_markup=price_kb("gift"),
    )
    await call.answer()


# ======================= СОЗДАНИЕ ЗАКАЗА =======================

@router.callback_query(F.data.startswith("buy_"))
async def cb_buy(call: CallbackQuery, state: FSMContext) -> None:
    _, method, amount_str = call.data.split("_")
    amount = int(amount_str)
    prices = config.USERNAME_PRICES if method == "username" else config.GIFT_PRICES
    price = prices[amount]

    order_id, order_number = db_create_order(
        user_id=call.from_user.id,
        username=call.from_user.username or call.from_user.full_name,
        method=method,
        amount=amount,
        price=price,
    )
    await state.update_data(order_id=order_id)

    if method == "username":
        await state.set_state(OrderStates.waiting_username)
        await call.message.answer(
            f"🧾 <b>Заказ {order_number}</b>\n"
            f"Количество: <b>{amount} Robux</b>\n"
            f"Сумма к оплате: <b>{price} сом</b>\n\n"
            "Введите ваш <b>Roblox Username</b> (точно как в игре, без ошибок):",
        )
    else:
        await send_payment_step(call.message, state, order_id, order_number, amount, price)

    await call.answer()


@router.message(OrderStates.waiting_username)
async def process_roblox_username(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    order_id = data["order_id"]
    roblox_name = message.text.strip()
    db_set_roblox_username(order_id, roblox_name)
    order = db_get_order(order_id)

    await message.answer(f"✅ Принято: <b>{roblox_name}</b>")
    await send_payment_step(
        message, state, order_id, order["order_number"], order["amount"], order["price"]
    )


async def send_payment_step(target, state: FSMContext, order_id, order_number, amount, price) -> None:
    text = (
        f"🧾 <b>Заказ {order_number}</b>\n"
        f"Количество: <b>{amount} Robux</b>\n"
        f"К оплате: <b>{price} сом</b>\n\n"
        f"{config.PAYMENT_INFO}"
    )
    await target.answer(text, reply_markup=payment_kb(order_id))
    await state.set_state(OrderStates.waiting_receipt)
    await state.update_data(order_id=order_id)


# ======================= ОПЛАТА / ЧЕК =======================

@router.callback_query(F.data.startswith("paid_"))
async def cb_paid(call: CallbackQuery, state: FSMContext) -> None:
    order_id = int(call.data.split("_")[1])
    await state.set_state(OrderStates.waiting_receipt)
    await state.update_data(order_id=order_id)
    await call.message.answer("📎 Пришлите скриншот перевода (чек) <b>одним фото</b>.")
    await call.answer()


@router.callback_query(F.data.startswith("cancel_"))
async def cb_cancel(call: CallbackQuery, state: FSMContext) -> None:
    order_id = int(call.data.split("_")[1])
    db_set_status(order_id, "cancelled")
    await state.clear()
    await call.message.answer("🚫 Заказ отменён.", reply_markup=main_menu_kb())
    await call.answer()


@router.message(OrderStates.waiting_receipt, F.photo)
async def process_receipt(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    order_id = data["order_id"]
    order = db_get_order(order_id)
    db_set_status(order_id, "pending_confirm")

    method_label = "Username" if order["method"] == "username" else "Гифт-код"
    caption = (
        f"🆕 <b>Новый чек по заказу {order['order_number']}</b>\n"
        f"Клиент: @{order['username']} (id {order['user_id']})\n"
        f"Способ: {method_label}\n"
    )
    if order["roblox_username"]:
        caption += f"Roblox username: <b>{order['roblox_username']}</b>\n"
    caption += f"Сумма: {order['amount']} Robux — {order['price']} сом"

    photo_id = message.photo[-1].file_id
    for admin_id in config.ADMIN_IDS:
        await bot.send_photo(admin_id, photo_id, caption=caption, reply_markup=admin_order_kb(order_id))

    await message.answer(
        f"✅ Чек получен! Заказ <b>{order['order_number']}</b> передан на проверку.\n"
        "Как только оплата подтвердится — вам придёт уведомление здесь же."
    )
    await state.clear()


@router.message(OrderStates.waiting_receipt)
async def receipt_wrong_type(message: Message) -> None:
    await message.answer("📎 Нужен именно скриншот/фото чека, отправьте его как <b>фото</b>.")


# ======================= ДЕЙСТВИЯ АДМИНА =======================

def _is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


@router.callback_query(F.data.startswith("admconf_"))
async def cb_admin_confirm(call: CallbackQuery) -> None:
    if not _is_admin(call.from_user.id):
        return await call.answer("Нет доступа", show_alert=True)
    order_id = int(call.data.split("_")[1])
    order = db_get_order(order_id)
    db_set_status(order_id, "paid")
    await bot.send_message(
        order["user_id"],
        f"✅ Оплата по заказу <b>{order['order_number']}</b> подтверждена!\n"
        "Робуксы будут зачислены в ближайшее время.",
    )
    await call.message.edit_caption(
        caption=(call.message.caption or "") + "\n\n✅ ОПЛАТА ПОДТВЕРЖДЕНА",
        reply_markup=admin_order_kb(order_id),
    )
    await call.answer("Подтверждено")


@router.callback_query(F.data.startswith("admdone_"))
async def cb_admin_done(call: CallbackQuery) -> None:
    if not _is_admin(call.from_user.id):
        return await call.answer("Нет доступа", show_alert=True)
    order_id = int(call.data.split("_")[1])
    order = db_get_order(order_id)
    db_set_status(order_id, "completed")
    await bot.send_message(
        order["user_id"],
        f"🎉 Заказ <b>{order['order_number']}</b> выполнен! Робуксы зачислены.\n"
        "Спасибо за покупку ❤️",
    )
    await call.message.edit_caption(caption=(call.message.caption or "") + "\n\n🎉 ВЫДАНО")
    await call.answer("Отмечено как выполнено")


@router.callback_query(F.data.startswith("admrej_"))
async def cb_admin_reject(call: CallbackQuery) -> None:
    if not _is_admin(call.from_user.id):
        return await call.answer("Нет доступа", show_alert=True)
    order_id = int(call.data.split("_")[1])
    order = db_get_order(order_id)
    db_set_status(order_id, "rejected")
    await bot.send_message(
        order["user_id"],
        f"❌ Оплата по заказу <b>{order['order_number']}</b> не подтверждена.\n"
        f"Напишите в поддержку: @{config.SUPPORT_USERNAME}",
    )
    await call.message.edit_caption(caption=(call.message.caption or "") + "\n\n❌ ОТКЛОНЕНО")
    await call.answer("Отклонено")


# ======================= МОИ ЗАКАЗЫ =======================

@router.callback_query(F.data == "my_orders")
async def cb_my_orders(call: CallbackQuery) -> None:
    rows = db_user_orders(call.from_user.id)
    if not rows:
        await call.message.answer("У вас пока нет заказов.")
    else:
        lines = [
            f"{o['order_number']} — {o['amount']} Robux, {o['price']} сом "
            f"({STATUS_LABELS.get(o['status'], o['status'])})"
            for o in rows
        ]
        await call.message.answer("📦 <b>Ваши последние заказы:</b>\n\n" + "\n".join(lines))
    await call.answer()


# ======================= ПОДДЕРЖКА =======================

@router.callback_query(F.data == "support")
async def cb_support(call: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(SupportStates.chatting)
    await call.message.answer(
        "🆘 <b>Поддержка</b>\n\n"
        "Опишите вашу проблему одним сообщением — мы ответим прямо здесь, в этом чате.\n"
        f"Либо напишите напрямую: @{config.SUPPORT_USERNAME}",
    )
    await call.answer()


@router.message(SupportStates.chatting)
async def process_support_message(message: Message, state: FSMContext) -> None:
    for admin_id in config.ADMIN_IDS:
        await bot.send_message(
            admin_id,
            f"✉️ <b>Сообщение в поддержку</b>\n"
            f"От: @{message.from_user.username} (id {message.from_user.id})\n\n"
            f"{message.text}\n\n"
            f"Ответить командой: <code>/reply_{message.from_user.id} ваш текст</code>",
        )
    await message.answer("✅ Сообщение отправлено в поддержку. Ожидайте ответа здесь же.")
    await state.clear()


@router.message(F.text.startswith("/reply_"))
async def admin_reply(message: Message) -> None:
    if not _is_admin(message.from_user.id):
        return
    try:
        header, text = message.text.split(" ", 1)
        target_user_id = int(header.replace("/reply_", ""))
    except ValueError:
        await message.answer("Формат: /reply_<id> текст_ответа")
        return
    await bot.send_message(target_user_id, f"💬 <b>Ответ от поддержки:</b>\n\n{text}")
    await message.answer("Отправлено ✅")


# ======================= ЗАПАСНОЙ ОБРАБОТЧИК =======================

@router.message()
async def fallback(message: Message) -> None:
    await message.answer("Нажмите /start, чтобы открыть меню 👇")


# ======================= ЗАПУСК =======================

async def main() -> None:
    db_init()
    print("Бот запущен и слушает Telegram...")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
