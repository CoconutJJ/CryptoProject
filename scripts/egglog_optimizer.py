"""Bounded equality saturation of typed, pure field-expression DAGs.

JSON is the interface to the C++ MLIR pass. Inputs are never executable code.
Each request contains independent field groups; assertions are NOT unions.
Only unconditional commutative-ring identities are registered here.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from egglog import (
    BigInt, DagCostModel, EGraph, Expr, Vec, eq, function, i64,
    relation, rewrite, rule, ruleset, set_, vars_,
)
from egglog.deconstruct import get_callable_args, get_callable_fn


class Term(Expr):
    @classmethod
    def leaf(cls, identifier: i64) -> Term: ...

    @classmethod
    def num(cls, value: BigInt) -> Term: ...

    def __add__(self, other: Term) -> Term: ...

    def __mul__(self, other: Term) -> Term: ...

    def __neg__(self) -> Term: ...


@function
def known_constant(term: Term) -> BigInt: ...


def bigint(value: int | str) -> BigInt:
    return BigInt.from_string(str(value))


def estimate_auxiliaries(nodes, roots):
    """Estimate shared temporaries needed to fit one product per R1CS row."""
    reachable = set(roots)
    if not reachable:
        return 0
    for index in range(len(nodes) - 1, -1, -1):
        if index in reachable:
            reachable.update(nodes[index].get("args", ()))
    # Degree after cutting subexpressions into auxiliary wires. A row can
    # keep one quadratic product inline; any product used as a factor needs
    # its own wire so that each factor is linear.
    degrees = [0] * len(nodes)
    materialized = set()
    for index, node in enumerate(nodes):
        if index not in reachable:
            continue
        op = node["op"]
        if op in ("const", "leaf"):
            degree = int(op == "leaf")
        elif op == "neg":
            degree = degrees[node["args"][0]]
        else:
            lhs, rhs = node["args"]
            left, right = degrees[lhs], degrees[rhs]
            if op == "add":
                if left == right == 2:
                    materialized.add(lhs)
                degree = max(left, right)
            elif min(left, right) == 0:
                degree = max(left, right)
            else:
                if left == 2:
                    materialized.add(lhs)
                if right == 2:
                    materialized.add(rhs)
                degree = 2
        degrees[index] = degree
    return len(materialized)


def optimize_group(group: dict, options: dict) -> dict:
    modulus = int(group["modulus"]) if group.get("modulus") else None
    if modulus is not None and modulus < 2:
        raise ValueError("Invalid field modulus")
    normalize = (lambda n: n % modulus) if modulus else (lambda n: n)
    p = bigint(modulus) if modulus else None
    a, b, c, x = vars_("a b c x", Term)
    n, m = vars_("n m", BigInt)
    zero, one = Term.num(bigint(0)), Term.num(bigint(1))
    folded = (lambda value: (value % p + p) % p) if modulus else (lambda value: value)
    simplifications = ruleset(
        rewrite(a + zero).to(a), rewrite(zero + a).to(a),
        rewrite(a * one).to(a), rewrite(a * zero).to(zero),
        rewrite(a + -a).to(zero), rewrite(-a + a).to(zero),
        rewrite(-(-a)).to(a),
        rewrite(Term.num(n) + Term.num(m)).to(Term.num(folded(n + m))),
        rewrite(Term.num(n) * Term.num(m)).to(Term.num(folded(n * m))),
        rewrite(-Term.num(n)).to(Term.num(folded(BigInt(0) - n))),
        rule(eq(x).to(Term.num(n))).then(set_(known_constant(x)).to(n)),
    )
    r1cs_rewrites = ruleset(
        # A common factor fits two products into one row. Commuting products
        # exposes factors on either side and lets roots share swapped products.
        rewrite(a * b).to(b * a),
        rewrite(a * b + a * c).to(a * (b + c)),
        rewrite(a * b + -(a * c)).to(a * (b + -c)),
        rewrite(-(a * b) + a * c).to(a * (-b + c)),
        # Reassociate repeated factors to expose a shareable square, without
        # enumerating parenthesizations of arbitrary products.
        rewrite((a * b) * b).to(a * (b * b)),
        rewrite(a * -b).to(-(a * b)),
    )
    terms = []
    for node in group["nodes"]:
        op = node["op"]
        args = [terms[i] for i in node.get("args", [])]
        if op == "leaf":
            term = Term.leaf(int(node["leaf"]))
        elif op == "const":
            term = Term.num(bigint(normalize(int(node["value"]))))
        elif op == "add":
            term = args[0] + args[1]
        elif op == "sub":
            term = args[0] + -args[1]
        elif op == "mul":
            term = args[0] * args[1]
        elif op == "neg":
            term = -args[0]
        else:
            raise ValueError(f"Unsupported input operation: {op}")
        terms.append(term)
    original_roots = [terms[i] for i in group["roots"]]
    constraint_roots = group.get("constraint_roots", range(len(original_roots)))
    graph = EGraph()
    bundle = Vec[Term](*original_roots)
    graph.register(bundle)
    nonlinear_cost = int(options.get("nonlinear_cost", 1000))
    linear_cost = int(options.get("linear_cost", 1))
    if nonlinear_cost < 1 or linear_cost < 1:
        raise ValueError("Costs must be positive")

    def marginal(egraph, expression):
        fn = get_callable_fn(expression)
        if fn == Term.__mul__:
            args = get_callable_args(expression)
            constant = any(egraph.lookup_function_value(known_constant(arg)) is not None for arg in args)
            return linear_cost if constant else nonlinear_cost
        return linear_cost if fn in (Term.__add__, Term.__neg__) else 0

    cost = DagCostModel(marginal, 0)
    iterations = 0
    limit_hit = False
    for _ in range(int(options.get("iterations", 4))):
        report = graph.run(simplifications * 2 + r1cs_rewrites)
        iterations += 1
        if sum(size for _, size in graph.all_function_sizes()) > int(options.get("max_nodes", 30000)):
            limit_hit = True
            break
        if not report.updated:
            break
    graph.run(simplifications * 2)

    def encode(roots):
        nodes, memo, terms_seen = [], {}, {}

        def visit(term):
            # The source and extraction results are DAGs. Avoid traversing a
            # shared subexpression repeatedly (e.g. a long squaring chain).
            # RuntimeExpr.__eq__ builds an egglog fact; use its immutable
            # declaration for Python structural equality instead.
            declaration = term.__egg_typed_expr__
            if declaration in terms_seen:
                return terms_seen[declaration]
            fn = get_callable_fn(term)
            args = get_callable_args(term)
            if fn == Term.leaf:
                node = {"op": "leaf", "leaf": args[0].value}
                key = ("leaf", node["leaf"])
            elif fn == Term.num:
                node = {"op": "const", "value": str(normalize(args[0].value))}
                key = ("const", node["value"])
            else:
                op = {Term.__add__: "add", Term.__mul__: "mul", Term.__neg__: "neg"}[fn]
                children = [visit(arg) for arg in args]
                node = {"op": op, "args": children}
                key = (op, *children)
            if key not in memo:
                memo[key] = len(nodes)
                nodes.append(node)
            terms_seen[declaration] = memo[key]
            return memo[key]

        result_roots = [visit(root) for root in roots]
        constants, score = set(), 0
        for i, node in enumerate(nodes):
            if node["op"] == "const":
                constants.add(i)
            elif node["op"] == "mul":
                score += linear_cost if any(j in constants for j in node["args"]) else nonlinear_cost
            elif node["op"] in ("add", "neg"):
                score += linear_cost
        return {"nodes": nodes, "roots": result_roots, "score": score,
                "estimated_auxiliaries": estimate_auxiliaries(
                    nodes, (result_roots[i] for i in constraint_roots))}

    candidates = [encode(original_roots)]
    for mode in ("tree", "greedy-dag"):
        extracted = list(graph.extract(bundle, cost_model=cost, extractor=mode))
        # Ask egglog to check every extracted root against its original e-class.
        graph.check(*(eq(a).to(b) for a, b in zip(original_roots, extracted, strict=True)))
        candidates.append(encode(extracted))
    result = min(candidates, key=lambda candidate: (
        candidate["estimated_auxiliaries"], candidate["score"], len(candidate["nodes"])))
    result["statistics"] = {"iterations": iterations, "node_limit_hit": limit_hit,
                            "input_score": candidates[0]["score"], "output_score": result["score"],
                            "input_estimated_auxiliaries": candidates[0]["estimated_auxiliaries"]}
    return result


def discover_wire_shifts(problem):
    """Find wire + input, wire + constant, and their reassociations."""
    add = relation("affine_add", i64, i64, i64)
    wire = relation("private_wire", i64)
    input_value = relation("scalar_input", i64)
    constant = relation("offset_constant", i64)
    candidate = relation("wire_shift", i64, i64, i64, i64)
    root, inner, state, arg, literal = vars_("root inner state arg literal", i64)
    graph = EGraph()
    graph.register(*(wire(i) for i in problem["wires"]),
                   *(input_value(i) for i in problem["inputs"]),
                   *(constant(i) for i in problem["constants"]),
                   *(edge for r, a, b in problem["adds"] for edge in (add(r, a, b), add(r, b, a))))
    graph.run(ruleset(
        rule(add(root, state, arg), wire(state), input_value(arg)).then(candidate(root, state, arg, -1)),
        rule(add(root, state, literal), wire(state), constant(literal)).then(candidate(root, state, -1, literal)),
        rule(add(root, inner, literal), add(inner, state, arg), wire(state),
             input_value(arg), constant(literal)).then(candidate(root, state, arg, literal)),
        rule(add(root, inner, arg), add(inner, state, literal), wire(state),
             input_value(arg), constant(literal)).then(candidate(root, state, arg, literal)),
        rule(add(root, state, inner), add(inner, arg, literal), wire(state),
             input_value(arg), constant(literal)).then(candidate(root, state, arg, literal)),
    ))
    return sorted([arg.value for arg in get_callable_args(match)]
                  for match in graph.function_values(candidate))


def optimize(request: dict) -> dict:
    if "wire_shift_problem" in request:
        return {"wire_shifts": discover_wire_shifts(request["wire_shift_problem"])}
    return {"groups": [optimize_group(group, request.get("options", {})) for group in request["groups"]]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.write_text(json.dumps(optimize(json.loads(args.input.read_text()))))
    except Exception as error:
        print(f"egglog optimization failed: {error}", file=sys.stderr)
        raise SystemExit(1) from error
