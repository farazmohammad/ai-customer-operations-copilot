import re
from uuid import UUID

from sqlalchemy import select

from app.database.models.conversation import Conversation
from app.database.models.order import Order


MAX_ORDER_NUMBER = 2147483647


def normalize_uuid(value):

    if not isinstance(value, (str, UUID)):

        return None

    try:

        return UUID(str(value))

    except (ValueError, TypeError, AttributeError):

        return None


def normalize_order_number(value):

    if type(value) not in (str, int):

        return None

    text = str(value).strip()

    if text.startswith("#"):

        text = text[1:].strip()

    if (
        not text.isascii()
        or not text.isdigit()
        or len(text) > 10
    ):

        return None

    number = int(text)

    if not 1 <= number <= MAX_ORDER_NUMBER:

        return None

    return number


def parse_order_reference(value):

    number = normalize_order_number(value)

    if number is not None:

        return "order_number", number

    identifier = normalize_uuid(value)

    if identifier is not None:

        return "uuid", identifier

    return None, None


async def resolve_owned_order(
    db,
    *,
    customer_id,
    order_number=None,
    order_id=None,
):

    customer_uuid = normalize_uuid(customer_id)

    if customer_uuid is None:

        return None

    if order_number is None and order_id is None:

        return None

    statement = select(Order).where(
        Order.customer_id == customer_uuid
    )

    if order_number is not None:

        number = normalize_order_number(order_number)

        if number is None:

            return None

        statement = statement.where(
            Order.order_number == number
        )

    if order_id is not None:

        identifier = normalize_uuid(order_id)

        if identifier is None:

            return None

        statement = statement.where(
            Order.id == identifier
        )

    result = await db.execute(statement)

    return result.scalar_one_or_none()


async def owns_conversation(
    db,
    *,
    conversation_id,
    customer_id,
):

    conversation_uuid = normalize_uuid(
        conversation_id
    )

    customer_uuid = normalize_uuid(
        customer_id
    )

    if conversation_uuid is None or customer_uuid is None:

        return False

    result = await db.execute(
        select(Conversation.id).where(
            Conversation.id == conversation_uuid,
            Conversation.customer_id == customer_uuid,
        )
    )

    return result.scalar_one_or_none() is not None


def public_tool_result(action, result):

    if action != "get_order_status":

        return None

    if not isinstance(result, dict):

        return None

    if result.get("success") is not True:

        return {
            "success": False,
            "message": "Unable to retrieve a matching order.",
        }

    allowed_fields = {
        "order_id",
        "order_number",
        "status",
        "product_name",
        "amount",
        "order_date",
        "expected_delivery",
    }

    output = {"success": True}

    for field in allowed_fields:

        value = result.get(field)

        if value is None or type(value) in (
            str, int, float
        ):

            output[field] = value

    output["message"] = "Order information retrieved."

    return output



def inspect_order_references(message):

    """Inspect all recognized explicit order references."""

    if not isinstance(message, str):

        return {
            "valid": False,
            "order_number": None,
            "order_id": None,
        }

    uuid_pattern = (
        r"\b[0-9a-fA-F]{8}-"
        r"[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{12}\b"
    )

    identifiers = {
        UUID(value)
        for value in re.findall(
            uuid_pattern,
            message,
        )
    }

    # Avoid treating the numeric prefix of a UUID
    # as an independent order number.

    numeric_text = re.sub(
        uuid_pattern,
        " ",
        message,
    )

    number_pattern = (
        r"(?:\border\s+(?:number\s+)?#?\s*"
        r"|\bORD[- ]"
        r"|#)"
        r"([+-]?\d+(?:[.,]\d+)*"
        r"(?:[A-Za-z_][A-Za-z_0-9]*)?)"
    )

    raw_numbers = re.findall(
        number_pattern,
        numeric_text,
        flags=re.IGNORECASE,
    )

    numbers = set()

    for raw in raw_numbers:

        number = normalize_order_number(raw)

        if number is None:

            return {
                "valid": False,
                "order_number": None,
                "order_id": None,
            }

        numbers.add(number)

    # Conservatively recognize abbreviated alternatives
    # such as "order 1001 or 1002".

    if raw_numbers and re.search(
        r"\b(?:or|and)\s*#?\s*[+-]?\d+\b",
        numeric_text,
        flags=re.IGNORECASE,
    ):

        return {
            "valid": False,
            "order_number": None,
            "order_id": None,
        }

    if len(numbers) > 1 or len(identifiers) > 1:

        return {
            "valid": False,
            "order_number": None,
            "order_id": None,
        }

    return {
        "valid": True,
        "order_number": next(
            iter(numbers),
            None,
        ),
        "order_id": next(
            iter(identifiers),
            None,
        ),
    }


def resolve_history_reference(history):

    """Use one unambiguous recent user reference."""

    if not history:

        return None

    for item in reversed(history[-8:]):

        if item.get("role") != "user":

            continue

        content = item.get("content", "")

        reference = inspect_order_references(
            content
        )

        if not reference["valid"]:

            return None

        if (
            reference["order_number"] is not None
            or reference["order_id"] is not None
        ):

            return reference

    return None
