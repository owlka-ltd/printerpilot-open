"""A photo or a file from the customer's PHONE, put in front of the assistant.

WHY THE UPLOAD IS CHUNKED BASE64 JSON, AND NOT MULTIPART. The hub's other upload routes (`ask_add_photo`, the model
import) take multipart, and they only work on the home network: a request through the relay is ONE sealed JSON body, so
multipart has nowhere to live. The relay already moves bytes as base64 inside JSON (camera frames, CAD exports,
snapshots), so that is the shape used here, and it is the SAME route on both transports -- one code path to get right,
not a direct one and a relay one that drift apart.

WHY CHUNKED. The relay closes the socket on any frame over 1 MiB (`relay_client.RELAY_MAX_FRAME_BYTES`) and sealing plus
base64 makes a body about 1.33 x 1.33 times its raw size. A phone photo is several MB, so it cannot go in one request.
`CHUNK_BYTES` raw bytes is ~512 KB of JSON and ~700 KB sealed: inside the frame with room to spare.

THE STEPS (all under /v1/chat/threads/{id}/attachments):
  POST            {name, size_bytes}          -> {attachment_id, chunk_bytes, ...}   refuses an over-size file HERE, before
                                                 a byte is sent
  POST /{aid}/chunks   {index, data_b64}      -> {received_bytes}                    in order; a repeat of the last one is a no-op
  POST /{aid}/complete                        -> {attachment_id, name, kind, size_bytes}

WHERE IT LIVES. Under the hub's own data folder, one folder per conversation, deleted with the conversation. It is never
inside a folder the file browser can list, never sent anywhere on upload, and only goes to the customer's chosen AI when
the assistant LOOKS at it to answer them (`look_at_attachment`). The file NAME is different: it rides on the customer's turn and
reaches the AI with the question whether or not the file is opened. `ATTACHMENT_PROMISE` says both, and no more.

WHAT THE ASSISTANT CAN READ. Pictures (JPEG, PNG, GIF, WebP) through the AI's vision, and plain text. Anything else is
refused at `complete` with a sentence saying so; a stored file nobody can read is not a feature.

THREAT MODEL: accidents (a huge file, a full disk, a retried request), not a hostile phone. The phone is already
paired and authenticated to reach any route here.
"""
from __future__ import annotations

from pathlib import Path

from claude_tab.attachments import *  # noqa: F401,F403  (the store is the shared tab engine's, claude_tab/attachments.py)
from claude_tab.attachments import (CHUNK_BYTES, MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS_PER_THREAD,  # noqa: F401
                                    MAX_TEXT_BYTES, MAX_VIDEO_BYTES, MB, AttachmentError, limit_words, sniff,
                                    too_big_words)
from claude_tab.attachments import AttachmentStore as _TabStore

from .. import paths

ATTACHMENT_PROMISE = ("Your photo or file stays on this Mac. Its name is sent with your question to the AI you set up on "
                      "this hub; the photo or file itself is only sent when the assistant looks at it to answer you. "
                      "Nothing goes anywhere else.")


def root() -> Path:
    return paths.data_dir() / "chat_attachments"


class AttachmentStore(_TabStore):
    """PrinterPilot's store: the hub's data folder unless a test passes one."""

    promise = ATTACHMENT_PROMISE

    def default_root(self) -> Path:
        return root()
