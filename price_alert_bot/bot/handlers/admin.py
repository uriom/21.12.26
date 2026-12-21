"""Admin commands (bot): stats + manual tier grants. Admin list from .env."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.config import Settings
from price_alert_bot.db.models import DetectedDiscount, Payment, Product, Store, User
from price_alert_bot.services.billing import ManualAdminProvider, extended_expiry

router = Router(name="admin")


def _is_admin(settings: Settings, telegram_id: int) -> bool:
    return settings.is_admin(telegram_id)


@router.message(Command("admin"))
async def cmd_admin(message: Message, session: AsyncSession, settings: Settings) -> None:
    assert message.from_user is not None
    if not _is_admin(settings, message.from_user.id):
        await message.answer("⛔ Нет доступа")
        return
    users = await session.scalar(select(func.count()).select_from(User))
    premium = await session.scalar(select(func.count()).select_from(User).where(User.tier == "premium"))
    pro = await session.scalar(select(func.count()).select_from(User).where(User.tier == "pro"))
    products = await session.scalar(select(func.count()).select_from(Product))
    discounts = await session.scalar(select(func.count()).select_from(DetectedDiscount))
    stores = list((await session.scalars(select(Store).order_by(Store.slug))).all())
    store_lines = "\n".join(
        f"{'🟢' if s.is_active else '⚪'} {s.slug} — {s.name} ({s.strategy})" for s in stores
    )
    await message.answer(
        f"🛠 <b>Админ-панель</b>\n\n"
        f"Пользователей: {users} (Premium: {premium}, PRO: {pro})\n"
        f"Товаров: {products}\n"
        f"Найдено реальных скидок: {discounts}\n\n"
        f"<b>Магазины:</b>\n{store_lines}\n\n"
        f"Выдать подписку: <code>/grant &lt;telegram_id&gt; &lt;premium|pro&gt; &lt;days&gt;</code>"
    )


@router.message(Command("grant"), F.text)
async def cmd_grant(message: Message, session: AsyncSession, settings: Settings) -> None:
    assert message.from_user is not None and message.text
    if not _is_admin(settings, message.from_user.id):
        await message.answer("⛔ Нет доступа")
        return
    parts = message.text.split()
    if (
        len(parts) != 4
        or parts[2] not in ("premium", "pro")
        or not parts[1].lstrip("-").isdigit()
        or not parts[3].isdigit()
    ):
        await message.answer("Использование: /grant &lt;telegram_id&gt; &lt;premium|pro&gt; &lt;days&gt;")
        return
    telegram_id, tier, days = int(parts[1]), parts[2], int(parts[3])
    target = await session.scalar(select(User).where(User.telegram_id == telegram_id))
    if target is None:
        await message.answer("Пользователь не найден (должен нажать /start).")
        return
    grant = ManualAdminProvider().grant(target.id, tier, days, external_id=f"admin:{message.from_user.id}")
    target.tier = grant.tier
    target.subscription_expires_at = extended_expiry(target.subscription_expires_at, grant.period_days)
    session.add(
        Payment(
            user_id=target.id,
            provider=grant.provider,
            amount=grant.amount,
            currency="BYN",
            tier=grant.tier,
            period_days=grant.period_days,
            status="paid",
            external_id=grant.external_id,
        )
    )
    await session.commit()
    await message.answer(f"✅ {tier.upper()} выдан пользователю {telegram_id} на {days} дн.")
    # Notify the user if possible
    try:
        await message.bot.send_message(telegram_id, f"🎉 Вам выдана подписка {tier.upper()} на {days} дн.!")  # type: ignore[union-attr]
    except Exception:
        pass
