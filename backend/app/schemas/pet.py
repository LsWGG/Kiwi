"""桌面宠物库、动作编排与矢量资源的请求与响应模型。"""

from typing import Literal

from pydantic import BaseModel, Field

PetTrigger = Literal["idle", "click", "drag", "auto", "idle_long", "study", "arrive"]
PetAnimation = Literal[
    "none",
    "float",
    "bounce",
    "sway",
    "hop",
    "spin",
    "pulse",
    "shake",
    "sleep",
    "wander",
    "stretch",
]


class PetSvgOut(BaseModel):
    url: str
    filename: str = ""
    size: int = 0
    updated_at: str = ""


class PetActionOut(BaseModel):
    id: str
    name: str
    trigger: PetTrigger
    animation: PetAnimation
    lines: list[str] = Field(default_factory=list)
    weight: int = 1
    enabled: bool = True
    duration_ms: int = 1600
    svg: PetSvgOut | None = None


class PetActionIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=40)
    trigger: PetTrigger = "auto"
    animation: PetAnimation = "bounce"
    lines: list[str] = Field(default_factory=list, max_length=12)
    weight: int = Field(default=1, ge=1, le=10)
    enabled: bool = True
    duration_ms: int = Field(default=1600, ge=600, le=8000)


class PetOut(BaseModel):
    id: str
    key: str
    name: str
    description: str = ""
    author: str = ""
    version: str = "1.0.0"
    builtin: bool = False
    size: int = 120
    smart: bool = True
    actions: list[PetActionOut] = Field(default_factory=list)


class PetLibraryOut(BaseModel):
    active_id: str | None = None
    pets: list[PetOut] = Field(default_factory=list)


class PetActiveIn(BaseModel):
    pet_id: str | None = None


class PetCreateIn(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    copy_from: str | None = None


class PetUpdateIn(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    description: str | None = Field(default=None, max_length=600)
    author: str | None = Field(default=None, max_length=80)
    version: str | None = Field(default=None, max_length=32)
    size: int | None = Field(default=None, ge=64, le=320)
    smart: bool | None = None
    actions: list[PetActionIn] | None = None
