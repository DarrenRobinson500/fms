"""Importing ROS occupancy grids (FMS-MAP-02)."""
import io
from unittest import mock

import numpy as np
from django.test import SimpleTestCase
from PIL import Image

from apps.map import grid
from apps.map.grid import FREE, OCCUPIED, UNKNOWN, Grid, GridError, normalise

from .helpers import pgm, ros_yaml


def cells(png):
    return np.asarray(Image.open(io.BytesIO(png)))


def image(values, fmt='PNG'):
    buf = io.BytesIO()
    Image.fromarray(np.array(values, dtype=np.uint8), mode='L').save(buf, format=fmt)
    return buf.getvalue()


class NormaliseTest(SimpleTestCase):

    def test_pixels_become_occupied_free_or_unknown_by_the_yaml_thresholds(self):
        out = normalise(ros_yaml(), image([[0, 254, 205, 50, 240]]))
        self.assertEqual(cells(out['png']).tolist(), [[OCCUPIED, FREE, UNKNOWN, OCCUPIED, FREE]])
        self.assertEqual((out['width_cells'], out['height_cells'], out['resolution_m']), (5, 1, 0.1))

    def test_negate_reverses_the_reading(self):
        out = normalise(ros_yaml().replace('negate: 0', 'negate: 1'), image([[0, 255]]))
        self.assertEqual(cells(out['png']).tolist(), [[FREE, OCCUPIED]])

    def test_a_pgm_from_map_saver_is_read(self):
        out = normalise(ros_yaml(origin=(-2.5, 1.0, 0.0)), pgm())
        self.assertEqual((out['width_cells'], out['height_cells']), (100, 60))
        self.assertEqual((out['origin_x_m'], out['origin_y_m']), (-2.5, 1.0))
        self.assertEqual(len(out['sha256']), 64)

    def test_problems_are_explained(self):
        cases = [
            ('resolution', 'image: a.pgm\norigin: [0, 0, 0]\n', image([[0]])),
            ('Resolution must be', ros_yaml(resolution=0), image([[0]])),
            ('Origin', ros_yaml().replace('origin: [0.0, 0.0, 0.0]', 'origin: [1, 2]'), image([[0]])),
            ('trinary', ros_yaml(mode='scale'), image([[0]])),
            ('Thresholds', ros_yaml().replace('free_thresh: 0.196', 'free_thresh: 0.9'), image([[0]])),
            ('cannot be read', ros_yaml(), b'not an image'),
            ('cannot be read', ': : not yaml [', image([[0]])),
        ]
        for message, yaml_text, img in cases:
            with self.subTest(message):
                with self.assertRaisesMessage(GridError, message):
                    normalise(yaml_text, img)

    def test_an_image_too_large_is_refused_before_it_is_decoded(self):
        with mock.patch.object(grid, 'MAX_CELLS', 99):
            with self.assertRaisesMessage(GridError, 'at most 99'):
                normalise(ros_yaml(), image([[0] * 10] * 10))


class GridLookupTest(SimpleTestCase):

    def setUp(self):
        self.grid = Grid(cells(normalise(ros_yaml(origin=(10.0, 20.0, 0.0)), pgm())['png']), 0.1, 10.0, 20.0, 0.0)

    def test_the_origin_is_the_bottom_left_cell(self):
        self.assertEqual(self.grid.cell(10.05, 20.05), (59, 0))
        self.assertEqual(self.grid.cell(19.95, 25.95), (0, 99))
        self.assertIsNone(self.grid.cell(9.99, 20.5))
        self.assertIsNone(self.grid.cell(15, 26.01))

    def test_walls_are_found_along_a_line(self):
        self.assertEqual(self.grid.value(15.05, 21), OCCUPIED)
        self.assertIsNotNone(self.grid.occupied_along(11, 21, 18, 21))  # through the middle wall
        self.assertIsNone(self.grid.occupied_along(11, 25, 18, 25))     # through the gap at the top

    def test_a_rotated_origin_is_followed(self):
        import math
        g = Grid(np.full((10, 20), FREE, dtype=np.uint8), 0.1, 0.0, 0.0, math.pi / 2)
        # Rotated a quarter turn: the grid's x axis runs up the site's y axis.
        self.assertEqual(g.cell(-0.05, 1.95), (9, 19))
        self.assertIsNone(g.cell(1.95, 0.05))
