"""Independent matching rules for financial intel filters on Internal Lists."""

from decimal import Decimal
import re


DEAL_TYPES = {"free", "permanent", "loan", "loan_with_option", "na"}
_DEAL_ALIASES = {
    "permanent transfer": "permanent",
    "loan with option": "loan_with_option",
    "free transfer": "free",
    "n/a": "na",
}
_FACTORS = {"": 1, "k": 1000, "m": 1000000}
_FEE_AMOUNT = r"(?:£|gbp)?(\d+(?:\.\d+)?)([km]?)"


def gbp_fee_range(value):
    """Turn clear GBP fee text into an interval; leave foreign/unclear text out."""
    if value is None:
        return None
    raw_text = str(value).strip().lower()
    if raw_text in {"free", "free transfer", "no fee", "nil"}:
        return Decimal(0), Decimal(0)
    text = re.sub(r"[\s,]", "", raw_text).replace("–", "-").replace("—", "-")
    text = re.sub(r"^(?:~|circa|approx\.?)", "", text)
    if match := re.fullmatch(_FEE_AMOUNT + "-" + _FEE_AMOUNT, text):
        first, first_suffix, second, second_suffix = match.groups()
        low = Decimal(first) * _FACTORS[first_suffix or second_suffix]
        high = Decimal(second) * _FACTORS[second_suffix]
        return (low, high) if low <= high else None
    if match := re.fullmatch(r"([<>]?)" + _FEE_AMOUNT + r"(\+?)", text):
        comparison, amount, suffix, plus = match.groups()
        if comparison and plus:
            return None
        amount = Decimal(amount) * _FACTORS[suffix]
        # Amounts entered in the filters are whole pounds. Keep explicit
        # greater-than/less-than boundaries exclusive.
        if comparison == "<":
            return (Decimal(0), amount.next_minus()) if amount > 0 else None
        if comparison == ">":
            return amount.next_plus(), None
        return amount, None if plus else amount
    return None


def _overlaps(interval, minimum, maximum):
    if minimum is None and maximum is None:
        return True
    if interval is None:
        return False
    low, high = interval
    return (maximum is None or low <= maximum) and (minimum is None or high is None or high >= minimum)


def _wage_range(minimum, maximum, legacy):
    low = minimum if minimum is not None else legacy if legacy is not None else maximum
    high = maximum if maximum is not None else legacy if legacy is not None else minimum
    return (low, high) if low is not None and high is not None and 0 <= low <= high else None


def _deal_codes(deal):
    labels = ((part.strip().lower()) for part in (deal or "").split(","))
    return {_DEAL_ALIASES.get(label, label) for label in labels if label}


def intel_matches(
    dated, deal, fee, expected_min, expected_max, expected_legacy, current_min, current_max, current_legacy,
    *, date_from=None, date_to=None, deal_types=(), salary_min=None, salary_max=None, fee_min=None, fee_max=None,
    fee_interval=None,
):
    """Each selected criterion must be supported by this single intel row."""
    if date_from is not None and (dated is None or dated < date_from):
        return False
    if date_to is not None and (dated is None or dated > date_to):
        return False
    if deal_types and not deal_types.intersection(_deal_codes(deal)):
        return False
    if not _overlaps(_wage_range(expected_min, expected_max, expected_legacy), salary_min, salary_max) and not _overlaps(
        _wage_range(current_min, current_max, current_legacy), salary_min, salary_max
    ):
        return False
    if fee_min is None and fee_max is None:
        return True
    return _overlaps(fee_interval if fee_interval is not None else gbp_fee_range(fee), fee_min, fee_max)


def agent_rec_matches(
    dated, deal, fee_text, fee_currency, fee_low, fee_high, fee_amount,
    expected_currency, expected_low, expected_high, expected_amount,
    current_currency, current_low, current_high, current_amount,
    **criteria,
):
    """Apply the same rules to one linked recommendation with GBP amounts only."""
    fee_interval = None
    fee_currency = (fee_currency or "").strip().upper()
    if fee_currency == "GBP":
        fee_interval = _wage_range(fee_low, fee_high, fee_amount)
        if fee_interval is None and any(value is not None for value in (fee_low, fee_high, fee_amount)):
            fee_text = None
    elif fee_currency or any(value is not None for value in (fee_low, fee_high, fee_amount)):
        # No implicit currency conversion or assumption for structured amounts.
        fee_text = None
    if (fee_currency in {"", "GBP"} and fee_interval is None
            and not fee_text and all(value is None for value in (fee_low, fee_high, fee_amount))
            and _deal_codes(deal) == {"free"}):
        fee_interval = (Decimal(0), Decimal(0))
    if not fee_currency and fee_text and not str(fee_text).strip().lower().startswith(("£", "gbp")):
        if str(fee_text).strip().lower() not in {"free", "free transfer", "no fee", "nil"}:
            fee_text = None
    if (expected_currency or "").strip().upper() != "GBP":
        expected_low = expected_high = expected_amount = None
    if (current_currency or "").strip().upper() != "GBP":
        current_low = current_high = current_amount = None
    return intel_matches(
        dated, deal, fee_text, expected_low, expected_high, expected_amount,
        current_low, current_high, current_amount, fee_interval=fee_interval, **criteria,
    )
