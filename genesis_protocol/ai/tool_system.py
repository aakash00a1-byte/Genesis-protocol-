"""Genesis Protocol - Tool Calling System

AI Agent tools for autonomous operation:
- web_search (Tavily)
- memory_store
- memory_recall
- code_execution
- file_reader
"""

import asyncio
import json
import logging
import os
import subprocess
import re
from typing import Dict, List, Optional, Any, Callable
from dataclasses import dataclass, field
from enum import Enum
from abc import ABC, abstractmethod

from genesis_protocol.utils.logger import get_logger

logger = get_logger("ai.tools")

# How long openhands_start_conversation waits for the first real assistant
# message. Sandbox creation is not a reply: a live probe measured ~28s to
# provision plus ~35s before the first message was readable, so a 30s window
# returned "pending" on every first turn. The wait is bounded on purpose - the
# tool reports "pending" rather than blocking a chat turn indefinitely.
OPENHANDS_FIRST_REPLY_WAIT_S = 60.0


class ToolResult:
    """Result from tool execution."""
    def __init__(self, success: bool, data: Any = None, error: str = None):
        self.success = success
        self.data = data
        self.error = error
    
    def to_dict(self) -> Dict:
        return {"success": self.success, "data": self.data, "error": self.error}


async def search_web(query: str, limit: int = 5) -> ToolResult:
    """Web search: Tavily when configured, else a key-free fallback.

    The one implementation every ``web_search`` entry point uses. The previous
    version of the registry tool asked a language model to "provide 5 concise
    results" (and crashed passing it ``generate``), so callers either got
    invented results or nothing. Never invent a result: if every provider fails
    this returns an error naming each one.
    """
    if not (query or "").strip():
        return ToolResult(False, error="No query provided")

    errors = []

    # Preferred: Tavily, when an API key is configured.
    try:
        from genesis_protocol.integrations.tavily_integration import TavilyClient
        tavily = TavilyClient()
        if tavily.is_configured():
            result = await tavily.search(query)
            if result.get("results"):
                from genesis_protocol.integrations.source_credibility import assess
                labelled = assess(result.get("results", []))
                return ToolResult(True, data={
                    "results": labelled,
                    "answer": result.get("answer", ""),
                    "source": "tavily",
                })
            errors.append(f"tavily: {result.get('error') or 'no results'}")
        else:
            errors.append("tavily: not configured")
    except Exception as e:
        errors.append(f"tavily: {e}")

    # Fallback: key-free providers, so live data still works without a key.
    try:
        from genesis_protocol.integrations.key_free_search import get_key_free_search
        fallback = await get_key_free_search().search(query, max_results=limit)
        if fallback.get("results"):
            from genesis_protocol.integrations.source_credibility import assess
            labelled = assess(fallback["results"])
            return ToolResult(True, data={
                "results": labelled,
                "answer": "",
                "source": fallback.get("source", "key_free"),
            })
        errors.append(f"key_free: {fallback.get('error')}")
    except Exception as e:
        errors.append(f"key_free: {e}")

    return ToolResult(False, error="Web search failed: " + "; ".join(errors))


@dataclass
class Tool:
    """Tool definition."""
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable


class ToolSystem:
    """
    Tool calling system for AI agent.
    
    Provides autonomous tools that the AI can call to perform actions.
    """
    
    def __init__(self):
        """Initialize tool system."""
        self.tools: Dict[str, Tool] = {}
        self.logger = logging.getLogger("ai.tools")
        self._register_tools()
    
    def _register_tools(self):
        """Register all available tools."""
        # Web Search (Tavily)
        self.register_tool(Tool(
            name="web_search",
            description="Search the web for current information. Use when user asks for news, latest info, or facts.",
            parameters={
                "query": {"type": "string", "description": "Search query", "required": True},
                "depth": {"type": "string", "description": "basic or advanced", "default": "basic"}
            },
            handler=self._tool_web_search
        ))
        
        # Weather (exact, key-free)
        self.register_tool(Tool(
            name="get_weather",
            description="Get exact current weather for a place. Use when the user asks about weather, temperature or forecast.",
            parameters={
                "location": {"type": "string", "description": "City or place name", "required": True}
            },
            handler=self._tool_get_weather
        ))

        # Currency exchange rate (exact, key-free)
        self.register_tool(Tool(
            name="get_exchange_rate",
            description="Get the exact exchange rate between two currencies. Use when the user asks for a currency conversion rate.",
            parameters={
                "base": {"type": "string", "description": "Base currency code, e.g. USD", "required": True},
                "quote": {"type": "string", "description": "Quote currency code, e.g. INR", "required": True}
            },
            handler=self._tool_get_exchange_rate
        ))

        # Crypto price (exact, key-free)
        self.register_tool(Tool(
            name="get_crypto_price",
            description=(
                "Get the exact current price of a cryptocurrency (Bitcoin, "
                "Ethereum, etc.) in INR and USD. Use when the user asks for a "
                "coin price or a crypto market update."
            ),
            parameters={
                "coin": {"type": "string", "description": "Coin name or symbol, e.g. bitcoin or btc", "required": True}
            },
            handler=self._tool_get_crypto_price
        ))

        # Memory Store
        self.register_tool(Tool(
            name="memory_store",
            description="Store important information in long-term memory. Use when user says 'remember' or wants to save info.",
            parameters={
                "key": {"type": "string", "description": "Memory key", "required": True},
                "value": {"type": "string", "description": "Information to store", "required": True},
                "importance": {"type": "float", "description": "Importance 0-1", "default": 0.5}
            },
            handler=self._tool_memory_store
        ))
        
        # Memory Recall
        self.register_tool(Tool(
            name="memory_recall",
            description="Recall stored memories. Use when user asks about past conversations or 'what did I say before'.",
            parameters={
                "query": {"type": "string", "description": "Query to search memories", "required": True},
                "limit": {"type": "int", "description": "Max results", "default": 5}
            },
            handler=self._tool_memory_recall
        ))
        
        # Code Execution
        self.register_tool(Tool(
            name="code_execution",
            description="Execute Python code. Use for calculations, data processing, or coding assistance.",
            parameters={
                "code": {"type": "string", "description": "Python code to execute", "required": True},
                "timeout": {"type": "int", "description": "Max execution time in seconds", "default": 30}
            },
            handler=self._tool_code_execution
        ))
        
        # File Reader
        self.register_tool(Tool(
            name="file_reader",
            description="Read contents of a file. Use when user wants to see code or document content.",
            parameters={
                "path": {"type": "string", "description": "File path to read", "required": True},
                "max_lines": {"type": "int", "description": "Max lines to read", "default": 100}
            },
            handler=self._tool_file_reader
        ))
        
        # Calculator (safe arithmetic, no code execution)
        self.register_tool(Tool(
            name="calculator",
            description="Evaluate a math expression. Use for arithmetic instead of running code.",
            parameters={
                "expression": {"type": "string", "description": "Math expression, e.g. 17*23", "required": True}
            },
            handler=self._tool_calculator
        ))

        # Notes (per-user)
        self.register_tool(Tool(
            name="notes",
            description="Save, read, list or delete the user's notes. Use when the user asks to keep a note or see their notes.",
            parameters={
                "action": {"type": "string", "description": "save/get/list/delete", "required": True},
                "key": {"type": "string", "description": "Note identifier"},
                "content": {"type": "string", "description": "Note content (for save)"},
                "user_id": {"type": "int", "description": "Owner of the notes", "required": True}
            },
            handler=self._tool_notes
        ))

        # Tasks (per-user)
        self.register_tool(Tool(
            name="task_manager",
            description="Create, list or complete the user's tasks. Use when the user adds a task or asks for their tasks.",
            parameters={
                "action": {"type": "string", "description": "create/list/complete", "required": True},
                "name": {"type": "string", "description": "Task name (for create)"},
                "task_id": {"type": "string", "description": "Task id (for complete)"},
                "user_id": {"type": "int", "description": "Owner of the tasks", "required": True}
            },
            handler=self._tool_task_manager
        ))

        # Starting provisions a Cloud sandbox; only invoke on explicit user request.
        self.register_tool(Tool(
            name="openhands_start_conversation",
            description="Start an OpenHands session only when the user explicitly asks. This provisions a Cloud sandbox and may consume OpenHands quota. Returns the real conversation_id for later send/read calls.",
            parameters={
                "initial_message": {"type": "string", "description": "First message to OpenHands", "required": True},
                # Repository, branch, and owner are resolved from trusted server configuration.
            },
            handler=self._tool_openhands_start_conversation
        ))
        # OpenHands bridge: continue an existing conversation and read its replies.
        # Conversation IDs are explicit inputs; the tool never creates a sandbox.
        self.register_tool(Tool(
            name="openhands_send_message",
            description="Send a message to an existing OpenHands conversation. Requires its conversation_id; does not create a sandbox.",
            parameters={
                "conversation_id": {"type": "string", "description": "Existing OpenHands app conversation ID", "required": True},
                "message": {"type": "string", "description": "Message Genesis wants to send to OpenHands", "required": True}
            },
            handler=self._tool_openhands_send_message
        ))
        self.register_tool(Tool(
            name="openhands_read_replies",
            description="Read assistant replies from an existing OpenHands conversation. Pass known_event_ids to avoid processing replies twice.",
            parameters={
                "conversation_id": {"type": "string", "description": "Existing OpenHands app conversation ID", "required": True},
                "known_event_ids": {"type": "string", "description": "Comma-separated previously processed OpenHands event IDs"}
            },
            handler=self._tool_openhands_read_replies
        ))

        self.register_tool(Tool(
            name="openhands_process_replies",
            description="Process new OpenHands messages for a registered Genesis conversation using the Genesis agent, then send the result back into that same OpenHands conversation. Does not create a sandbox.",
            parameters={
                "conversation_id": {"type": "string", "description": "Registered OpenHands conversation ID", "required": True}
            },
            handler=self._tool_openhands_process_replies
        ))

        self.logger.info(f"Registered {len(self.tools)} tools")
    
    def register_tool(self, tool: Tool):
        """Register a new tool."""
        self.tools[tool.name] = tool
        self.logger.debug(f"Registered tool: {tool.name}")
    
    def get_tool_schemas(self) -> List[Dict]:
        """Get tool schemas for LLM function calling."""
        schemas = []
        for name, tool in self.tools.items():
            schema = {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": []
                    }
                }
            }
            for param_name, param_info in tool.parameters.items():
                schema["function"]["parameters"]["properties"][param_name] = {
                    "type": param_info.get("type", "string"),
                    "description": param_info.get("description", "")
                }
                if param_info.get("required", False):
                    schema["function"]["parameters"]["required"].append(param_name)
            
            schemas.append(schema)
        return schemas
    
    async def execute_tool(
        self, tool_name: str, parameters: Dict, *, trusted_user_id: int | None = None
    ) -> ToolResult:
        """Execute a tool, carrying authenticated caller identity out-of-band.

        OpenHands ownership is never accepted from model-controlled parameters.
        The chat entry point supplies trusted_user_id from its authenticated
        request context; direct/untrusted calls fail closed.
        """
        tool = self.tools.get(tool_name)
        if not tool:
            return ToolResult(False, error=f"Unknown tool: {tool_name}")

        safe_parameters = dict(parameters or {})
        if tool_name in {
            "openhands_start_conversation",
            "openhands_send_message",
            "openhands_read_replies",
            "openhands_process_replies",
        }:
            safe_parameters.pop("_trusted_user_id", None)
            safe_parameters.pop("user_id", None)
            safe_parameters["_trusted_user_id"] = int(trusted_user_id or 0)

        try:
            logged_parameters = {
                key: value for key, value in safe_parameters.items()
                if key != "_trusted_user_id"
            }
            self.logger.info(
                f"Executing tool: {tool_name} with params: {logged_parameters}"
            )
            return await tool.handler(safe_parameters)
        except Exception as e:
            self.logger.error(f"Tool execution error: {tool_name} - {e}")
            return ToolResult(False, error=str(e))
    
    async def execute_multiple(self, tool_calls: List[Dict]) -> List[ToolResult]:
        """Execute multiple tool calls."""
        results = []
        for call in tool_calls:
            tool_name = call.get("name")
            parameters = call.get("parameters", {})
            result = await self.execute_tool(tool_name, parameters)
            results.append(result)
        return results
    
    # Tool Implementations
    
    async def _tool_web_search(self, params: Dict) -> ToolResult:
        """Web search via the shared implementation (Tavily, else key-free)."""
        return await search_web(params.get("query", ""))
    
    async def _tool_get_weather(self, params: Dict) -> ToolResult:
        """Exact current weather via a key-free provider."""
        from genesis_protocol.integrations.live_facts import get_weather

        data = await get_weather(params.get("location", ""))
        if data.get("error"):
            return ToolResult(False, error=data["error"])
        return ToolResult(True, data=data)

    async def _tool_get_exchange_rate(self, params: Dict) -> ToolResult:
        """Exact reference exchange rate via a key-free provider."""
        from genesis_protocol.integrations.live_facts import get_exchange_rate

        data = await get_exchange_rate(params.get("base", ""), params.get("quote", ""))
        if data.get("error"):
            return ToolResult(False, error=data["error"])
        return ToolResult(True, data=data)

    async def _tool_get_crypto_price(self, params: Dict) -> ToolResult:
        """Exact crypto spot price via a key-free provider."""
        from genesis_protocol.integrations.live_facts import get_crypto_price

        data = await get_crypto_price(params.get("coin", "bitcoin"))
        if data.get("error"):
            return ToolResult(False, error=data["error"])
        return ToolResult(True, data=data)

    async def _tool_memory_store(self, params: Dict) -> ToolResult:
        """Store an approved fact in the user's own memory.

        Storage is per-user. It previously wrote to a global bucket
        (``user_id=0``), which would have mixed one user's facts into every
        other user's recall. Without a user id we refuse rather than write
        somewhere shared.
        """
        key = params.get("key", "")
        value = params.get("value", "")
        user_id = params.get("user_id") or 0

        if not value:
            return ToolResult(False, error="Missing value")
        if not user_id:
            return ToolResult(
                False,
                error="memory_store needs a user id; refused to write to shared memory",
            )

        try:
            from genesis_protocol.agentic.memory import MemoryRejected, get_agent_memory

            memory = get_agent_memory()
            # Source is 'agent' unless the caller says otherwise; verification is
            # never 'verified' here (only the owner may verify).
            memory_id = memory.remember(
                int(user_id),
                value,
                kind=params.get("kind", "fact"),
                approved=True,
                source=params.get("source", "agent"),
                verification=params.get("verification", "unverified"),
                confidence=params.get("confidence", 0.5),
                origin=key or None,
            )
            return ToolResult(True, data={"stored": True, "key": key, "id": memory_id})
        except MemoryRejected as e:
            return ToolResult(False, error=f"memory rejected: {e}")
        except Exception as e:
            return ToolResult(False, error=f"Memory store error: {e}")

    async def _tool_memory_recall(self, params: Dict) -> ToolResult:
        """Recall the user's own memories, never another user's.

        Ranking and provenance come from the retrieval layer so the model sees
        each item's verification status and confidence, and any conflicts are
        surfaced rather than silently resolved.
        """
        query = params.get("query", "")
        limit = params.get("limit", 5)
        user_id = params.get("user_id") or 0

        if not user_id:
            return ToolResult(False, error="memory_recall needs a user id")

        try:
            from genesis_protocol.agentic.memory import get_agent_memory
            from genesis_protocol.agentic.retrieval import MemoryRetriever

            retriever = MemoryRetriever(memory=get_agent_memory())
            ranked = retriever.search(int(user_id), query, limit=limit)
            results = [s.memory for s in ranked]
            payload = {"results": results, "count": len(results)}
            conflicts = retriever.conflicts(int(user_id))
            if conflicts:
                payload["conflicts"] = [c.to_dict() for c in conflicts]
            return ToolResult(True, data=payload)
        except Exception as e:
            return ToolResult(False, error=f"Memory recall error: {e}")

    async def _tool_code_execution(self, params: Dict) -> ToolResult:
        """Execute Python code in the bounded sandbox.

        The previous version ran ``python3 -c`` through a bare ``subprocess.run``:
        no CPU or memory cap, no file-size limit, and the parent's environment
        (including API keys) inherited by the child. It now runs through
        ``agentic.sandbox.run_python``, which applies rlimits, strips secrets
        from the child environment and caps captured output.
        """
        code = params.get("code", "")
        timeout = params.get("timeout", 30)

        if not code:
            return ToolResult(False, error="No code provided")

        # Default deny. A block of pasted code is data, so the tool refuses
        # unless a scoped, single-use approval for this exact code exists.
        # ``approval_id`` and ``user_id`` are supplied only by the explicit
        # approval path (``/approve_code <id>``), never by tool selection.
        approval_id = params.get("approval_id")
        user_id = int(params.get("user_id") or 0)
        if not approval_id:
            return ToolResult(False, error=(
                "code execution requires explicit approval: the code was not "
                "run. Reply /approve_code <id> for the block you want executed."
            ))

        try:
            from genesis_protocol.agentic.code_consent import get_code_consent

            approved, reason = get_code_consent().claim(user_id, approval_id, code)
        except Exception as e:
            return ToolResult(False, error=f"code execution refused: approval check failed: {e}")
        if approved is None:
            return ToolResult(False, error=f"code execution refused: {reason}")

        try:
            from genesis_protocol.agentic.sandbox import run_python

            result = run_python(code, timeout=float(timeout))
            if result.success:
                return ToolResult(True, data={
                    "output": result.stdout,
                    "error": result.stderr if result.stderr else None,
                    "duration_ms": result.duration_ms,
                    "limits": result.limits,
                })
            if result.error:
                reason = result.error
            elif result.stderr:
                reason = result.stderr
            else:
                reason = (
                    f"execution failed (exit code {result.exit_code}); "
                    f"it may have hit a resource limit "
                    f"(cpu {result.limits.get('cpu_seconds')}s, "
                    f"memory {result.limits.get('memory_mb')}MB)"
                )
            return ToolResult(False, error=reason)
        except Exception as e:
            return ToolResult(False, error=f"Execution error: {e}")

    async def _tool_file_reader(self, params: Dict) -> ToolResult:
        """Read file contents."""
        path = params.get("path", "")
        max_lines = params.get("max_lines", 100)
        
        if not path:
            return ToolResult(False, error="No path provided")
        
        try:
            # Security: Prevent path traversal
            if ".." in path or path.startswith("/"):
                return ToolResult(False, error="Invalid path")
            
            with open(path, "r") as f:
                lines = f.readlines()[:max_lines]
            
            return ToolResult(True, data={
                "content": "".join(lines),
                "lines_read": len(lines),
                "truncated": len(lines) >= max_lines
            })
        except FileNotFoundError:
            return ToolResult(False, error=f"File not found: {path}")
        except Exception as e:
            return ToolResult(False, error=f"Read error: {e}")

    async def _tool_calculator(self, params: Dict) -> ToolResult:
        """Safe arithmetic via the canonical registry's whitelist evaluator."""
        from genesis_protocol.tools.tool_registry import get_tool_registry

        result = get_tool_registry().execute("calculator", dict(params))
        if result.get("success"):
            return ToolResult(True, data=result)
        return ToolResult(False, error=result.get("error", "calculator failed"))

    async def _tool_notes(self, params: Dict) -> ToolResult:
        """Notes, delegated to the canonical tool registry.

        The registry owns the per-user storage, so chat and /api/skills share
        one implementation instead of two that can drift apart.
        """
        from genesis_protocol.tools.tool_registry import get_tool_registry

        result = get_tool_registry().execute("notes", dict(params))
        if result.get("success"):
            return ToolResult(True, data=result)
        return ToolResult(False, error=result.get("error", "notes failed"))

    async def _tool_task_manager(self, params: Dict) -> ToolResult:
        """Tasks, delegated to the canonical tool registry."""
        from genesis_protocol.tools.tool_registry import get_tool_registry

        result = get_tool_registry().execute("task_manager", dict(params))
        if result.get("success"):
            return ToolResult(True, data=result)
        return ToolResult(False, error=result.get("error", "task_manager failed"))


    @staticmethod
    def _trusted_openhands_owner_id(params: Dict) -> int:
        """Read the authenticated caller ID injected outside model arguments."""
        owner_id = int(params.get("_trusted_user_id") or 0)
        if owner_id <= 0:
            raise ValueError("authenticated Genesis user is required")
        return owner_id

    async def _tool_openhands_start_conversation(self, params: Dict) -> ToolResult:
        """Start a new OpenHands session after an explicit user request."""
        initial_message = str(params.get("initial_message") or "")
        if not initial_message.strip():
            return ToolResult(False, error="initial_message is required")
        try:
            user_id = self._trusted_openhands_owner_id(params)
            from genesis_protocol.integrations.openhands_conversation import (
                ConversationSessionStore, read_replies, start_conversation,
            )
            # Initialize durable storage and claim a bounded start slot BEFORE
            # provisioning a Cloud sandbox. Repo/branch are operator-owned, not
            # model-controlled arguments.
            store = ConversationSessionStore()
            allowed_repo = os.getenv(
                "GENESIS_REPO", "aakash00a1-byte/Genesis-protocol-"
            ).strip()
            allowed_branch = os.getenv("GENESIS_WORK_BRANCH", "main").strip()
            if not allowed_repo or not allowed_branch:
                return ToolResult(False, error="OpenHands repository policy is not configured")
            if not await asyncio.to_thread(store.claim_start, max_per_hour=5):
                return ToolResult(False, error="OpenHands start limit reached (5 per hour)")
            result = await asyncio.to_thread(
                start_conversation,
                initial_message,
                repository=allowed_repo,
                branch=allowed_branch,
            )
            # Ownership comes only from authenticated Genesis request context.
            genesis_session_id = f"openhands:{result['conversation_id']}"
            await asyncio.to_thread(
                store.register,
                result["conversation_id"], genesis_session_id, user_id,
            )
            result["registered"] = True
            result["genesis_session_id"] = genesis_session_id

            # Sandbox creation is not an assistant reply. Wait for the first real
            # OpenHands message; later replies remain handled by the persistent
            # collaboration worker. The wait is bounded by a module constant so
            # the ceiling can be exercised without a 60-second test.
            deadline = (
                asyncio.get_running_loop().time() + OPENHANDS_FIRST_REPLY_WAIT_S
            )
            assistant_reply = None
            while asyncio.get_running_loop().time() < deadline:
                try:
                    replies = await asyncio.to_thread(
                        read_replies, result["conversation_id"]
                    )
                except Exception:
                    replies = []
                if replies:
                    assistant_reply = replies[-1]
                    break
                await asyncio.sleep(2.0)
            result["assistant_reply"] = assistant_reply
            result["reply_status"] = "received" if assistant_reply else "pending"
            return ToolResult(True, data=result)
        except Exception as exc:
            return ToolResult(False, error=str(exc))

    async def _tool_openhands_send_message(self, params: Dict) -> ToolResult:
        """Send a Genesis turn to an existing OpenHands conversation."""
        conversation_id = str(params.get("conversation_id") or "").strip()
        message = str(params.get("message") or "")
        if not conversation_id or not message.strip():
            return ToolResult(False, error="conversation_id and message are required")
        try:
            from genesis_protocol.integrations.openhands_conversation import ConversationSessionStore, send_message
            owner_id = self._trusted_openhands_owner_id(params)
            await asyncio.to_thread(ConversationSessionStore().require_owner, conversation_id, owner_id)
            result = await asyncio.to_thread(send_message, conversation_id, message)
            return ToolResult(True, data=result)
        except Exception as exc:
            return ToolResult(False, error=str(exc))

    async def _tool_openhands_read_replies(self, params: Dict) -> ToolResult:
        """Read new assistant messages from OpenHands, excluding already seen IDs."""
        conversation_id = str(params.get("conversation_id") or "").strip()
        if not conversation_id:
            return ToolResult(False, error="conversation_id is required")
        known_raw = params.get("known_event_ids") or ""
        if not isinstance(known_raw, str):
            return ToolResult(False, error="known_event_ids must be a comma-separated string")
        known = [item.strip() for item in known_raw.split(",") if item.strip()]
        try:
            from genesis_protocol.integrations.openhands_conversation import ConversationSessionStore, read_replies
            owner_id = self._trusted_openhands_owner_id(params)
            await asyncio.to_thread(ConversationSessionStore().require_owner, conversation_id, owner_id)
            replies = await asyncio.to_thread(
                read_replies, conversation_id, known_event_ids=set(known)
            )
            return ToolResult(True, data={"conversation_id": conversation_id, "replies": replies})
        except Exception as exc:
            return ToolResult(False, error=str(exc))


    async def _tool_openhands_process_replies(self, params: Dict) -> ToolResult:
        """Run pending OpenHands turns through the registered Genesis agent."""
        conversation_id = str(params.get("conversation_id") or "").strip()
        if not conversation_id:
            return ToolResult(False, error="conversation_id is required")
        try:
            from genesis_protocol.ai.agent import get_genesis_agent
            from genesis_protocol.integrations.openhands_conversation import ConversationSessionStore, process_pending_replies
            owner_id = self._trusted_openhands_owner_id(params)
            await asyncio.to_thread(ConversationSessionStore().require_owner, conversation_id, owner_id)
            result = await process_pending_replies(
                conversation_id, agent=get_genesis_agent()
            )
            return ToolResult(True, data=result)
        except Exception as exc:
            return ToolResult(False, error=str(exc))


# Singleton
_tool_system: Optional[ToolSystem] = None


def get_tool_system() -> ToolSystem:
    """Get or create tool system singleton."""
    global _tool_system
    if _tool_system is None:
        _tool_system = ToolSystem()
    return _tool_system