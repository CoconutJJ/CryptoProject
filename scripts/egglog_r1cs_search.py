"""Experimental Egglog search over small groups of Circom R1CS rows."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
from itertools import combinations, permutations
import json
from pathlib import Path
import struct
from time import perf_counter

from egglog import EGraph, i64, relation, rule, ruleset, vars_
from egglog.deconstruct import get_callable_args


Form = dict[int, int]
Polynomial = dict[tuple[int, ...], int]
Row = tuple[Form, Form, Form]
MAX_WINDOWS, MAX_WINDOW_ROWS, MAX_TERMS, MAX_ROUNDS = 256, 4, 64, 8
MAX_COMBINATIONS = 2048
MAX_MULTI_SYSTEMS = 2048


def solve_cancellations(matrix, prime):
    """Solve a square system over the field, rejecting nonunique scales."""
    size = len(matrix)
    for column in range(size):
        pivot = next((i for i in range(column, size) if matrix[i][column]), None)
        if pivot is None:
            return None
        matrix[column], matrix[pivot] = matrix[pivot], matrix[column]
        inverse = pow(matrix[column][column], -1, prime)
        matrix[column] = [value * inverse % prime for value in matrix[column]]
        for row in range(size):
            if row != column and matrix[row][column]:
                scale = matrix[row][column]
                matrix[row] = [(value - scale * pivot_value) % prime
                               for value, pivot_value in zip(matrix[row], matrix[column])]
    return tuple(row[-1] for row in matrix)


def multi_combinations(windows, polys, prime, size, statistics):
    """Try sets of terms to cancel with `size - 1` simultaneous scales."""
    visited = set()
    trials = 0
    for window in windows:
        for target in window:
            for sources in combinations((row for row in window if row != target), size - 1):
                if (target, sources) in visited:
                    continue
                visited.add((target, sources))
                if len(visited) > MAX_MULTI_SYSTEMS or trials >= MAX_MULTI_SYSTEMS:
                    statistics["multi_budget_hits"] += 1
                    return
                source_forms = [polys[row] for row in sources]
                counts = defaultdict(int)
                for form in [polys[target], *source_forms]:
                    for term in form:
                        if term:
                            counts[term] += 1
                terms = sorted((term for term, count in counts.items() if count > 1),
                               key=lambda term: (-len(term), -counts[term], term))
                if sum(any(form.get(term) for term in terms) for form in source_forms) != len(sources):
                    continue
                for selected in combinations(terms, len(sources)):
                    if trials >= MAX_MULTI_SYSTEMS:
                        statistics["multi_budget_hits"] += 1
                        return
                    trials += 1
                    statistics["multi_systems"] += 1
                    matrix = [[form.get(term, 0) for form in source_forms] + [-polys[target].get(term, 0) % prime]
                              for term in selected]
                    if not any(row[-1] for row in matrix):
                        continue
                    scales = solve_cancellations(matrix, prime)
                    if scales and all(scales):
                        yield target, tuple(zip(sources, scales))


def combination_sources(combination):
    return zip(combination[1::2], combination[2::2], strict=True)


def add_scaled(target, source, scale, prime):
    for key, coefficient in source.items():
        value = (target.get(key, 0) + scale * coefficient) % prime
        if value:
            target[key] = value
        else:
            target.pop(key, None)


def multiply(left: Polynomial, right: Polynomial, prime: int) -> Polynomial:
    result = {}
    for x, a in left.items():
        for y, b in right.items():
            add_scaled(result, {tuple(sorted(x + y)): a}, b, prime)
    return result


def as_polynomial(form: Form) -> Polynomial:
    return {(wire,) if wire else (): coeff for wire, coeff in form.items()}


def polynomial(row: Row, prime: int) -> Polynomial:
    left, right, result = map(as_polynomial, row)
    value = multiply(left, right, prime)
    add_scaled(value, result, -1, prime)
    return value


def square_root(value: int, prime: int) -> int | None:
    """Tonelli–Shanks over the odd prime field used by Circom."""
    if value == 0:
        return 0
    if pow(value, (prime - 1) // 2, prime) != 1:
        return None
    odd, order = prime - 1, 0
    while odd % 2 == 0:
        odd //= 2
        order += 1
    nonresidue = 2
    while pow(nonresidue, (prime - 1) // 2, prime) == 1:
        nonresidue += 1
    step = pow(nonresidue, odd, prime)
    rest = pow(value, odd, prime)
    root = pow(value, (odd + 1) // 2, prime)
    while rest != 1:
        power, i = rest, 0
        while power != 1:
            power = power * power % prime
            i += 1
        adjustment = pow(step, 1 << (order - i - 1), prime)
        root = root * adjustment % prime
        step = adjustment * adjustment % prime
        rest = rest * step % prime
        order = i
    return root


def factor_quadratic(quad: Polynomial, prime: int) -> tuple[Form, Form] | None:
    wires = sorted({wire for term in quad for wire in term})
    pivot = next((wire for wire in wires if (wire, wire) in quad), wires[0])
    leading = quad.get((pivot, pivot), 0)
    cross = {(wire,): quad[tuple(sorted((pivot, wire)))]
             for wire in wires if wire != pivot and tuple(sorted((pivot, wire))) in quad}
    if not leading:
        # Q = x*L + R. With no x² term, one factor must be exactly L up to scale.
        other = next(iter(cross))[0]
        inverse = pow(cross[(other,)], -1, prime)
        left = {pivot: 1, other: quad.get((other, other), 0) * inverse % prime}
        for wire in wires:
            if wire not in left:
                term = tuple(sorted((other, wire)))
                left[wire] = (quad.get(term, 0) - cross.get((wire,), 0) * left[other]) * inverse % prime
        return ({wire: c for wire, c in left.items() if c}, {term[0]: c for term, c in cross.items()})

    # Q = a*x² + x*L + R. Factor via a linear square root of L² - 4*a*R.
    discriminant = multiply(cross, cross, prime)
    add_scaled(discriminant, {term: c for term, c in quad.items() if pivot not in term},
               -4 * leading, prime)
    root = {}
    if discriminant:
        diagonal = next((wire for wire in wires if (wire, wire) in discriminant), None)
        if diagonal is None:
            return None
        root_coefficient = square_root(discriminant[diagonal, diagonal], prime)
        if root_coefficient is None:
            return None
        root[(diagonal,)] = root_coefficient
        scale = pow(2 * root_coefficient, -1, prime)
        for wire in wires:
            if wire != diagonal:
                c = discriminant.get(tuple(sorted((diagonal, wire))), 0) * scale % prime
                if c:
                    root[(wire,)] = c
        if multiply(root, root, prime) != discriminant:
            return None
    left, right = {pivot: leading}, {pivot: 1}
    half, scaled_half = pow(2, -1, prime), pow(2 * leading, -1, prime)
    for wire in wires:
        if wire != pivot:
            a, b = cross.get((wire,), 0), root.get((wire,), 0)
            x, y = (a + b) * half % prime, (a - b) * scaled_half % prime
            if x:
                left[wire] = x
            if y:
                right[wire] = y
    return left, right


def rank_one(value: Polynomial, prime: int) -> Row | None:
    quadratic = {term: coeff for term, coeff in value.items() if len(term) == 2}
    factors = factor_quadratic(quadratic, prime) if quadratic else ({}, {})
    if factors is None:
        return None
    result = {term[0] if term else 0: -coeff % prime
              for term, coeff in value.items() if len(term) < 2}
    row = (*factors, result)
    return row if polynomial(row, prime) == value else None


def cancellations(pairs, polys):
    """Egglog joins nearby rows on the monomials that can cancel."""
    nearby = relation("nearby", i64, i64)
    coefficient = relation("monomial_coefficient", i64, i64, i64)
    cancellation = relation("cancellation", i64, i64, i64, i64)
    a, b, term, ac, bc = vars_("a b term ac bc", i64)
    graph = EGraph()
    graph.register(*(nearby(a, b) for a, b in sorted(pairs)))
    monomials, coefficients = {}, {}
    facts = []
    for row in sorted({row for pair in pairs for row in pair}):
        for monomial, c in sorted(polys[row].items()):
            if monomial:
                term_id = monomials.setdefault(monomial, len(monomials))
                coeff_id = coefficients.setdefault(c, len(coefficients))
                facts.append(coefficient(row, term_id, coeff_id))
    graph.register(*facts)
    graph.run(ruleset(rule(nearby(a, b), coefficient(a, term, ac), coefficient(b, term, bc))
                      .then(cancellation(a, b, ac, bc))))
    values = list(coefficients)
    matches = []
    for match in graph.function_values(cancellation):
        a, b, ac, bc = (arg.value for arg in get_callable_args(match))
        matches.append((a, b, values[ac], values[bc]))
    return sorted(matches)


def nonzeros(rows):
    return sum(len(form) for row in rows for form in row)


def used_wires(row):
    return set().union(*row) - {0}


def substitute(row, wire, replacement, prime):
    result = []
    for original in row:
        form = original.copy()
        scale = form.pop(wire, 0)
        if scale:
            add_scaled(form, replacement, scale, prime)
        result.append(form)
    return tuple(result)


@dataclass
class Move:
    window: tuple[int, ...]
    updates: dict[int, Row | None]
    reduction: tuple[int, int, int]
    combination: tuple[int, ...] | None
    eliminated: tuple[int, Polynomial] | None = None


def propose(rows, polys, window, target, value, combination, uses, first_internal, prime):
    replacement = rank_one(value, prime)
    if replacement is None:
        return
    if not value:
        yield Move(window, {target: None}, (1, 0, nonzeros([rows[target]])), combination)
        return
    saved = nonzeros([rows[target]]) - nonzeros([replacement])
    if saved > 0:
        yield Move(window, {target: replacement}, (0, 0, saved), combination)

    for base, _ in combination_sources(combination or ()):
        # Cancelling the last use of a private wire can make its original
        # quadratic definition redundant. Retain that definition as a witness map.
        for wire in sorted(used_wires(rows[target]) - used_wires(replacement)):
            base_poly = polys[base]
            coefficient = base_poly.get((wire,))
            if (wire < first_internal or uses[wire] != {target, base} or not coefficient or
                    any(len(term) == 2 and wire in term for term in base_poly)):
                continue
            removed = saved + nonzeros([rows[base]])
            if removed >= 0:
                scale = -pow(coefficient, -1, prime)
                expression = {term: c * scale % prime for term, c in base_poly.items()
                              if term != (wire,)}
                yield Move(window, {target: replacement, base: None}, (1, 1, removed),
                           combination, (wire, expression))

    if any(len(term) == 2 for term in value):
        return
    for (wire,), coeff in ((term, coeff) for term, coeff in value.items() if len(term) == 1):
        if wire < first_internal or not uses[wire].issubset(window):
            continue
        # Record an exact inverse for the removed witness coordinate.
        inverse = pow(coeff, -1, prime)
        expression = {term[0] if term else 0: -c * inverse % prime
                      for term, c in value.items() if term != (wire,)}
        updates = {row: substitute(rows[row], wire, expression, prime)
                   for row in uses[wire] if row != target}
        updates[target] = None
        saved = nonzeros(rows[row] for row in updates) - nonzeros(row for row in updates.values() if row)
        if saved >= 0:
            yield Move(window, updates, (1, 1, saved), combination, (wire, as_polynomial(expression)))


def witness_forward(witness, result):
    return [witness[wire] for wire in result["original_wire_ids"]]


def witness_reverse(witness, result, prime):
    original = dict(zip(result["original_wire_ids"], witness, strict=True))
    for wire, expression in reversed(result["eliminated"]):
        total = 0
        for term, coefficient in expression:
            value = int(coefficient)
            for dependency in term:
                value *= original[dependency]
            total += value
        original[wire] = total % prime
    return [original[i] for i in range(len(original))]


def optimize(rows, prime, wires, first_internal, *, window_rows=MAX_WINDOW_ROWS, combination_size=2):
    """Apply bounded, disjoint moves with a strict improvement in matrix cost."""
    if combination_size not in (2, 3, 4) or not combination_size <= window_rows <= 32:
        raise ValueError("combination size must be 2, 3, or 4 and window size must be between it and 32")
    active = dict(enumerate(rows))
    steps, eliminated = [], []
    statistics = {"pair_budget_hits": 0, "multi_budget_hits": 0, "multi_systems": 0}
    for _ in range(MAX_ROUNDS):
        uses = defaultdict(set)
        for index, row in active.items():
            for wire in used_wires(row):
                uses[wire].add(index)
        polys = {i: polynomial(row, prime) for i, row in active.items()
                 if len(row[0]) * len(row[1]) + len(row[2]) <= MAX_TERMS}
        windows = sorted({tuple(sorted(refs)) for wire, refs in uses.items()
                          if wire >= first_internal and len(refs) <= window_rows
                          and refs.issubset(polys)})[:MAX_WINDOWS]
        pairs = defaultdict(list)
        moves = []
        for window in windows:
            for pair in permutations(window, 2):
                pairs[pair].append(window)
            for target in window:
                if all(len(term) < 2 for term in polys[target]):
                    moves.extend(propose(active, polys, window, target, polys[target], None,
                                         uses, first_internal, prime))
        distinct = set()
        for target, base, ac, bc in cancellations(pairs, polys) if pairs else ():
            scale = -ac * pow(bc, -1, prime) % prime
            if (target, base, scale) in distinct:
                continue
            if len(distinct) == MAX_COMBINATIONS:
                statistics["pair_budget_hits"] += 1
                break
            distinct.add((target, base, scale))
            value = polys[target].copy()
            add_scaled(value, polys[base], scale, prime)
            for window in pairs[target, base]:
                moves.extend(propose(active, polys, window, target, value, (target, base, scale),
                                     uses, first_internal, prime))
        for size in range(3, combination_size + 1):
            seen = set()
            for target, sources in multi_combinations(windows, polys, prime, size, statistics):
                combination = (target, *(item for pair in sources for item in pair))
                if combination in seen:
                    continue
                seen.add(combination)
                value = polys[target].copy()
                for source, scale in sources:
                    add_scaled(value, polys[source], scale, prime)
                # Preserve every eligible window for this combination so that
                # elimination can account for uses outside the equation set.
                participating = {target, *(source for source, _ in sources)}
                for window in pairs[target, sources[0][0]]:
                    if participating.issubset(window):
                        moves.extend(propose(active, polys, window, target, value, combination,
                                             uses, first_internal, prime))
        if not moves:
            break
        changed = set()
        for move in sorted(moves, key=lambda move: move.reduction, reverse=True):
            if not changed.isdisjoint(move.window):
                continue
            changed.update(move.window)
            witness_map = None
            if move.eliminated:
                wire, expression = move.eliminated
                witness_map = (wire, sorted(expression.items()))
                eliminated.append(witness_map)
            steps.append({"combination": move.combination, "eliminated": witness_map,
                          "before": {i: active[i] for i in move.window},
                          "after": {i: move.updates.get(i, active[i]) for i in move.window}})
            for index, row in move.updates.items():
                if row is None:
                    del active[index]
                else:
                    active[index] = row
    removed = {wire for wire, _ in eliminated}
    remaining = [wire for wire in range(wires) if wire not in removed]
    compact = {wire: index for index, wire in enumerate(remaining)}
    return {"constraints": [tuple({compact[wire]: coeff for wire, coeff in form.items()} for form in row)
                            for row in active.values()],
            "original_wire_ids": remaining, "eliminated": eliminated, "steps": steps,
            "statistics": statistics}


def verify_trace(rows, result, prime, wires, first_internal):
    """Replay equivalence certificates over exact polynomials."""
    active = dict(enumerate(rows))
    removed = []
    for step in result["steps"]:
        before, after = step["before"], step["after"]
        if before.keys() != after.keys() or any(active.get(i) != row for i, row in before.items()):
            raise ValueError("rewrite trace does not match its source rows")
        forms = {i: polynomial(row, prime) for i, row in before.items()}
        if step["combination"]:
            target = step["combination"][0]
            sources = list(combination_sources(step["combination"]))
            if not sources or len({target, *(i for i, _ in sources)}) != len(sources) + 1:
                raise ValueError("row combination is noninvertible")
            for base, scale in sources:
                add_scaled(forms[target], forms[base], scale, prime)
        if step["eliminated"]:
            wire, terms = step["eliminated"]
            expression = dict(terms)
            if (wire < first_internal or any(wire in term for term in expression) or
                    any(wire in used_wires(row) for i, row in active.items() if i not in before)):
                raise ValueError("invalid witness elimination")
            # The eliminated variable has an unconditional, unique definition.
            # Reject a certificate that only shows the forward implication.
            definition = expression.copy()
            definition[(wire,)] = prime - 1
            if not any(form.get((wire,)) and after[i] is None and
                       multiply(definition, {(): -form[(wire,)] % prime}, prime) == form
                       for i, form in forms.items()):
                raise ValueError("eliminated wire lacks a unique definition")
            for i, form in forms.items():
                replaced = {}
                for term, coefficient in form.items():
                    monomial = {(): coefficient}
                    for variable in term:
                        factor = expression if variable == wire else {(variable,): 1}
                        monomial = multiply(monomial, factor, prime)
                    add_scaled(replaced, monomial, 1, prime)
                forms[i] = replaced
            removed.append((wire, terms))
        for i, row in after.items():
            if forms[i] != (polynomial(row, prime) if row is not None else {}):
                raise ValueError("rewritten row differs from its certified polynomial")
            if row is None:
                del active[i]
            else:
                active[i] = row

    eliminated = {wire for wire, _ in removed}
    expected = [wire for wire in range(wires) if wire not in eliminated]
    restored = [tuple({expected[wire]: coeff for wire, coeff in form.items()} for form in row)
                for row in result["constraints"]]
    if (result["eliminated"] != removed or result["original_wire_ids"] != expected or
            restored != list(active.values())):
        raise ValueError("optimized matrices or witness map differ from the rewrite trace")


def read_circom(r1cs_path):
    """Read the rows, prime, and boundary-wire counts of a Circom v1 R1CS."""
    with r1cs_path.open("rb") as stream:
        magic, version, number_of_sections = struct.unpack("<4sII", stream.read(12))
        if magic != b"r1cs" or version != 1:
            raise ValueError("expected a version 1 R1CS file")
        sections = {}
        size = r1cs_path.stat().st_size
        for _ in range(number_of_sections):
            kind, length = struct.unpack("<IQ", stream.read(12))
            if stream.tell() + length > size or kind in sections:
                raise ValueError("invalid R1CS section length or duplicate section")
            sections[kind] = (stream.tell(), length)
            stream.seek(length, 1)
        if not {1, 2}.issubset(sections):
            raise ValueError("missing R1CS header or constraints")
        start, length = sections[1]
        stream.seek(start)
        field_size, = struct.unpack("<I", stream.read(4))
        if not 1 <= field_size <= 128 or length != field_size + 32:
            raise ValueError("invalid R1CS field size")
        prime = int.from_bytes(stream.read(field_size), "little")
        wires, outputs, public, private, _, count = struct.unpack("<IIIIQI", stream.read(28))
        # Circom can remove private inputs during simplification while still
        # counting the source declarations in the header. Use a conservative
        # boundary, preserving any extra wires covered by those declarations.
        first_internal = min(wires, 1 + outputs + public + private)
        start, length = sections[2]
        if not (prime > 2 and prime % 2 and 1 + outputs + public <= wires and count * 12 <= length):
            raise ValueError("invalid R1CS header")
        stream.seek(start)
        end = start + length

        def read_form():
            entries, = struct.unpack("<I", stream.read(4))
            if stream.tell() + entries * (field_size + 4) > end:
                raise ValueError("truncated R1CS row")
            form = {}
            for _ in range(entries):
                wire, = struct.unpack("<I", stream.read(4))
                coefficient = int.from_bytes(stream.read(field_size), "little")
                if wire >= wires or coefficient >= prime or wire in form:
                    raise ValueError("invalid R1CS coefficient or wire index")
                if coefficient:
                    form[wire] = coefficient
            return form

        rows = [tuple(read_form() for _ in range(3)) for _ in range(count)]
        if stream.tell() != end:
            raise ValueError("unexpected data in R1CS constraint section")
    return rows, prime, wires, first_internal


def metrics(rows, wires):
    return {"rows": len(rows), "columns_including_one": wires, "nnz_total": nonzeros(rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("r1cs", type=Path)
    parser.add_argument("--output", type=Path, help="optimized matrices and rewrite trace")
    parser.add_argument("--summary-only", action="store_true", help="print metrics without writing matrices")
    parser.add_argument("--compiler-response", action="store_true",
                        help=argparse.SUPPRESS)
    parser.add_argument("--window-rows", type=int, default=MAX_WINDOW_ROWS)
    parser.add_argument("--combination-size", type=int, choices=(2, 3, 4), default=2)
    args = parser.parse_args()
    if args.compiler_response and not args.output:
        parser.error("compiler response requires --output")
    if not args.output and not args.summary_only:
        parser.error("pass --output or --summary-only")
    rows, prime, wires, first_internal = read_circom(args.r1cs)
    started = perf_counter()
    result = optimize(rows, prime, wires, first_internal, window_rows=args.window_rows,
                      combination_size=args.combination_size)
    verify_trace(rows, result, prime, wires, first_internal)
    if args.compiler_response:
        changed = bool(result["steps"])
        payload = {"changed": changed}
        if changed:
            payload["surviving_variables"] = result["original_wire_ids"]
            payload["rows"] = [
                [[[variable, str(coefficient)] for variable, coefficient in sorted(form.items())]
                 for form in row]
                for row in result["constraints"]
            ]
        args.output.write_text(json.dumps(payload) + "\n")
        return
    result.update(prime=str(prime), first_internal=first_internal,
                  before=metrics(rows, wires), after=metrics(result["constraints"], len(result["original_wire_ids"])))
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + "\n")
    summary = {key: result[key] for key in ("before", "after", "statistics")}
    summary.update(search_and_verify_seconds=round(perf_counter() - started, 3),
                   max_accepted_combination=max((1 + len(step["combination"]) // 2
                                                 for step in result["steps"] if step["combination"]), default=0))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
