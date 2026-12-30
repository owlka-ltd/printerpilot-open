"""Full Claude in the app: a conversation with the printer, its config, its logs, its history and its files
within reach.

The public surface is small on purpose:

  ChatService    one per hub; owns the threads and the in-flight jobs (``runner.py``)
  ThreadStore    the persisted conversations (``thread.py``)
  ChatTool       the dataclass another module uses to add a tool
  register       the SEAM: add a tool to every future conversation (``tools.py``)

Read ``runner.py``'s docstring for what the model sees and when, ``printer_tools.py`` for the enumeration of
what is exposed and why each one is safe, and ``facts.py`` for measured-versus-inferred.
"""
from .facts import Finding, Observation, Observer, ground
from .runner import ChatBusy, ChatJob, ChatService
from .thread import Thread, ThreadStore
from .tools import ChatTool, ChatToolContext, ChatToolResult, register
from . import attachment_tool as _attachment_tool  # noqa: F401  (registers `look_at_attachment`)
from . import memory_tool as _memory_tool  # noqa: F401  (registers `remember`, `recall`, `forget`)
from . import start_tool as _start_tool  # noqa: F401  (registers `propose_print_start`)
from . import lineup_tool as _lineup_tool  # noqa: F401  (registers `add_to_queue`, `add_to_list`)
from . import tuning_tool as _tuning_tool  # noqa: F401  (registers `tune_printer` into every conversation)
from . import sites_tool as _sites_tool  # noqa: F401  (registers `search_models`, `find_model_details`, `add_model_to_library`, `list_library`)
from . import slice_tool as _slice_tool  # noqa: F401  (registers `slice_model`, `slice_status`)
from . import upload_tool as _upload_tool  # noqa: F401  (registers `put_file_on_printer`)
from . import cad_tool as _cad_tool  # noqa: F401  (registers `design_part`, `revise_design`, `list_designs`)
from . import folder_tool as _folder_tool  # noqa: F401  (registers the six PrinterPilot-folder file tools)
from . import web_tool as _web_tool  # noqa: F401  (registers `web_research`)

__all__ = ["ChatBusy", "ChatJob", "ChatService", "ChatTool", "ChatToolContext", "ChatToolResult", "Finding",
           "Observation", "Observer", "Thread", "ThreadStore", "ground", "register"]
