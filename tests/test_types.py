import pytest

from lvmcp import lv_flat, types


@pytest.mark.parametrize("expr,csv", [
    ("DBL", "4,10"),
    ("i32", "4,3"),
    ("bool", "4,33"),
    ("string", "8,48,-1,-1"),
    ("DBL[]", "14,64,1,-1,-1,4,10"),
    ("I32[][]", "18,64,2,-1,-1,-1,-1,4,3"),
    ("cluster(DBL, I32)", "14,80,2,4,10,4,3"),
])
def test_type_descriptor_csv(expr, csv):
    assert types.descriptor(expr) == csv


def test_nested_type_round_trips_through_lv_flat():
    csv = types.descriptor("cluster(DBL[], bool, string)[]")
    td, end = lv_flat.parse_td(lv_flat.i16_bytes(csv), 0)
    assert td.kind() == "Array" and td.children[0].kind() == "Cluster"
    assert [c.kind() for c in td.children[0].children] == ["Array", "BOOL", "String"]
    assert end == len(lv_flat.i16_bytes(csv))


def test_unknown_type_rejected():
    with pytest.raises(ValueError, match="unknown type"):
        types.descriptor("float")

