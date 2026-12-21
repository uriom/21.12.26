"""Tariffs: Stars invoices + payment confirmation handlers."""

from __future__ import annotations

import json

from aiogram import F, Router
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from price_alert_bot.bot.callbacks import TierCallback
from price_alert_bot.bot.handlers.common import ensure_user
from price_alert_bot.bot.keyboards import main_menu_kb
from price_alert_bot.config import Settings
from price_alert_bot.db.models import Payment, User
from price_alert_bot.domain.tiers import Tier
from price_alert_bot.services.billing import InvoiceRequest, TelegramStarsProvider, extended_expiry

router = Router(name="tariffs")


@router.callback_query(TierCallback.filter(F.action == "buy"))
async def buy_tier(
    callback: CallbackQuery,
    callback_data: TierCallback,
    session: AsyncSession,
    settings: Settings,
    bot,
) -> None:
    assert callback.from_user is not None
    if callback_data.tier not in (Tier.PREMIUM.value, Tier.PRO.value):
        await callback.answer("Этот тариф бесплатен", show_alert=True)
        return
    user, _ = await ensure_user(session, callback.from_user)
    await session.commit()
    provider = TelegramStarsProvider(secret=settings.payment_webhook_secret)
    invoice = provider.create_invoice(
        InvoiceRequest(user_id=user.id, tier=callback_data.tier, period_days=callback_data.days)
    )
    await bot.send_invoice(
        chat_id=user.telegram_id,
        title=invoice["title"],
        description=invoice["description"],
        payload=invoice["payload"],
        currency="XTR",
        prices=[LabeledPrice(label=p["label"], amount=p["amount"]) for p in invoice["prices"]],
    )
    await callback.answer()


@router.pre_checkout_query()
async def pre_checkout(pre_checkout_query: PreCheckoutQuery) -> None:
    await pre_checkout_query.answer(ok=True)


@router.message(F.successful_payment)
async def successful_payment(message: Message, session: AsyncSession, settings: Settings) -> None:
    payment = message.successful_payment
    if payment is None:
        return
    try:
        payload = json.loads(payment.invoice_payload)
        provider = TelegramStarsProvider(secret=settings.payment_webhook_secret)
        grant = provider.grant_from_payload(
            {
                **payload,
                "external_id": payment.telegram_payment_charge_id,
                "total_amount": payment.total_amount,
            }
        )
    except Exception:
        await message.answer("Не удалось подтвердить оплату, напишите поддержке.")
        return
    user: User | None = await session.get(User, grant.user_id)
    if user is None and message.from_user is not None:
        user = await session.scalar(select(User).where(User.telegram_id == message.from_user.id))
    if user is None:
        await message.answer("Не найден пользователь для оплаты, напишите поддержке.")
        return
    # Idempotency: same Telegram charge must not extend twice.
    existing = await session.scalar(
        select(Payment).where(Payment.external_id == payment.telegram_payment_charge_id)
    )
    if existing is not None:
        await message.answer("Оплата уже учтена ✅", reply_markup=main_menu_kb())
        return
    user.tier = grant.tier
    user.subscription_expires_at = extended_expiry(user.subscription_expires_at, grant.period_days)
    session.add(
        Payment(
            user_id=user.id,
            provider=grant.provider,
            amount=grant.amount,
            currency=grant.currency,
            tier=grant.tier,
            period_days=grant.period_days,
            status="paid",
            external_id=payment.telegram_payment_charge_id,
        )
    )
    await session.commit()
    await message.answer(
        f"🎉 Подписка {grant.tier.upper()} активирована на {grant.period_days} дн.!",
        reply_markup=main_menu_kb(),
    )
