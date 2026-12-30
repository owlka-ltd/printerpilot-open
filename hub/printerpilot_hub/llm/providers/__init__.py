from .anthropic import AnthropicProvider
from .base import Provider
from .claude_cli import ClaudeCLIProvider
from .gemini import GeminiProvider
from .openai_compatible import OpenAICompatible

KINDS: dict[str, type[Provider]] = {"openai_compatible": OpenAICompatible, "anthropic": AnthropicProvider,
                                    "gemini": GeminiProvider, "claude_cli": ClaudeCLIProvider}
__all__ = ["Provider", "OpenAICompatible", "AnthropicProvider", "GeminiProvider", "ClaudeCLIProvider",
           "KINDS"]
