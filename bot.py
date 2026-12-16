import asyncio
import html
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

# ======================= ГОЛДА: ЦЕНЫ =======================
# Цена продажи, сом
GOLD_PRICES = {
    100: 130,
    200: 250,
    300: 370,
    500: 600,
}

# Твоя закупка, сом (нужна только чтобы показывать тебе прибыль в заявке)
GOLD_COSTS = {
    100: 112,
    200: 211,
    300: 322,
    500: 550,
}

# ======================= ЗВЁЗДЫ TELEGRAM: ЦЕНЫ =======================
# Цена продажи, сом (80 сом за каждые 50 звёзд, то есть 1.6 сом за звезду)
STARS_PRICES = {
    50: 80,
    75: 120,
    100: 160,
    150: 240,
    200: 320,
    250: 400,
    350: 560,
    500: 800,
}

# Твоя закупка, сом (1.46 сом за звезду, считается от 50 звёзд = 73 сом)
STARS_COSTS = {
    50: 73,
    75: 109.5,
    100: 146,
    150: 219,
    200: 292,
    250: 365,
    350: 511,
    500: 730,
}

COSTS_BY_METHOD = {
    "gold": GOLD_COSTS,
    "stars": STARS_COSTS,
}

METHOD_LABELS = {
    "username": "Username",
    "gift": "Гифт-код",
    "gold": "Голда",
    "stars": "Telegram Stars",
}

CONFIRM_TEXT = {
    "gold": "Голда будет выдана",
    "stars": "Звёзды будут отправлены",
}

DONE_TEXT = {
    "gold": "Голда выдана",
    "stars": "Звёзды отправлены",
}

FIELD_LABELS = {
    "gold": "ID игрока",
    "stars": "Telegram username",
}


ROBLOX_WARNING = (
    "⚠️ <b>Важно!</b> Пополнение по username <b>не работает</b> на аккаунтах "
    "<b>Roblox Kids</b> (детский, 5–8 лет) и <b>Roblox Select</b> (9–15 лет). "
    "Подходит только обычный аккаунт Roblox (16+).\n"
    "Если в приложении у аккаунта особый цветной фон, это Kids или Select. "
    "Не уверены в типе аккаунта — сначала напишите в поддержку, потом оплачивайте."
)


def get_prices(method: str) -> dict:
    if method == "username":
        return config.USERNAME_PRICES
    if method == "gift":
        return config.GIFT_PRICES
    if method == "stars":
        return STARS_PRICES
    return GOLD_PRICES


def unit(method: str) -> str:
    return {"gold": "голды", "stars": "звёзд"}.get(method, "Robux")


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
    kb.button(text="💎 Робуксы", callback_data="cat_robux")
    kb.button(text="🪙 Голда по ID", callback_data="method_gold")
    kb.button(text="⭐ Telegram Stars", callback_data="method_stars")
    kb.button(text="📦 Мои заказы", callback_data="my_orders")
    kb.button(text="🆘 Поддержка", callback_data="support")
    kb.adjust(1)
    return kb.as_markup()


def robux_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🎮 Пополнить по Username", callback_data="method_username")
    kb.button(text="🎁 Пополнить по гифт-коду", callback_data="method_gift")
    kb.button(text="⬅️ Назад", callback_data="back_main")
    kb.adjust(1)
    return kb.as_markup()


def price_kb(method: str) -> InlineKeyboardMarkup:
    prices = get_prices(method)
    kb = InlineKeyboardBuilder()
    for amount, price in prices.items():
        kb.button(text=f"{amount} {unit(method)} — {price} сом", callback_data=f"buy_{method}_{amount}")
    back = "cat_robux" if method in ("username", "gift") else "back_main"
    kb.button(text="⬅️ Назад", callback_data=back)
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
        "Robux 💎, голда по ID 🪙 и Telegram Stars ⭐\n"
        "Выберите, что хотите купить 👇",
        reply_markup=main_menu_kb(),
    )


@router.callback_query(F.data == "back_main")
async def cb_back_main(call: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await call.message.edit_text(
        f"👋 <b>{config.SHOP_NAME}</b>\n\nВыберите, что хотите купить 👇",
        reply_markup=main_menu_kb(),
    )
    await call.answer()


@router.callback_query(F.data == "method_username")
async def cb_method_username(call: CallbackQuery) -> None:
    await call.message.edit_text(
        "🎮 <b>Пополнение по Roblox Username</b>\n\n"
        "Robux зачисляются напрямую на ваш аккаунт Roblox.\n\n"
        f"{ROBLOX_WARNING}\n\n"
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


@router.callback_query(F.data == "method_gold")
async def cb_method_gold(call: CallbackQuery) -> None:
    await call.message.edit_text(
        "🪙 <b>Пополнение голды по ID</b>\n\n"
        "Голда зачисляется напрямую на ваш ID игрока.\n"
        "Выберите количество 👇",
        reply_markup=price_kb("gold"),
    )
    await call.answer()


@router.callback_query(F.data == "cat_robux")
async def cb_cat_robux(call: CallbackQuery) -> None:
    await call.message.edit_text(
        "💎 <b>Robux</b>\n\nВыберите способ пополнения 👇",
        reply_markup=robux_menu_kb(),
    )
    await call.answer()


@router.callback_query(F.data == "method_stars")
async def cb_method_stars(call: CallbackQuery) -> None:
    await call.message.edit_text(
        "⭐ <b>Telegram Stars</b>\n\n"
        "Звёзды отправляются на ваш Telegram username.\n"
        "Выберите количество 👇",
        reply_markup=price_kb("stars"),
    )
    await call.answer()


# ======================= СОЗДАНИЕ ЗАКАЗА =======================

@router.callback_query(F.data.startswith("buy_"))
async def cb_buy(call: CallbackQuery, state: FSMContext) -> None:
    _, method, amount_str = call.data.split("_")
    amount = int(amount_str)
    prices = get_prices(method)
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
            f"{ROBLOX_WARNING}\n\n"
            "Введите ваш <b>Roblox Username</b> (точно как в игре, без ошибок):",
        )
    elif method == "gold":
        await state.set_state(OrderStates.waiting_username)
        await call.message.answer(
            f"🧾 <b>Заказ {order_number}</b>\n"
            f"Количество: <b>{amount} голды</b>\n"
            f"Сумма к оплате: <b>{price} сом</b>\n\n"
            "Введите ваш <b>игровой ID</b> (точно, без ошибок), на него придёт голда:",
        )
    elif method == "stars":
        await state.set_state(OrderStates.waiting_username)
        await call.message.answer(
            f"🧾 <b>Заказ {order_number}</b>\n"
            f"Количество: <b>{amount} звёзд</b>\n"
            f"Сумма к оплате: <b>{price} сом</b>\n\n"
            "Введите ваш <b>Telegram username</b> (например @username), на него отправим звёзды:",
        )
    else:
        await send_payment_step(call.message, state, order_id, order_number, amount, price, method)

    await call.answer()


@router.message(OrderStates.waiting_username)
async def process_roblox_username(message: Message, state: FSMContext) -> None:
    data = await state.get_data()
    order_id = data["order_id"]
    roblox_name = message.text.strip()
    order = db_get_order(order_id)
    if order["method"] == "stars" and not roblox_name.startswith("@"):
        roblox_name = "@" + roblox_name
    db_set_roblox_username(order_id, roblox_name)

    await message.answer(f"✅ Принято: <b>{html.escape(roblox_name)}</b>")
    await send_payment_step(
        message, state, order_id, order["order_number"], order["amount"], order["price"], order["method"]
    )


async def send_payment_step(target, state: FSMContext, order_id, order_number, amount, price, method) -> None:
    text = (
        f"🧾 <b>Заказ {order_number}</b>\n"
        f"Количество: <b>{amount} {unit(method)}</b>\n"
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

    method_label = METHOD_LABELS.get(order["method"], order["method"])
    caption = (
        f"🆕 <b>Новый чек по заказу {order['order_number']}</b>\n"
        f"Клиент: @{order['username']} (id {order['user_id']})\n"
        f"Способ: {method_label}\n"
    )
    if order["roblox_username"]:
        field = FIELD_LABELS.get(order["method"], "Roblox username")
        caption += f"{field}: <b>{html.escape(order['roblox_username'])}</b>\n"
    caption += f"Сумма: {order['amount']} {unit(order['method'])} — {order['price']} сом"
    costs = COSTS_BY_METHOD.get(order["method"])
    if costs and order["amount"] in costs:
        profit = order["price"] - costs[order["amount"]]
        caption += f"\nТвоя прибыль: {profit:g} сом"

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
    what = CONFIRM_TEXT.get(order["method"], "Робуксы будут зачислены")
    await bot.send_message(
        order["user_id"],
        f"✅ Оплата по заказу <b>{order['order_number']}</b> подтверждена!\n"
        f"{what} в ближайшее время.",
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
    what = DONE_TEXT.get(order["method"], "Робуксы зачислены")
    await bot.send_message(
        order["user_id"],
        f"🎉 Заказ <b>{order['order_number']}</b> выполнен! {what}.\n"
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
            f"{o['order_number']} — {o['amount']} {unit(o['method'])}, {o['price']} сом "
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
