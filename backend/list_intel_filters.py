"""Independent matching rules for financial intel filters on Internal Lists."""

from decimal import Decimal
import re


DEAL_TYPES = {"free", "permanent", "loan", "loan_with_option", "na"}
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


def intel_matches(
    dated, deal, fee, expected_min, expected_max, expected_legacy, current_min, current_max, current_legacy,
    *, date_from=None, date_to=None, deal_types=(), salary_min=None, salary_max=None, fee_min=None, fee_max=None,
):
    """Each selected criterion must be supported by this single intel row."""
    if date_from is not None and (dated is None or dated < date_from):
        return False
    if date_to is not None and (dated is None or dated > date_to):
        return False
    if deal_types and not deal_types.intersection(part.strip().lower() for part in (deal or "").split(",")):
        return False
    if not _overlaps(_wage_range(expected_min, expected_max, expected_legacy), salary_min, salary_max) and not _overlaps(
        _wage_range(current_min, current_max, current_legacy), salary_min, salary_max
    ):
        return False
    return _overlaps(gbp_fee_range(fee) if fee_min is not None or fee_max is not None else None, fee_min, fee_max)
