"""Vocabulary shared by the Blender server and the build loop, kept free of bpy imports."""

from typing import Literal, get_args

PrimitiveKind = Literal["cube", "cylinder", "cone", "sphere", "plane", "torus"]
ModifierKind = Literal["bevel", "decimate", "boolean", "array", "subdivision"]
BooleanOperation = Literal["union", "difference", "intersect"]

PRIMITIVE_KINDS: tuple[str, ...] = get_args(PrimitiveKind)
MODIFIER_KINDS: tuple[str, ...] = get_args(ModifierKind)
BOOLEAN_OPERATIONS: tuple[str, ...] = get_args(BooleanOperation)
