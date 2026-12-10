from film_capture import xmpmeta


def test_rotation_tags_roundtrip():
    for k in range(4):
        tags = xmpmeta.with_rotation(['holiday'], k)
        assert xmpmeta.rotation(tags) == k
        assert 'holiday' in tags


def test_with_rotation_replaces_the_old_tag():
    tags = xmpmeta.with_rotation(xmpmeta.with_rotation([], 1), 2)
    assert xmpmeta.rotation(tags) == 2
    assert len(tags) == 1


def test_negative_tag_is_case_insensitive():
    assert xmpmeta.is_negative(['Negative'])
    assert not xmpmeta.is_negative(['positive'])


def test_sidecar_path():
    assert xmpmeta.sidecar_path('a/capture_001.CR3') == 'a/capture_001.CR3.xmp'
