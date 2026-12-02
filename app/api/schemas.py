from __future__ import annotations

from pydantic import BaseModel, Field


class LoginIn(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=200)
    totp: str | None = Field(default=None, max_length=10)


class RecipientIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    relationship_label: str = Field(max_length=60)
    state: str = Field(min_length=2, max_length=2)
    birth_year: int | None = None


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(confirm|reject)$")
    corrected_value: str | None = Field(default=None, max_length=500)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)


class FeedbackIn(BaseModel):
    rating: str = Field(pattern="^(helpful|not_helpful)$")


class ActionIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    source: str = Field(default="manual", pattern="^(manual|guidance|guide_note)$")
    due_date: str | None = None


class ActionPatch(BaseModel):
    done: bool


class ConsentIn(BaseModel):
    grantee_username: str
    scopes: list[str]
    purpose: str = Field(max_length=200)
    days: int = Field(default=90, ge=1, le=365)


class GuideNoteIn(BaseModel):
    summary: str = Field(min_length=1, max_length=4000)
    next_steps: list[str] = Field(default_factory=list, max_length=10)


class NoteDecisionIn(BaseModel):
    decision: str = Field(pattern="^(accept|decline)$")
