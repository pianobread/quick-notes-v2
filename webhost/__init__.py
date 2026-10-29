"""Client for the web host: a small native process that shows web based editors
(the chemistry editor first) in windows of their own.

No Qt in here. The client talks newline-delimited JSON to the host over its
stdin/stdout; see ``docs/briefs/webhost.md`` for the protocol.
"""
from webhost.client import HostError, WebHostClient, default_command
from webhost.session import EditorResult, EditorSession

__all__ = ["EditorResult", "EditorSession", "HostError", "WebHostClient", "default_command"]
