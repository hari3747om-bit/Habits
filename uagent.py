#!/usr/bin/env python3
"""uagent.py - the habit coach as an ASI:One-compatible uAgent (Agentverse mailbox).

Same brain as the CLI (agent.py); this file only speaks the Fetch.ai chat protocol.
Each sender's address is their user id, so every person gets their own habits and coach.

Run:
    pip install -r requirements.txt
    cp .env.example .env     # fill AGENT_SEED, NEBIUS_API_KEY
    python uagent.py
Then open the Inspector link printed in the log, click Connect -> Mailbox.
"""

import asyncio
import os
from datetime import datetime, timezone
from uuid import uuid4

from dotenv import load_dotenv
from uagents import Agent, Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    TextContent,
    chat_protocol_spec,
)

load_dotenv()

import agent as coach  # after load_dotenv so NEBIUS_* are visible

agent = Agent(
    name="habit-coach",
    seed=os.getenv("AGENT_SEED", "change-me-to-a-long-random-phrase"),
    port=int(os.getenv("PORT", "8001")),
    mailbox=True,                # reachable through Agentverse without a public IP
    publish_agent_details=True,  # discoverable
)

chat = Protocol(spec=chat_protocol_spec)


def text_of(msg: ChatMessage) -> str:
    return " ".join(c.text for c in msg.content if isinstance(c, TextContent)).strip()


def text_reply(text: str) -> ChatMessage:
    return ChatMessage(
        timestamp=datetime.now(timezone.utc),
        msg_id=uuid4(),
        content=[TextContent(type="text", text=text)],
    )


@chat.on_message(ChatMessage)
async def on_message(ctx: Context, sender: str, msg: ChatMessage):
    # Acknowledge first, as the chat protocol expects.
    await ctx.send(sender, ChatAcknowledgement(
        timestamp=datetime.now(timezone.utc), acknowledged_msg_id=msg.msg_id))

    message = text_of(msg)
    if not message:
        return
    ctx.logger.info(f"{sender[:16]}...: {message}")

    # The LLM call blocks, so keep it off the event loop.
    answer = await asyncio.to_thread(coach.reply, sender, message)
    await ctx.send(sender, text_reply(answer))


@chat.on_message(ChatAcknowledgement)
async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    pass  # nothing to do for read receipts


# publish_manifest=True advertises the chat protocol so ASI:One can route to us.
agent.include(chat, publish_manifest=True)

if __name__ == "__main__":
    agent.run()
