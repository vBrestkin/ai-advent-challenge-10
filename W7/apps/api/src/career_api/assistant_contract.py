from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints

from .models import Question


SessionId = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=100)]
TrialStatus = Literal["want_to_try", "done"]
Decision = Literal["confirm", "cancel"]


class AssistantQuestion(Question):
    session_id: SessionId | None = None


class ActionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: SessionId
    decision: Decision


class Source(BaseModel):
    id: str
    title: str
    excerpt: str


class ToolEvent(BaseModel):
    tool: str
    status: Literal["ok", "error", "pending"]


class Proposal(BaseModel):
    id: str
    operation: Literal["save", "update"]
    title: str
    profession_id: str


class PlanItem(BaseModel):
    profession_id: str
    title: str
    status: TrialStatus


class Plan(BaseModel):
    plan: list[PlanItem]


class AssistantReply(Plan):
    session_id: str
    kind: Literal["answer", "clarification", "confirmation", "tool_error"]
    message: str
    profession_ids: list[str]
    sources: list[Source]
    trace: list[ToolEvent]
    proposal: Proposal | None
