"""Facts about C types that the reader, its pointer rules and `check` share."""

import ctypes
import re

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from .model import Scalar

INTS = {
    T.SCHAR: "i8",
    T.CHAR_S: "i8",
    T.UCHAR: "u8",
    T.CHAR_U: "u8",
    T.SHORT: "i16",
    T.USHORT: "u16",
    T.INT: "i32",
    T.UINT: "u32",
    T.LONGLONG: "i64",
    T.ULONGLONG: "u64",
    T.LONG: "long",
    T.ULONG: "ulong",
    T.BOOL: "bool",
    T.FLOAT: "f32",
    T.DOUBLE: "f64",
}
FIXED = {"long": "i64", "ulong": "u64", "size_t": "u64", "ssize_t": "i64", "off_t": "i64"}
NAMED = {t: t for t in ("size_t", "ssize_t", "off_t")} | {t: "off_t" for t in ("__off_t", "__off64_t", "off64_t")}
CHARS = (T.CHAR_S, T.CHAR_U)  # plain `char`: signed, or unsigned as on arm64 Linux
FUNCTION_TYPES = (T.FUNCTIONPROTO, T.FUNCTIONNOPROTO)
ARRAY_TYPES = (T.CONSTANTARRAY, T.INCOMPLETEARRAY, T.VARIABLEARRAY)
VA_LIST = re.compile(r"\b(__builtin_|__gnuc_)?va_list\b|\b__va_list_tag\b")
VA_LIST_STRUCTS = ("__va_list_tag", "__va_list")  # x86-64, arm64 Linux. On macOS it is a `char *`.


class Skip(Exception):
    pass


def read_only(t) -> bool:
    """Whether a pointer or array parameter is const. The canonical type of `const S items[]` loses it."""
    c = t.get_canonical()
    if c.kind not in ARRAY_TYPES:
        return c.get_pointee().is_const_qualified()
    while t.kind in (T.ELABORATED, T.TYPEDEF) and not t.is_const_qualified():
        t = t.get_declaration().underlying_typedef_type
    if t.is_const_qualified() or t.kind not in ARRAY_TYPES:
        return t.is_const_qualified()
    element = t.element_type
    if element.get_canonical().kind in ARRAY_TYPES:
        return read_only(element)
    return element.get_canonical().is_const_qualified()


def innermost(t) -> tuple:
    """What an array holds in the end, and its sizes: `int` and `[2][3]` for `int x[2][3]`."""
    t, sizes = t.get_canonical(), ""
    while t.kind in ARRAY_TYPES:
        sizes += f"[{t.element_count if t.kind == T.CONSTANTARRAY else ''}]"
        t = t.element_type.get_canonical()
    return t, sizes


def c_convention(t) -> bool:
    """Whether a function type is called as C calls by default, the only way Blood knows: not `ms_abi` and the like."""
    convention = cindex.conf.lib.clang_getFunctionTypeCallingConv
    convention.argtypes, convention.restype = [cindex.Type], ctypes.c_int
    return convention(t) == 1  # CXCallingConv_C


def is_va_list(t) -> bool:
    """Also behind typedefs, pointers and arrays: on macOS only the spelling tells."""
    while not VA_LIST.search(t.spelling):
        d = t.get_declaration()
        if d.kind == K.TYPEDEF_DECL:
            t = d.underlying_typedef_type
        elif t.kind == T.POINTER:
            t = t.get_pointee()
        elif t.kind in ARRAY_TYPES:
            t = t.element_type
        elif t.kind == T.FUNCTIONPROTO:  # a callback that gets one
            return any(map(is_va_list, t.argument_types()))
        else:
            return False
    return True


def fixed(t):
    """Blood refuses a typed pointer to CLong, CSize or COff, or to a struct that has one."""
    return Scalar(FIXED[t.kind], t.size) if isinstance(t, Scalar) and t.kind in FIXED else t


def anonymous(t) -> bool:
    """A member of this type has no name in C."""
    c = t.get_canonical()
    return c.kind == T.RECORD and bool(cindex.conf.lib.clang_Cursor_isAnonymousRecordDecl(c.get_declaration()))
