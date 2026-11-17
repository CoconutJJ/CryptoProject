// Exact additive and multiplicative recurrences for scalar LLZK loops.
#include "zkcompiler/Transforms/Passes.h"

#include "llzk/Dialect/Felt/IR/Ops.h"
#include "llzk/Util/DynamicAPIntHelper.h"

#include <mlir/Dialect/Arith/IR/Arith.h>
#include <mlir/Dialect/SCF/IR/SCF.h>
#include <mlir/IR/BuiltinOps.h>
#include <mlir/IR/Matchers.h>
#include <mlir/Pass/Pass.h>

#include <algorithm>
#include <memory>
#include <optional>

using namespace mlir;
using namespace llzk::felt;
using llvm::DynamicAPInt;

namespace {
/// Deferred invariant arithmetic. Analysis never inserts operations into the
/// IR.
struct Expr {
  enum Kind { Constant, Leaf, Add, Sub, Mul } kind;

  DynamicAPInt integer;
  Value value;
  std::shared_ptr<Expr> lhs, rhs;
};

using E = std::shared_ptr<Expr>;
/// c[k] is the kth forward difference at iteration entry zero:
/// v(t) = sum_k c[k] * binomial(t, k).
using Chain = SmallVector<E>;

/// Analyze one loop using bounded work and exact integer binomial coefficients.
class Summary {
public:
  Summary(scf::ForOp loop, unsigned maxDegree, unsigned maxNodes)
      : loop(loop), maxDegree(maxDegree), maxNodes(maxNodes),
        states(loop.getNumResults(), 0), chains(loop.getNumResults()),
        endpoints(loop.getNumResults()) {}

  bool analyze() {
    if (loop.getNumResults() == 0 || loop.getUnsignedCmp())
      return false;
    auto lb = integer(loop.getLowerBound());
    auto ub = integer(loop.getUpperBound());
    auto step = integer(loop.getStep());
    if (!lb || !ub || !step || *step <= 0)
      return false;
    tripCount = *ub <= *lb ? DynamicAPInt(0) : (*ub - *lb + *step - 1) / *step;

    // Honor the terminating IV increment as well as all body IVs. Restrict
    // index to the portable signed-32 range; fixed integers use their own
    // width.
    Type ivType = loop.getInductionVar().getType();
    unsigned width =
        ivType.isIndex() ? 32 : cast<IntegerType>(ivType).getWidth();
    DynamicAPInt lo(llvm::APInt::getSignedMinValue(width));
    DynamicAPInt hi(llvm::APInt::getSignedMaxValue(width));
    DynamicAPInt exit = *lb + tripCount * *step;
    if (*lb < lo || *lb > hi || *ub < lo || *ub > hi || *step > hi || exit > hi)
      return false;

    fieldType = dyn_cast<FeltType>(loop.getResult(0).getType());
    if (!fieldType)
      return false;
    for (Value result : loop.getResults())
      if (result.getType() != fieldType)
        return false;

    // The whitelist covers all body operations, including dead operations.
    // This deliberately retains assertions, casts, reads, calls, and effects.
    for (Operation &op : loop.getBody()->without_terminator()) {
      if (!isa<FeltConstantOp, AddFeltOp, SubFeltOp, MulFeltOp, NegFeltOp,
               arith::ConstantOp>(op))
        return false;
      if (!isa<arith::ConstantOp>(op))
        for (Type type : op.getResultTypes())
          if (type != fieldType)
            return false;
    }
    if (tripCount == 0)
      return true;
    for (unsigned i = 0; i < chains.size(); ++i)
      if (!solve(i) && !endpoints[i])
        return false;
    return true;
  }

  void rewrite() {
    SmallVector<Value> results;
    OpBuilder builder(loop);
    llvm::DenseMap<const Expr *, Value> emitted;
    if (tripCount == 0) {
      results.append(loop.getInitArgs().begin(), loop.getInitArgs().end());
    } else {
      // Keep every root alive while the pointer-keyed emission cache is used.
      SmallVector<E> expressions;
      for (unsigned i = 0; i < chains.size(); ++i) {
        if (endpoints[i]) {
          expressions.push_back(endpoints[i]);
          continue;
        }
        const Chain &chain = *chains[i];
        E result = constant(0);
        DynamicAPInt binomial(1);
        for (unsigned k = 0; k < chain.size(); ++k) {
          if (k > 0)
            binomial =
                binomial * (tripCount - DynamicAPInt(k - 1)) / DynamicAPInt(k);
          result = binary(Expr::Add, result,
                          binary(Expr::Mul, chain[k], constant(binomial)));
        }
        expressions.push_back(result);
      }
      for (E expression : expressions)
        results.push_back(emit(expression, builder, emitted));
    }
    loop->replaceAllUsesWith(results);
    loop.erase();
  }

private:
  scf::ForOp loop;
  unsigned maxDegree, maxNodes, work = 0;
  FeltType fieldType;
  DynamicAPInt tripCount;
  SmallVector<unsigned> states;
  SmallVector<std::optional<Chain>> chains;
  // Geometric sequences are not finite-degree additive chains. Keep their
  // exact endpoints separately; additive dependencies on them remain
  // unsupported.
  SmallVector<E> endpoints;
  llvm::DenseMap<Value, Chain> memo;

  static std::optional<DynamicAPInt> integer(Value value) {
    IntegerAttr attr;
    if (!matchPattern(value, m_Constant(&attr)))
      return std::nullopt;
    return DynamicAPInt(attr.getValue());
  }

  static E constant(const DynamicAPInt &n) {
    return std::make_shared<Expr>(Expr{Expr::Constant, n, {}, {}, {}});
  }

  static E constant(int64_t n) { return constant(DynamicAPInt(n)); }

  static bool is(E e, int64_t n) {
    return e->kind == Expr::Constant && e->integer == n;
  }

  static E binary(Expr::Kind kind, E lhs, E rhs) {
    if (lhs->kind == Expr::Constant && rhs->kind == Expr::Constant) {
      if (kind == Expr::Add)
        return constant(lhs->integer + rhs->integer);
      if (kind == Expr::Sub)
        return constant(lhs->integer - rhs->integer);
      // Do not evaluate arbitrary constant products here: repeated squaring
      // could require exponentially large host integers during analysis.
    }
    if ((kind == Expr::Add || kind == Expr::Sub) && is(rhs, 0))
      return lhs;
    if (kind == Expr::Add && is(lhs, 0))
      return rhs;
    if (kind == Expr::Mul) {
      if (is(lhs, 0) || is(rhs, 0))
        return constant(0);
      if (is(lhs, 1))
        return rhs;
      if (is(rhs, 1))
        return lhs;
    }
    return std::make_shared<Expr>(Expr{kind, {}, {}, lhs, rhs});
  }

  /// Solve triangular carried dependencies; a visiting node indicates a cycle.
  std::optional<Chain> solve(unsigned i) {
    if (states[i] == 2)
      return chains[i];
    if (states[i] == 3)
      return std::nullopt;
    if (states[i] == 1 || ++work > maxNodes || states.size() > 64)
      return std::nullopt;
    states[i] = 1;
    Value current = loop.getRegionIterArgs()[i];
    Value next =
        cast<scf::YieldOp>(loop.getBody()->getTerminator()).getOperand(i);
    auto initial = sequence(loop.getInitArgs()[i]);
    if (!initial)
      return std::nullopt;
    Chain chain = *initial;
    if (next != current) {
      if (auto mul = next.getDefiningOp<MulFeltOp>()) {
        Value factor;
        if (mul.getLhs() == current)
          factor = mul.getRhs();
        else if (mul.getRhs() == current)
          factor = mul.getLhs();
        auto ratio = factor ? sequence(factor) : std::nullopt;
        if (!ratio || ratio->size() != 1)
          return std::nullopt;
        // {initial, *, ratio}(T) = initial * ratio^T. Preserve sharing
        // between squares so degree lowering sees a logarithmic-size DAG.
        E power = constant(1), base = ratio->front();
        DynamicAPInt exponent = tripCount;
        while (exponent > 0) {
          if (++work > maxNodes)
            return std::nullopt;
          if (exponent % DynamicAPInt(2) != 0)
            power = binary(Expr::Mul, power, base);
          exponent /= DynamicAPInt(2);
          if (exponent > 0)
            base = binary(Expr::Mul, base, base);
        }
        endpoints[i] = binary(Expr::Mul, initial->front(), power);
        states[i] = 3;
        return std::nullopt;
      }
      Value delta;
      bool subtract = false;
      if (auto add = next.getDefiningOp<AddFeltOp>()) {
        if (add.getLhs() == current)
          delta = add.getRhs();
        else if (add.getRhs() == current)
          delta = add.getLhs();
      } else if (auto sub = next.getDefiningOp<SubFeltOp>()) {
        if (sub.getLhs() == current) {
          delta = sub.getRhs();
          subtract = true;
        }
      }
      if (!delta)
        return std::nullopt;
      auto increment = sequence(delta);
      if (!increment || increment->size() > maxDegree)
        return std::nullopt;
      for (E coefficient : *increment)
        chain.push_back(subtract ? binary(Expr::Sub, constant(0), coefficient)
                                 : coefficient);
    }
    states[i] = 2;
    chains[i] = chain;
    return chain;
  }

  /// Derive sequences structurally, never by sampling loop iterations.
  std::optional<Chain> sequence(Value value) {
    if (++work > maxNodes || value.getType() != fieldType)
      return std::nullopt;
    if (auto found = memo.find(value); found != memo.end())
      return found->second;
    if (loop.isDefinedOutsideOfLoop(value))
      return Chain{std::make_shared<Expr>(Expr{Expr::Leaf, {}, value, {}, {}})};
    if (auto arg = dyn_cast<BlockArgument>(value)) {
      if (arg.getOwner() == loop.getBody() && arg.getArgNumber() > 0)
        return solve(arg.getArgNumber() - 1);
      return std::nullopt;
    }
    Operation *op = value.getDefiningOp();
    if (auto c = dyn_cast<FeltConstantOp>(op))
      return Chain{constant(c.getValueAttr().getRawValue())};
    if (!isa<AddFeltOp, SubFeltOp, MulFeltOp, NegFeltOp>(op))
      return std::nullopt;
    auto lhs = sequence(op->getOperand(0));
    auto rhs = isa<NegFeltOp>(op) ? std::optional<Chain>(Chain{constant(0)})
                                  : sequence(op->getOperand(1));
    if (!lhs || !rhs)
      return std::nullopt;
    Chain result;
    if (isa<MulFeltOp>(op)) {
      if (lhs->size() != 1 && rhs->size() != 1)
        return std::nullopt;
      if (lhs->size() != 1)
        std::swap(lhs, rhs);
      for (E coefficient : *rhs)
        result.push_back(binary(Expr::Mul, lhs->front(), coefficient));
    } else {
      if (isa<NegFeltOp>(op))
        std::swap(lhs, rhs);
      unsigned count = std::max(lhs->size(), rhs->size());
      for (unsigned k = 0; k < count; ++k)
        result.push_back(binary(isa<AddFeltOp>(op) ? Expr::Add : Expr::Sub,
                                k < lhs->size() ? (*lhs)[k] : constant(0),
                                k < rhs->size() ? (*rhs)[k] : constant(0)));
    }
    memo[value] = result;
    return result;
  }

  Value emit(E e, OpBuilder &builder,
             llvm::DenseMap<const Expr *, Value> &cache) {
    if (auto found = cache.find(e.get()); found != cache.end())
      return found->second;
    Value value;
    Location loc = loop.getLoc();
    if (e->kind == Expr::Leaf) {
      value = e->value;
    } else if (e->kind == Expr::Constant) {
      value = FeltConstantOp::create(
          builder, loc,
          FeltConstAttr::get(builder.getContext(), e->integer, fieldType));
    } else {
      Value lhs = emit(e->lhs, builder, cache),
            rhs = emit(e->rhs, builder, cache);
      if (e->kind == Expr::Add)
        value = AddFeltOp::create(builder, loc, fieldType, lhs, rhs);
      else if (e->kind == Expr::Sub)
        value = SubFeltOp::create(builder, loc, fieldType, lhs, rhs);
      else
        value = MulFeltOp::create(builder, loc, fieldType, lhs, rhs);
    }
    cache[e.get()] = value;
    return value;
  }
};

/// Condense proven, effect-free, static field recurrences before
/// unrolling.
class CondenseLoopsPass
    : public PassWrapper<CondenseLoopsPass, OperationPass<ModuleOp>> {
public:
  MLIR_DEFINE_EXPLICIT_INTERNAL_INLINE_TYPE_ID(CondenseLoopsPass)
  CondenseLoopsPass() = default;

  CondenseLoopsPass(const CondenseLoopsPass &other) : PassWrapper(other) {}

  StringRef getArgument() const final { return "zk-cor-condense"; }

  StringRef getDescription() const final {
    return "Condense static additive and multiplicative LLZK recurrences";
  }

  void getDependentDialects(DialectRegistry &registry) const override {
    registry.insert<FeltDialect>();
  }

  void runOnOperation() override {
    SmallVector<scf::ForOp> loops;
    getOperation().walk<WalkOrder::PostOrder>(
        [&](scf::ForOp loop) { loops.push_back(loop); });
    for (scf::ForOp loop : loops) {
      Summary summary(loop, maxDegree, maxNodes);
      if (summary.analyze())
        summary.rewrite();
    }
  }

private:
  Option<unsigned> maxDegree{*this, "max-degree",
                             llvm::cl::desc("Maximum recurrence degree"),
                             llvm::cl::init(16)};
  Option<unsigned> maxNodes{*this, "max-nodes",
                            llvm::cl::desc("Maximum analysis work per loop"),
                            llvm::cl::init(4096)};
};
} // namespace

void zkcompiler::registerCoRPasses() { PassRegistration<CondenseLoopsPass>(); }
