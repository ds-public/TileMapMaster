import pytest

from tile_map_master.core.colors import canonical, hex_color, rgba
from tile_map_master.core.problem import Problem


@pytest.mark.parametrize("text, pixel, saved", [
    ("#80112233", [0x11, 0x22, 0x33, 0x80], "#80112233"),
    ("#112233", [0x11, 0x22, 0x33, 0xFF], "#FF112233"),
    ("#00abcdef", [0xAB, 0xCD, 0xEF, 0x00], "#00ABCDEF"),
    ("#000000", [0, 0, 0, 0xFF], "#FF000000"),
])
def test_reads_argb_and_writes_canonical(text, pixel, saved):
    assert rgba(text).tolist() == pixel
    assert canonical(text) == saved
    assert hex_color(pixel) == saved


@pytest.mark.parametrize("text", ["", "112233", "#123", "#1234567", "#GG112233", "#112233\n", "#112233445", None, 5])
def test_rejects_other_notations(text):
    with pytest.raises(Problem) as caught:
        canonical(text)
    assert caught.value.code == "INVALID_VALUE"
