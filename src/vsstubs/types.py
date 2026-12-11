from __future__ import annotations

import collections.abc
from collections.abc import Mapping, Sequence
from functools import cache
from inspect import Signature
from types import GenericAlias, NoneType
from typing import Any, NamedTuple, Protocol, Union, get_args, get_origin, override, runtime_checkable

from vapoursynth import AudioNode, Core, Func, VideoNode

from .constants import _ATTR_IMPL_END, _ATTR_IMPL_START, _IMPL_END, _IMPL_START

type _CoreLike = Core | VideoNode | AudioNode  # ruff: ignore[unused-private-type-alias]
type _CoreLikeStr = str


class PluginInterface(NamedTuple):
    """Function interface for wrapping vs.Plugin."""

    namespace: str
    functions: Mapping[_CoreLikeStr, Sequence[FunctionInterface]]
    description: str


class FunctionInterface(NamedTuple):
    """Function interface for wrapping vs.Function."""

    name: str
    signature: Signature


class Attribute(NamedTuple):
    """Attribute interfarce."""

    name: str
    core_name: _CoreLikeStr
    doc: str

    def as_stub(self) -> str:
        return (
            f"{_ATTR_IMPL_START.format(core_name=self.core_name, name=self.name)}\n"
            f"    {self.name}: Final[_{self.name}._{self.core_name}_bound.Plugin]\n"
            f'    """{self.doc}"""\n'
            f"{_ATTR_IMPL_END.format(core_name=self.core_name, name=self.name)}\n"
        )


class WrappedFunction(NamedTuple):
    signature: str
    wrapper: str = "_Wrapper.Function"


class Implementation(NamedTuple):
    namespace: str
    functions: Mapping[_CoreLikeStr, Sequence[WrappedFunction]]
    description: str
    extra_types: Sequence[str] | None = None

    def as_stub(self) -> str:
        indent = " " * 4
        stub = [_IMPL_START.format(name=self.namespace)]

        if self.extra_types:
            stub.append("\n".join(self.extra_types))
            stub[-1] = stub[-1] + "\n"

        stub.append(f"class _{self.namespace}:")

        for core_name, funcs in self.functions.items():
            stub.extend((indent + f"class _{core_name}_bound:", indent * 2 + "class Plugin(_VSPlugin):"))

            for func in funcs:
                stub.extend((indent * 3 + "@" + func.wrapper, indent * 3 + "def " + func.signature))
            stub[-1] = stub[-1] + "\n"

        stub.append(_IMPL_END.format(name=self.namespace))

        return "\n".join(stub) + "\n"


class TypeLike:
    __slots__ = ()

    @property
    def __name__(self) -> str:
        return self.__repr__()


class AnyStr(TypeLike):
    __slots__ = ()

    @override
    def __repr__(self) -> str:
        return "_AnyStr"


class IntLike(TypeLike):
    """Any object that can be converted by cpython.number.PyNumber_Long."""

    __slots__ = ()

    @override
    def __repr__(self) -> str:
        return "_IntLike"


class FloatLike(TypeLike):
    """Any object that can be converted by cpython.number.PyNumber_Float."""

    __slots__ = ()

    @override
    def __repr__(self) -> str:
        return "_FloatLike"


class UnionLike(TypeLike):
    """Union-like type to represent Union types formatted with the modern | operator."""

    __slots__ = ("__args__",)

    def __init__(self, *args: Any) -> None:
        self.__args__ = args

    @override
    def __repr__(self) -> str:
        repr_types = list[str]()
        for t in self.__args__:
            if t is NoneType:
                repr_types.append("None")
            elif isinstance(t, type):
                repr_types.append(t.__name__)
            elif isinstance(t, GenericAlias):
                parameters = ", ".join(ta.__name__ for ta in t.__args__)
                repr_types.append(f"{t.__origin__.__name__}[{parameters}]")
            else:
                repr_types.append(repr(t))
        return " | ".join(repr_types)


class VSCallbackTypeLike(TypeLike):
    """Type-like to represent a VSCallback."""

    __slots__ = ("repr",)

    def __init__(self, repr: str = "_VSCallback") -> None:
        self.repr = repr

    @override
    def __repr__(self) -> str:
        return self.repr


class VideoNodeType(TypeLike):
    @override
    def __repr__(self) -> str:
        return "VideoNode"


class AudioNodeType(TypeLike):
    @override
    def __repr__(self) -> str:
        return "AudioNode"


class SequenceLike(TypeLike):
    __slots__ = ("_args", "repr")

    def __init__(self, args: Sequence[Any]) -> None:
        self._args = args
        self.repr = "_SequenceLike"

    @override
    def __repr__(self) -> str:
        return self.repr + "[" + ", ".join(str(ta.__name__) for ta in self._args) + "]"


@cache
def parse_type(utype: Any, is_return: bool = False) -> Any:
    if utype is int:
        return int if is_return else IntLike()

    if utype is float:
        return float if is_return else FloatLike()

    if utype is VideoNode:
        return VideoNodeType()

    if utype is AudioNode:
        return AudioNodeType()

    if (origin := get_origin(utype)) is None:
        return utype

    args = get_args(utype)
    parsed = tuple(parse_type(tuple(arg) if isinstance(arg, list) else arg, is_return) for arg in args)

    if origin is Union:
        match parsed:
            case (func_t, VSCallbackTypeLike(), *_) if issubclass(func_t, Func):
                return UnionLike(VSCallbackTypeLike(), *parsed[2:])

            case parsed if set(parsed) >= {str, bytes, bytearray}:
                parsed = list(parsed)
                parsed[parsed.index(str) : parsed.index(bytearray) + 1] = [AnyStr()]
                return UnionLike(*parsed)

            case _:
                return UnionLike(*parsed)

    if origin is collections.abc.Sequence:
        return GenericAlias(list, parsed) if is_return else SequenceLike(parsed)

    if origin is collections.abc.Callable:
        return VSCallbackTypeLike()

    return GenericAlias(origin, parsed)


@runtime_checkable
class HasNameSpace(Protocol):
    @property
    def namespace(self) -> str: ...
