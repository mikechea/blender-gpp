from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from blender_gpp.kinds import PrimitiveKind


class Part(BaseModel):
    """A named piece of the asset. The name becomes the scene object's name."""

    name: str = Field(min_length=1, max_length=60, description="Unique short name, e.g. 'tower'")
    kind: PrimitiveKind
    size: list[float] = Field(
        min_length=3, max_length=3, description="Approximate absolute size [x, y, z] in meters"
    )
    color: str = Field(pattern=r"^#[0-9a-fA-F]{6}$", description="Flat color as hex, e.g. '#c0392b'")
    relation: str = Field(description="Where this part sits relative to other parts")

    @field_validator("size")
    @classmethod
    def _positive(cls, size: list[float]) -> list[float]:
        if any(v <= 0 for v in size):
            raise ValueError(f"size values must be positive, got {size}")
        return size


class Spec(BaseModel):
    """The planner's list of parts that the asset should contain."""

    parts: list[Part] = Field(min_length=1, max_length=30)

    @field_validator("parts")
    @classmethod
    def _unique_names(cls, parts: list[Part]) -> list[Part]:
        names = [p.name for p in parts]
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"part names must be unique, repeated: {', '.join(duplicates)}")
        return parts
