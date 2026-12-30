"""`look_at_attachment`: the assistant's way to see a photo or file the customer sent from their phone.

READ ONLY. It reaches nothing but the attachment folder of THIS conversation (the thread id comes from the hub, not
from the model), and the model names an attachment by the id the hub put on the customer's turn. A picture is shown to
the customer's chosen AI through its vision; a model that cannot see says so in words rather than guessing from the
file name. Text is returned as text. See `attachments.py` for what is stored and what the customer is promised.
"""
from __future__ import annotations

from ..llm.errors import LLMError
from .attachments import MAX_TEXT_BYTES, AttachmentError
from .tools import ChatTool, ChatToolContext, ChatToolResult, register

MAX_LOOK_BYTES = 20 * 1024 * 1024      # a picture bigger than this is not read whole here: the agent opens it by path

DEFAULT_QUESTION = ("Describe what is in this picture of a 3D print, a printer or a model. Say what looks wrong, if "
                    "anything, and what you cannot tell from the picture.")


async def _look(ctx: ChatToolContext, args: dict) -> ChatToolResult:
    if ctx.attachments is None or not ctx.thread_id:
        return ChatToolResult(False, "This hub cannot open attachments from the phone.")
    aid = args.get("attachment_id")
    try:
        # The KIND first: anything but a picture or text (a video, a PDF, a 3D model, a zip: up to gigabytes
        # 2026) is never read into memory here. The agent is told where it is and how to open it with its own tools.
        described = ctx.attachments.describe(ctx.thread_id, aid)
        kind = described.get("kind")
        if kind not in ("image", "text") or (kind == "image" and described.get("size_bytes", 0) > MAX_LOOK_BYTES):
            f = ctx.attachments.agent_file(ctx.thread_id, aid)
            return ChatToolResult(True, f"{f['name']} is on this Mac at {f['path']}. {f['how_to_open']}",
                                  {"name": f["name"], "kind": f["kind"], "path": f["path"], "how_to_open": f["how_to_open"]})
        info, raw = ctx.attachments.read_bytes(ctx.thread_id, aid, limit=MAX_TEXT_BYTES + 1 if kind == "text" else None)
    except AttachmentError as e:
        return ChatToolResult(False, e.reason + (f" {e.fix}" if e.fix else ""))
    if info["kind"] == "text":
        truncated = len(raw) > MAX_TEXT_BYTES
        return ChatToolResult(True, f"Read {info['name']}" + (" (first part only)." if truncated else "."),
                              {"name": info["name"], "truncated": truncated,
                               "text": raw[:MAX_TEXT_BYTES].decode("utf-8", "replace")})
    q = args.get("question")
    prompt = q.strip() if isinstance(q, str) and q.strip() else DEFAULT_QUESTION
    if ctx.provider is None or not hasattr(ctx.provider, "describe_image"):
        return ChatToolResult(False, "The AI in use cannot look at pictures, so I cannot see the photo.")
    try:
        ctx.provider.capabilities.requires(_vision())
        seen = await ctx.provider.describe_image(raw, prompt, system="You inspect photos a customer sent of their "
                                                                      "3D printing. Say only what the picture shows.")
    except LLMError as e:
        return ChatToolResult(False, f"I could not look at the photo: {e.reason}"
                                     + (f" {e.fix}" if getattr(e, "fix", "") else ""))
    return ChatToolResult(True, f"Looked at {info['name']}.", {"name": info["name"], "what_the_picture_shows": seen})


def _vision():
    from ..llm.capabilities import Capability
    return Capability.VISION


TOOL = ChatTool(
    "look_at_attachment",
    "Look at the photo or file the customer sent from their PHONE (their turn carries attachment_id). A picture is "
    "described by the AI's vision; a text file is returned as text. Pass a question to ask something specific of a "
    "picture. Use this, not read_text_file, for anything that has an attachment_id.",
    {"type": "object", "properties": {"attachment_id": {"type": "string"}, "question": {"type": "string"}},
     "required": ["attachment_id"]},
    _look)
register(TOOL)
