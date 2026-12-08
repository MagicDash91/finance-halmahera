"""LangGraph Finance Agent.

    START -> guard --(blocked)--> refuse -> END
               |
               +--> agent <-> tools (ToolNode, role-filtered)  -> END

* guard: deterministic profit-disclosure filter before any LLM call (logged when it fires);
* agent: Claude Haiku 5.5 with only the tools the user's role allows;
* conversation memory per thread via a checkpointer (MemorySaver for the MVP; swap for
  langgraph-checkpoint-postgres in production);
* every run is traced in LangSmith when LANGSMITH_TRACING=true (tags: role, channel).
"""
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode

from ..auth import Actor
from ..services import guard
from ..util import today
from .llm import get_llm
from .prompts import SYSTEM_PROMPT
from .tools import build_tools

_CHECKPOINTER = MemorySaver()


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    blocked: bool


def build_graph(actor: Actor, thread_id: str):
    tools = build_tools(actor, thread_id)
    model = get_llm().bind_tools(tools) if tools else get_llm()
    system = SystemMessage(SYSTEM_PROMPT.format(name=actor.name, role=actor.role, today=today().isoformat()))

    def guard_node(state: AgentState):
        last = next((m for m in reversed(state["messages"]) if isinstance(m, HumanMessage)), None)
        ok, _ = guard.check(str(last.content) if last else "", actor.role)
        return {"blocked": not ok}

    def refuse_node(_: AgentState):
        return {"messages": [AIMessage(guard.REFUSAL)]}

    def agent_node(state: AgentState):
        return {"messages": [model.invoke([system, *state["messages"]])]}

    def route_after_agent(state: AgentState):
        last = state["messages"][-1]
        return "tools" if getattr(last, "tool_calls", None) else END

    g = StateGraph(AgentState)
    g.add_node("guard", guard_node)
    g.add_node("refuse", refuse_node)
    g.add_node("agent", agent_node)
    g.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    g.add_edge(START, "guard")
    g.add_conditional_edges("guard", lambda s: "refuse" if s["blocked"] else "agent", ["refuse", "agent"])
    g.add_edge("refuse", END)
    g.add_conditional_edges("agent", route_after_agent, ["tools", END])
    g.add_edge("tools", "agent")
    return g.compile(checkpointer=_CHECKPOINTER)


def run(actor: Actor, thread_id: str, text: str) -> dict:
    graph = build_graph(actor, thread_id)
    cfg = {"configurable": {"thread_id": f"{actor.username}:{thread_id}"}, "recursion_limit": 14,
           "tags": [f"role:{actor.role}", f"channel:{actor.channel}"],
           "metadata": {"user": actor.username, "thread": thread_id}, "run_name": "hms-finance-agent"}
    before = len(graph.get_state(cfg).values.get("messages", [])) if graph.get_state(cfg).values else 0
    out = graph.invoke({"messages": [HumanMessage(text)], "blocked": False}, cfg)
    new = out["messages"][before:]
    tools_used = [tc["name"] for m in new for tc in (getattr(m, "tool_calls", None) or [])]
    answer = out["messages"][-1]
    content = answer.content if isinstance(answer.content, str) else "".join(
        b.get("text", "") for b in answer.content if isinstance(b, dict))
    return {"answer": content, "tools_used": tools_used, "blocked": out.get("blocked", False), "mode": "llm"}
