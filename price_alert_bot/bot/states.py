"""FSM states for multi-step flows."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class AddProduct(StatesGroup):
    waiting_url = State()
    choosing_target = State()
    waiting_custom_price = State()


class CreateSubscription(StatesGroup):
    choosing_stores = State()
    waiting_keywords_include = State()
    waiting_keywords_exclude = State()
    waiting_price_range = State()
    choosing_discount = State()
    choosing_saving = State()
    choosing_flags = State()
    confirming = State()


class AdminGrant(StatesGroup):
    waiting_grant = State()  # <telegram_id> <tier> <days>
