"""
Browser-Use Agent - Simple Browser Automation Agent
Simple wrapper around browser-use for LangGraph integration
"""

import os
import sys

# Fix Windows asyncio issue - must be at the very top
if sys.platform == "win32":
    import asyncio
    # Use ProactorEventLoopPolicy for subprocess support on Windows
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import asyncio
import threading
from typing import Optional

from langchain_core.language_models import BaseChatModel
from langgraph.graph import StateGraph, END
from langchain_core.messages import AIMessage

from dotenv import load_dotenv

load_dotenv()


def run_async(coro):
    """Run async task in sync context"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    if loop.is_running():
        result = [None]
        exception = [None]

        def run_in_new_loop():
            new_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(new_loop)
            try:
                result[0] = new_loop.run_until_complete(coro)
            except Exception as e:
                exception[0] = e
            finally:
                new_loop.close()

        thread = threading.Thread(target=run_in_new_loop)
        thread.start()
        thread.join()

        if exception[0]:
            raise exception[0]

        return result[0]
    else:
        return loop.run_until_complete(coro)


def create_browser_agent(llm: Optional[BaseChatModel] = None):
    """
    Create a simple browser automation agent

    Args:
        llm: Optional language model. If None, creates from env.

    Returns:
        Async agent function
    """
    from browser_use.llm.openai.chat import ChatOpenAI as BrowserUseChatOpenAI

    if llm is None:
        # Create LLM from env
        browser_llm = BrowserUseChatOpenAI(
            model=os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini"),
            api_key=os.getenv("OPENAI_API_KEY"),
            base_url=os.getenv("OPENAI_BASE_URL"),
            temperature=0.1,
            max_completion_tokens=int(os.getenv("BROWSER_MAX_COMPLETION_TOKENS", "4096")),
            dont_force_structured_output=os.getenv("BROWSER_DONT_FORCE_STRUCTURED_OUTPUT", "false").lower() == "true",
            add_schema_to_system_prompt=os.getenv("BROWSER_ADD_SCHEMA_TO_PROMPT", "false").lower() == "true",
            timeout=int(os.getenv("BROWSER_LLM_TIMEOUT", "120")),  # LLM call timeout in seconds
        )
    else:
        # Use provided llm - wrap it for browser-use
        from langchain_openai import ChatOpenAI as LangChainChatOpenAI

        class SimpleLLMWrapper:
            def __init__(self, chat):
                self.chat = chat
                self._name = getattr(chat, 'model_name', getattr(chat, 'model', 'gpt-4o-mini'))
                self._provider = 'openai'

            @property
            def model(self):
                return self._name

            @property
            def model_name(self):
                return self._name

            @property
            def provider(self):
                return self._provider

            @property
            def name(self):
                return self._name

            async def ainvoke(self, messages, output_format=None, **kwargs):
                from langchain_core.messages import HumanMessage, SystemMessage, AIMessage
                from browser_use.llm.views import ChatInvokeCompletion
                import json

                langchain_messages = []
                for msg in messages:
                    if hasattr(msg, 'role'):
                        content = msg.content
                        if output_format is not None:
                            schema = output_format.model_json_schema()
                            if msg.role == 'system':
                                content = f"{content}\n\nPlease return response in this JSON Schema format:\n{json.dumps(schema, ensure_ascii=False, indent=2)}"
                            elif msg.role == 'user':
                                content = f"{content}\n\nPlease return response in pure JSON format."

                        if msg.role == 'user':
                            langchain_messages.append(HumanMessage(content=content))
                        elif msg.role == 'system':
                            langchain_messages.append(SystemMessage(content=content))
                        elif msg.role == 'assistant':
                            langchain_messages.append(AIMessage(content=content))

                response = await self.chat.ainvoke(langchain_messages)

                if output_format is None:
                    return ChatInvokeCompletion(completion=response.content, usage=None)

                # Try to parse JSON
                import re
                content = response.content.strip()

                try:
                    parsed = output_format.model_validate_json(content)
                    return ChatInvokeCompletion(completion=parsed, usage=None)
                except Exception:
                    pass

                # Try to extract JSON from text
                patterns = [
                    r'```(?:json)?\s*(\{[\s\S]*?\})\s*```',
                    r'(\{[\s\S]*\})',
                ]

                for pattern in patterns:
                    matches = re.findall(pattern, content)
                    matches.sort(key=len, reverse=True)
                    for match in matches:
                        try:
                            parsed = output_format.model_validate_json(match.strip())
                            return ChatInvokeCompletion(completion=parsed, usage=None)
                        except Exception:
                            continue

                from browser_use.llm.exceptions import ModelProviderError
                raise ModelProviderError(message=f'Cannot parse structured output from: {content[:500]}...', model=self.name)

        browser_llm = SimpleLLMWrapper(chat=llm)

    # Create async agent function
    async def browser_agent(state):
        """Browser automation agent node (async)"""
        messages = state.get("messages", [])

        # Get task from last message
        if messages:
            last_message = messages[-1]
            if hasattr(last_message, 'content'):
                task = last_message.content
            elif isinstance(last_message, dict):
                task = last_message.get('content', '')
            else:
                task = str(last_message)
        else:
            task = state.get("task", "")

        # Run browser task in a new event loop (thread pool)
        import concurrent.futures

        def run_in_new_loop():
            """Run async task in a new event loop"""
            import asyncio
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                from browser_use import Agent

                print(f"\n🚀 Browser Task: {task}\n")

                # Create and run agent
                agent = Agent(
                    task=task,
                    llm=browser_llm,
                    use_vision=os.getenv("BROWSER_USE_VISION", "false").lower() == "true",
                    max_steps=int(os.getenv("BROWSER_MAX_STEPS", "10"))
                )

                # Run the agent with timeout
                agent_timeout = int(os.getenv("BROWSER_AGENT_TIMEOUT", "300"))
                try:
                    history = loop.run_until_complete(
                        asyncio.wait_for(agent.run(), timeout=agent_timeout)
                    )
                except asyncio.TimeoutError:
                    error_msg = f"Browser task timed out after {agent_timeout} seconds"
                    print(f"\n⏱️  {error_msg}\n")
                    return error_msg

                # Extract detailed results from history
                result_parts = []

                # Try to get final result
                if hasattr(history, 'final_result'):
                    final = history.final_result()
                    if final:
                        result_parts.append(f"Result: {final}")

                # Try to get action history
                if hasattr(history, 'actions') and history.actions:
                    result_parts.append(f"\nActions taken ({len(history.actions)}):")
                    for i, action in enumerate(history.actions[-10:], 1):  # Last 10 actions
                        action_str = str(action)
                        if len(action_str) > 200:
                            action_str = action_str[:200] + "..."
                        result_parts.append(f"  {i}. {action_str}")

                # Try to get errors
                if hasattr(history, 'errors') and history.errors:
                    result_parts.append(f"\nErrors: {history.errors}")

                # If no detailed info, provide basic summary
                if not result_parts:
                    result_parts.append("Browser automation task completed.")

                result = "\n".join(result_parts)
                return result

            except Exception as e:
                error_msg = f"Browser task failed: {str(e)}"
                print(f"\n❌ {error_msg}\n")
                import traceback
                traceback.print_exc()
                return error_msg

            finally:
                loop.close()

        # Run in thread pool executor to avoid blocking
        loop = asyncio.get_running_loop()
        with concurrent.futures.ThreadPoolExecutor() as executor:
            result = await loop.run_in_executor(executor, run_in_new_loop)

        # Return result as message
        return {
            "messages": [AIMessage(content=result)]
        }

    return browser_agent


# ============================================================================
# SubAgent Creation for Integration
# ============================================================================

from deepagents import CompiledSubAgent


def create_browser_subagent(llm: BaseChatModel) -> CompiledSubAgent:
    """
    Create Browser Subagent for integration with main agent

    Args:
        llm: Language model instance

    Returns:
        CompiledSubAgent that can be added to main agent's subagents list
    """
    from typing import TypedDict, Annotated
    from operator import add

    # Define state for the browser subagent
    class BrowserSubagentState(TypedDict):
        messages: Annotated[list, add]

    # Create the browser agent function
    browser_agent_func = create_browser_agent(llm)

    # Build a proper StateGraph
    workflow = StateGraph(BrowserSubagentState)
    workflow.add_node("browser_agent", browser_agent_func)
    workflow.set_entry_point("browser_agent")
    workflow.add_edge("browser_agent", END)

    browser_graph = workflow.compile()

    return CompiledSubAgent(
        name="browser-automation",
        description="""Browser Automation Subagent

Handles web browser automation tasks including:
- Navigating to websites and web pages
- Filling forms and clicking buttons
- Logging into websites
- Extracting data from web pages
- Multi-step web workflows

Just describe what you want to do in natural language, e.g.:
- "Open Baidu and search for Python tutorials"
- "Visit GitHub and check the latest releases"
- "Log into my email and check new messages"

Uses local browser (Playwright) with AI automation.""",
        runnable=browser_graph
    )


# ============================================================================
# Standalone Agent Instance (for direct use or langgraph.json)
# ============================================================================

# Simple state for standalone use
from typing import TypedDict

class SimpleBrowserState(TypedDict):
    messages: list
    task: Optional[str]


# Create standalone agent
async def standalone_agent(state: SimpleBrowserState):
    """Standalone browser agent for direct use (async)"""
    agent = create_browser_agent()
    return await agent(state)


# Export for langgraph.json
agent = standalone_agent
