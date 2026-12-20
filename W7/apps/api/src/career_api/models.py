from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class Trial(BaseModel):
    prompt: str
    options: list[str]
    correct_index: int = Field(ge=0, description="Номер правильного варианта, начиная с нуля")
    explanation: str


class Profession(BaseModel):
    id: str
    name: str
    tagline: str
    description: str
    activities: list[str]
    interests: list[str]
    question: str
    trial: Trial


class Order(BaseModel):
    title: str
    summary: str


class Catalog(BaseModel):
    order: Order
    professions: list[Profession]


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=400)]


class RecommendationContent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=900)]
    profession_ids: list[str] = Field(max_length=3)


class Recommendation(RecommendationContent):
    mode: Literal["ai", "demo"]


class Health(BaseModel):
    status: Literal["ok"]
    version: str


class ErrorResponse(BaseModel):
    detail: str
