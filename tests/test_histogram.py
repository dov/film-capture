import numpy as np

from film_capture import histogram


def test_counts_cover_every_sampled_pixel():
    frame = np.full((100, 100, 3), 128, np.uint8)
    counts, low, high = histogram.compute(frame)
    assert counts.shape == (3, 256)
    assert (counts[:, 128] == counts.sum(axis=1)).all()
    assert low == 0.0 and high == 0.0


def test_clipping_is_reported_at_the_right_end():
    black = np.zeros((50, 50, 3), np.uint8)
    white = np.full((50, 50, 3), 255, np.uint8)
    assert histogram.compute(black)[1] == 1.0
    assert histogram.compute(white)[2] == 1.0
