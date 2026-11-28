"""LabVIEW type descriptors from a short type expression, for creating typed constants and controls.

Grammar: scalar (DBL SGL I8 I16 I32 I64 U8 U16 U32 U64 bool string path), `T[]` per array dimension, and
`cluster(T, T, ...)`, `enum(a, b, ...)`; e.g. `DBL[]`, `I32[][]`, `cluster(DBL[], bool, string)[]`.
Layout per LabVIEW's type descriptor docs: [size u16][code u16][info], no names.
"""
import struct

SCALAR = {"i8": 0x01, "i16": 0x02, "i32": 0x03, "i64": 0x04, "u8": 0x05, "u16": 0x06, "u32": 0x07,
          "u64": 0x08, "sgl": 0x09, "dbl": 0x0A, "bool": 0x21}
VARIABLE = 0xFFFFFFFF  # unbounded dimension


def _td(code: int, info: bytes = b"") -> bytes:
    return struct.pack(">HH", 4 + len(info), code) + info


def _split(body: str) -> list[str]:
    parts, depth, cur = [], 0, ""
    for ch in body:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return parts + [cur]


def _build(expr: str) -> bytes:
    e = expr.strip()
    dims = 0
    while e.endswith("[]"):
        e, dims = e[:-2].rstrip(), dims + 1
    low = e.lower()
    if dims:
        elem = _build(e)
        return _td(0x40, struct.pack(">H", dims) + struct.pack(">I", VARIABLE) * dims + elem)
    if low.startswith("cluster(") and low.endswith(")"):
        elems = [_build(p) for p in _split(e[8:-1])]
        return _td(0x50, struct.pack(">H", len(elems)) + b"".join(elems))
    if low.startswith("enum(") and low.endswith(")"):
        items = [p.strip().encode() for p in _split(e[5:-1])]
        if not all(items) or any(len(i) > 255 for i in items):
            raise ValueError(f"enum items must be 1-255 bytes: {expr!r}")
        info = struct.pack(">H", len(items)) + b"".join(bytes([len(i)]) + i for i in items)
        return _td(0x16, info + b"\0" * (len(info) % 2))  # U16 enum; descriptors are padded to even length
    if low in ("string", "path"):
        return _td(0x30 if low == "string" else 0x32, struct.pack(">I", VARIABLE))
    if low in SCALAR:
        return _td(SCALAR[low])
    raise ValueError(f"unknown type {expr!r}; use DBL, I32, bool, string, T[], cluster(T, ...), enum(a, b)")


def descriptor(expr: str) -> str:
    """The type as the comma-separated I16 list that getval/setval XML carries."""
    b = _build(expr)
    return ",".join(str(v) for v in struct.unpack(f">{len(b) // 2}h", b))



def tree(expr: str):
    """The type as an lv_flat descriptor tree (code, children)."""
    from lvmcp import lv_flat  # local import: only the tree needs the parser
    return lv_flat.parse_td(_build(expr), 0)[0]
