"""Compare current authorized records without guessing monetary values."""

from decimal import Decimal, InvalidOperation
import re


def comparison_direction(text):
    match = re.fullmatch(
        r"\s*which\s+"
        r"(?:(?:of\s+)?(?:these|those|them)"
        r"(?:\s+(?:projects|opportunities))?|one)\s+"
        r"(?:has|have|is)\s+(?:the\s+)?"
        r"(highest|lowest|largest|smallest)\s+budget[s]?[?.!\s]*",
        text, re.I,
    )
    if match:
        return "min" if match.group(1).lower() in {"lowest", "smallest"} else "max"
    return None


def monetary_value(row):
    currency = str(row.get("currency") or "").strip().upper()
    raw = row.get("budget")

    if isinstance(raw, bool) or raw is None:
        return None

    value = str(raw).strip()
    match = re.fullmatch(
        r"(?:(?P<code>[A-Za-z]{3})\s*)?"
        r"(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)"
        r"(?:\s*(?P<suffix>[A-Za-z]{3}))?",
        value,
    )
    if not match:
        return None

    explicit_codes = {
        code.upper() for code in (match.group("code"), match.group("suffix"))
        if code
    }

    if len(explicit_codes) > 1:
        return None

    if explicit_codes:
        recorded = next(iter(explicit_codes))
        if currency and currency != recorded:
            return None
        currency = recorded

    if not re.fullmatch(r"[A-Z]{3}", currency):
        return None

    try:
        amount = Decimal(match.group("amount").replace(",", ""))
    except InvalidOperation:
        return None

    if not amount.is_finite() or amount < 0:
        return None
    return currency, amount


def compare_budgets(rows, source_ids, organization_id, direction):
    wanted = set(map(str, source_ids))
    if not wanted:
        return "Please list the projects you want to compare first.", []

    authorized = {}
    for row in rows:
        identifier = str(row.get("id"))
        if row.get("organization_id") != organization_id or identifier not in wanted:
            return "I could not verify access to the comparison records.", []
        authorized[identifier] = row

    if set(authorized) != wanted:
        return "Some previously listed projects are no longer available for comparison.", []

    parsed = []
    for row in authorized.values():
        amount = monetary_value(row)
        if amount is None:
            return "Some projects have missing or ambiguous budget information, so I cannot determine the result reliably.", []
        parsed.append((amount[0], amount[1], row))

    currencies = {currency for currency, _, _ in parsed}
    if len(currencies) != 1:
        return "The projects use different currencies. I cannot rank them without a supported currency conversion.", []

    extreme = (min if direction == "min" else max)(
        amount for _, amount, _ in parsed
    )
    winners = [row for _, amount, row in parsed if amount == extreme]
    currency = next(iter(currencies))
    label = "lowest" if direction == "min" else "highest"

    heading = (
        f"The {label} recorded budget is **{currency} {extreme:,}**."
        if len(winners) == 1
        else f"There is a tie for the {label} budget: **{currency} {extreme:,}**."
    )
    answer = heading + "\n\n" + "\n".join(
        "- " + str(row.get("title") or "Authorized project")[:200]
        for row in winners
    )
    return answer, winners
