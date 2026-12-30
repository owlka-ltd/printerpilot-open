"""LLM seam. Exactly three operations: propose, explain, judge."""
from .errors import CapabilityMissing, LLMError, NotConfigured, ProviderError
from .seam import explain, judge, propose
from .types import (AllowedSpec, Context, DroppedEdit, JudgeQuestion, Proposal, SettingEdit, Verdict)

__all__ = ["propose", "explain", "judge", "Context", "AllowedSpec", "Proposal", "SettingEdit", "DroppedEdit",
           "JudgeQuestion", "Verdict", "LLMError", "CapabilityMissing", "NotConfigured", "ProviderError"]
