# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Conservative cell search and distance predicates for Tidy Mesh welds."""

from fractions import Fraction
from math import floor, inf, nextafter

import numpy as np

# For float32 Blender coordinates and matrix entries, binary64 has ample
# exponent range for subtraction, the three-term dot products and their squares.
ROUND = np.finfo(np.float64).eps


def _cross(a, b):
    return tuple(a[i - 2] * b[i - 1] - a[i - 1] * b[i - 2] for i in range(3))


class WeldMetric:
    def __init__(self, linear, distance):
        self.linear = linear
        self.absolute = abs(linear)
        self.rows = [tuple(Fraction(float(term)) for term in row) for row in linear]
        distance = Fraction(distance)
        self.threshold = distance ** 2
        self.approx_threshold = float(self.threshold)
        a, b, c = self.rows
        cofactors = (_cross(b, c), _cross(c, a), _cross(a, b))
        determinant = sum(x * y for x, y in zip(a, cofactors[0]))
        if not determinant:
            raise ValueError("singular transform")
        # The inverse row 1-norm bounds the local displacement of a world
        # neighbour. Compute it exactly even for ill-conditioned matrices.
        self.width = tuple(nextafter(float(2 * distance *
                                           sum(map(abs, row)) / abs(determinant)), inf)
                           for row in zip(*cofactors))

    def cells(self, points):
        for point, quotient in zip(points, points / self.width):
            # Below this magnitude the division error is at most 1/8 cell.
            # A neighbour is at most half a cell away before those roundings.
            yield tuple(floor(value) if abs(value) < 2 ** 50 else
                        Fraction(float(coord)) // Fraction(width)
                        for coord, value, width in zip(point, quotient, self.width))

    def _exact(self, point, other):
        delta = [Fraction(float(q)) - Fraction(float(p)) for p, q in zip(point, other)]
        return sum(sum(a * b for a, b in zip(row, delta)) ** 2 for row in self.rows)

    def nearest_within(self, point, others):
        delta = others - point
        gaps = delta @ self.linear.T
        lengths = np.einsum("ij,ij->i", gaps, gaps)
        # A subtraction followed by a three-term dot has at most six
        # roundings along any error path. Bound them using the magnitudes
        # before subtraction so cancellation cannot hide input error.
        error = (8 * ROUND) * ((abs(others) + abs(point)) @ self.absolute.T)
        lower = np.maximum(0, abs(gaps) - error)
        upper = abs(gaps) + error
        # Include rounding in endpoint subtraction, squaring and summing.
        # Bracket the exact squared cutoff with floats. Inconclusive candidates use rationals.
        low = np.einsum("ij,ij->i", lower, lower) * (1 - 8 * ROUND)
        high = np.einsum("ij,ij->i", upper, upper) * (1 + 8 * ROUND)
        threshold = self.approx_threshold
        possible = np.flatnonzero(low <= nextafter(threshold, inf))
        for index in possible[np.argsort(lengths[possible], kind="stable")]:
            if high[index] < nextafter(threshold, -inf) or self._exact(point, others[index]) < self.threshold:
                return index
        return None
