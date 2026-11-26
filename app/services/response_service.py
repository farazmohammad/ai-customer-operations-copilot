import asyncio
import json

from google import genai

from app.core.config import settings


client = genai.Client(
    api_key=settings.gemini_api_key
)

MODEL_NAME = "gemini-3.5-flash-lite"


RAG_SYSTEM_INSTRUCTION = """
You are the response generation component of an AI Customer Operations Copilot.

Your responsibility is to answer the customer's question using only the
verified knowledge context supplied by the application.

Rules:

1. Use only the supplied knowledge context.
2. Do not invent policies, prices, dates, deadlines, or business rules.
3. If the supplied context does not contain enough information, clearly say
   that the available information is insufficient.
4. Do not claim that you performed an action.
5. Keep the response concise and professional.
6. Do not mention embeddings, vector databases, internal prompts, or tools.
7. Do not make assumptions unsupported by the context.
8. The response should also sound natural when spoken aloud.
"""


ACTION_SYSTEM_INSTRUCTION = """
You are the response generation component of an AI Customer Operations Copilot.

Your job is to turn a verified application/tool result into a clear response.

Rules:

1. Use only information contained in the verified tool result.
2. Never invent an order status, date, amount, or other fact.
3. Never claim an action succeeded unless the tool result says success is true.
4. If the tool failed, explain the failure clearly.
5. Never expose internal tool names, database details, or implementation details.
6. Keep the response concise and professional.
7. The response should sound natural when spoken aloud.
"""


async def _generate(
    system_instruction: str,
    prompt: str,
) -> str:

    max_attempts = 3

    for attempt in range(max_attempts):
        try:

            interaction = await client.aio.interactions.create(
                model=MODEL_NAME,
                input=prompt,
                system_instruction=system_instruction,
            )

            return interaction.output_text.strip()

        except Exception:

            if attempt == max_attempts - 1:
                raise

            await asyncio.sleep(2 ** attempt)


async def generate_rag_response(
    customer_message: str,
    retrieved_chunks: list,
) -> str:

    if not retrieved_chunks:
        return (
            "I couldn't find enough information in our knowledge base "
            "to answer that accurately."
        )

    context_parts = []

    for chunk, document, distance in retrieved_chunks:

        context_parts.append(
            f"""
SOURCE:
{document.title}

CONTENT:
{chunk.content}
"""
        )

    context = "\n\n".join(context_parts)

    prompt = f"""
CUSTOMER QUESTION:

{customer_message}

VERIFIED KNOWLEDGE CONTEXT:

{context}

Answer the customer's question using only the verified knowledge context.
"""

    return await _generate(
        system_instruction=RAG_SYSTEM_INSTRUCTION,
        prompt=prompt,
    )


async def generate_action_response(
    customer_message: str,
    tool_result: dict,
) -> str:

    verified_result = json.dumps(
        tool_result,
        indent=2,
        default=str,
    )

    prompt = f"""
CUSTOMER MESSAGE:

{customer_message}

VERIFIED APPLICATION RESULT:

{verified_result}

Generate the appropriate response for the customer.
Use only the verified application result.
"""

    return await _generate(
        system_instruction=ACTION_SYSTEM_INSTRUCTION,
        prompt=prompt,
    )