"""TRIAL_AUTO_ACTIVATE_ON_REGISTRATION: a new bot user gets the free trial right after registration."""

import inspect
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.config import settings
from app.database.models import Base, Subscription, User
from app.handlers import start
from tests.fixtures.sqlite_memory import memory_session


@pytest.fixture
def free_trial(monkeypatch):
    monkeypatch.setattr(settings, 'TRIAL_DURATION_DAYS', 3)
    monkeypatch.setattr(settings, 'TRIAL_DISABLED_FOR', 'none')
    monkeypatch.setattr(settings, 'TRIAL_PAYMENT_ENABLED', False)
    monkeypatch.setattr(settings, 'TRIAL_TARIFF_ID', 0)
    monkeypatch.setattr(settings, 'MULTI_TARIFF_ENABLED', False)
    monkeypatch.setattr(start, 'SubscriptionService', lambda: SimpleNamespace(is_configured=False))


class _State:
    """Minimal FSM state: keeps data between update_data and get_data like aiogram does."""

    def __init__(self, data=None):
        self.data = dict(data or {})

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)


def _new_user():
    return User(
        id=42,
        telegram_id=42,
        first_name='Test',
        language='ru',
        status='active',
        auth_type='telegram',
        subscriptions=[],
    )


async def test_setting_on_grants_trial_to_new_user(monkeypatch, free_trial):
    monkeypatch.setattr(settings, 'TRIAL_AUTO_ACTIVATE_ON_REGISTRATION', True)
    async with memory_session(monkeypatch, list(Base.metadata.sorted_tables)) as db:
        user = _new_user()
        db.add(user)
        await db.commit()
        state = _State()

        await start._auto_activate_trial_after_registration(db, state, user, AsyncMock(return_value=None), None)

        subscriptions = (await db.scalars(select(Subscription))).all()
        assert len(subscriptions) == 1
        assert subscriptions[0].is_trial is True
        assert state.data.get('pending_trial') is None


async def test_setting_off_keeps_trial_as_a_button(monkeypatch, free_trial):
    monkeypatch.setattr(settings, 'TRIAL_AUTO_ACTIVATE_ON_REGISTRATION', False)
    async with memory_session(monkeypatch, list(Base.metadata.sorted_tables)) as db:
        user = _new_user()
        db.add(user)
        await db.commit()

        await start._auto_activate_trial_after_registration(db, _State(), user, AsyncMock(return_value=None), None)

        assert (await db.scalars(select(Subscription))).all() == []


async def test_no_trial_on_top_of_campaign_or_gift_subscription(monkeypatch, free_trial):
    monkeypatch.setattr(settings, 'TRIAL_AUTO_ACTIVATE_ON_REGISTRATION', True)
    async with memory_session(monkeypatch, list(Base.metadata.sorted_tables)) as db:
        user = _new_user()
        db.add(user)
        await db.flush()
        now = datetime.now(UTC)
        db.add(
            Subscription(
                user_id=user.id,
                status='active',
                is_trial=False,
                start_date=now,
                end_date=now + timedelta(days=30),
                traffic_limit_gb=0,
                device_limit=1,
            )
        )
        await db.commit()
        await db.refresh(user, ['subscriptions'])

        await start._auto_activate_trial_after_registration(db, _State(), user, AsyncMock(return_value=None), None)

        subscriptions = (await db.scalars(select(Subscription))).all()
        assert len(subscriptions) == 1
        assert subscriptions[0].is_trial is False


@pytest.mark.parametrize('handler', [start.complete_registration_from_callback, start.complete_registration])
def test_both_registration_paths_activate_before_state_clear(handler):
    source = inspect.getsource(handler)
    auto = source.find('_auto_activate_trial_after_registration(')
    gift = source.rfind('_activate_pending_gift_after_registration(')
    clear = source.rfind('await state.clear()')
    assert auto != -1, 'registration path does not auto-activate the trial'
    assert gift < auto < clear, 'trial must come after gift/coupon and before state.clear()'


def test_setting_defaults_off():
    from app.config import Settings

    assert Settings.model_fields['TRIAL_AUTO_ACTIVATE_ON_REGISTRATION'].default is False
