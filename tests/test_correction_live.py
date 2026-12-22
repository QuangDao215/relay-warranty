"""Opt-in extraction checks. No historical records or expected answers go to the model."""

import asyncio
import os
from dataclasses import replace

import pytest

from relay.agent.correction import interpret
from relay.agent.openai_model import configured_model
from relay.domain.policy import BULLETIN

pytestmark = pytest.mark.skipif(os.getenv("RELAY_LIVE") != "openai", reason="OpenAI disabled")


@pytest.mark.parametrize("text, expected", [
    ("Give X200 printers 24 months from the purchase date if registered before day 30, inclusive.", BULLETIN),
    ("Give X200 printers 24 months from the purchase date if registered before day 30.",
     replace(BULLETIN, registration_days=29)),
    ("Give every X200 printer a 24-month warranty.", replace(BULLETIN, registration_days=None)),
    ("Give every X200 two years.", replace(BULLETIN, registration_days=None)),
    ("Allow all X200 printers two years from purchase regardless of registration.",
     replace(BULLETIN, registration_days=None)),
    ("X200 printers registered within 30 days get 24 months from purchase.", BULLETIN),
    ("Extend X200 coverage to two years from registration if registered within 30 days.",
     replace(BULLETIN, start_from="registration")),
])
def test_live_extraction(text, expected):
    assert asyncio.run(interpret(configured_model(), text)) == expected
