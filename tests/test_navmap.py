import pytest

from film_capture.navmap import from_display, to_display


@pytest.mark.parametrize('k', range(4))
def test_display_mapping_roundtrips(k):
    for u, v in [(0.0, 0.0), (0.25, 0.75), (1.0, 0.5)]:
        ud, vd = to_display(u, v, k)
        assert from_display(ud, vd, k) == pytest.approx((u, v))


def test_no_rotation_is_the_identity():
    assert to_display(0.3, 0.6, 0) == (0.3, 0.6)
