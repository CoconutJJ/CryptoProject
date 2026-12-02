"""Tests for the standalone constraint search and its witness certificates."""

from itertools import product
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from egglog_r1cs_search import (metrics, optimize, polynomial, rank_one, verify_trace,
                                witness_forward, witness_reverse)


def satisfies(rows, witness, prime):
    def dot(form):
        return sum(c * witness[wire] for wire, c in form.items())

    return all((dot(a) * dot(b) - dot(c)) % prime == 0 for a, b, c in rows)


class SearchTests(unittest.TestCase):
    def test_eliminates_product_wire_and_preserves_projected_solutions(self):
        prime = 7
        # wire 5 = x*y, out = x*z + wire 5.
        rows = [({1: 1}, {2: 1}, {5: 1}), ({1: 1}, {3: 1}, {4: 1, 5: 6})]
        result = optimize(rows, prime, 6, 5)
        verify_trace(rows, result, prime, 6, 5)
        self.assertEqual(metrics(result["constraints"], len(result["original_wire_ids"])),
                         {"rows": 1, "columns_including_one": 5, "nnz_total": 4})
        for x, y, z in product(range(prime), repeat=3):
            out = x * (y + z) % prime
            original = [1, x, y, z, out, x * y % prime]
            compact = witness_forward(original, result)
            self.assertTrue(satisfies(result["constraints"], compact, prime))
            self.assertEqual(witness_reverse(compact, result, prime), original)
            compact[4] = (out + 1) % prime
            self.assertFalse(satisfies(result["constraints"], compact, prime))

        preserved = optimize(rows, prime, 6, 6)
        verify_trace(rows, preserved, prime, 6, 6)
        self.assertEqual(preserved["original_wire_ids"], list(range(6)))
        with self.assertRaisesRegex(ValueError, "invalid witness elimination"):
            verify_trace(rows, result, prime, 6, 6)

    def test_quadratic_cancellation_exposes_linear_elimination(self):
        prime = 7
        # Both rows contain x*y. Their difference uniquely defines wire 3.
        rows = [({1: 1}, {2: 1}, {3: 1}), ({1: 1}, {2: 1}, {3: 2, 2: 1})]
        result = optimize(rows, prime, 4, 3)
        verify_trace(rows, result, prime, 4, 3)
        self.assertEqual(len(result["constraints"]), 1)
        for x, y in product(range(prime), repeat=2):
            compact = [1, x, y]
            if satisfies(result["constraints"], compact, prime):
                self.assertTrue(satisfies(rows, witness_reverse(compact, result, prime), prime))
            for internal in range(prime):
                if satisfies(rows, compact + [internal], prime):
                    self.assertTrue(satisfies(result["constraints"], compact, prime))

    def test_wider_window_covers_all_uses_of_an_eliminated_wire(self):
        rows = [({}, {}, {10: 1, 1: 6})]
        rows.extend(({10: 1}, {source: 1}, {source + 4: 1}) for source in range(2, 6))
        narrow = optimize(rows, 7, 11, 10)
        wide = optimize(rows, 7, 11, 10, window_rows=8)
        verify_trace(rows, wide, 7, 11, 10)
        self.assertEqual(len(narrow["constraints"]), 5)
        self.assertEqual(len(wide["constraints"]), 4)
        self.assertEqual(len(wide["original_wire_ids"]), 10)

    def test_three_row_move_finds_additional_sparsity(self):
        rows = [({1: 1}, {4: 1, 2: 1, 5: 1, 3: 2}, {6: 2, 0: 3}),
                ({1: 1}, {3: 1, 5: 2}, {6: 1, 0: 1}),
                ({1: 1}, {3: 6, 2: 1}, {6: 1, 0: 6}),
                ({1: 1}, {2: 6, 5: 2, 4: 2}, {6: 1, 0: 5})]
        pairs = optimize(rows, 7, 7, 6)
        triples = optimize(rows, 7, 7, 6, combination_size=3)
        verify_trace(rows, triples, 7, 7, 6)
        self.assertTrue(any(len(step["combination"] or ()) == 5 for step in triples["steps"]))
        self.assertEqual(metrics(pairs["constraints"], 7)["nnz_total"], 19)
        self.assertEqual(metrics(triples["constraints"], 7)["nnz_total"], 15)

    def test_four_row_certificate_checks_all_sources(self):
        rows = [({1: 1}, {2: 2, 3: 6, 4: 6, 5: 6, 6: 1}, {7: 6, 0: 2}),
                ({1: 1}, {5: 1, 6: 6}, {7: 1, 0: 1}),
                ({1: 1}, {2: 6, 3: 1, 4: 6, 5: 1, 6: 2}, {7: 1, 0: 1}),
                ({1: 1}, {2: 6, 3: 6, 4: 2, 5: 2, 6: 2}, {7: 6, 0: 4})]
        result = optimize(rows, 7, 8, 7, combination_size=4)
        verify_trace(rows, result, 7, 8, 7)
        self.assertTrue(any(len(step["combination"] or ()) == 7 for step in result["steps"]))

    def test_rank_one_extraction_matches_original_polynomials(self):
        rng = random.Random(318)
        for prime in (7, 17, 97):
            for _ in range(40):
                row = tuple({wire: c for wire in range(5) if (c := rng.randrange(prime))}
                            for _ in range(3))
                value = polynomial(row, prime)
                extracted = rank_one(value, prime)
                self.assertIsNotNone(extracted)
                self.assertEqual(polynomial(extracted, prime), value)
        self.assertIsNone(rank_one({(1, 1): 1, (2, 2): 1, (3, 3): 1}, 7))


if __name__ == "__main__":
    unittest.main()
