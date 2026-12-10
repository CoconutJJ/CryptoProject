// Pure field peepholes and staged, multi-root egglog optimization before R1CS.
#include "zkcompiler/Transforms/Passes.h"

#include "llzk/Dialect/Array/IR/Ops.h"
#include "llzk/Dialect/Constrain/IR/Ops.h"
#include "llzk/Dialect/Felt/IR/Ops.h"
#include "llzk/Dialect/Function/IR/Ops.h"
#include "llzk/Dialect/Struct/IR/Ops.h"
#include "llzk/Transforms/LLZKTransformationPassPipelines.h"
#include "llzk/Util/DynamicAPIntHelper.h"
#include "llzk/Util/Field.h"
#include "llzk/Util/LLZKLayout.h"
#include "llzk/Util/SymbolHelper.h"
#include "r1cs/Transforms/TransformationPasses.h"

#include <mlir/Dialect/Arith/IR/Arith.h>
#include <mlir/IR/BuiltinOps.h>
#include <mlir/IR/Dominance.h>
#include <mlir/IR/Matchers.h>
#include <mlir/Pass/Pass.h>
#include <mlir/Pass/PassManager.h>
#include <mlir/Transforms/GreedyPatternRewriteDriver.h>
#include <mlir/Transforms/Passes.h>

#include <llvm/ADT/DenseSet.h>
#include <llvm/ADT/MapVector.h>
#include <llvm/ADT/ScopeExit.h>
#include <llvm/Support/FileSystem.h>
#include <llvm/Support/JSON.h>
#include <llvm/Support/MemoryBuffer.h>
#include <llvm/Support/Path.h>
#include <llvm/Support/Program.h>

#include <algorithm>
#include <utility>

using namespace mlir;
using namespace llzk::felt;
using llvm::DynamicAPInt;

namespace {
/// Only these total, pure operations belong in an arithmetic expression DAG.
bool isArithmetic(Operation *op) {
  return isa<FeltConstantOp, AddFeltOp, SubFeltOp, MulFeltOp, NegFeltOp>(op);
}

std::optional<DynamicAPInt> getConstantValue(Value value) {
  if (auto op = value.getDefiningOp<FeltConstantOp>())
    return op.getValueAttr().getReducedValueOrRaw();
  return std::nullopt;
}

bool isConstant(Value value, int64_t expected) {
  auto constant = getConstantValue(value);
  return constant && *constant == expected;
}

std::string formatInteger(const DynamicAPInt &value) {
  std::string result;
  llvm::raw_string_ostream(result) << value;
  return result;
}

// Directed field simplifications. Assertions never supply rewrite assumptions.

LogicalResult replaceWithConstant(Operation *op, DynamicAPInt value,
                                  PatternRewriter &rewriter) {
  auto type = cast<FeltType>(op->getResult(0).getType());
  if (type.hasField())
    value = type.getField().reduce(value);
  rewriter.replaceOpWithNewOp<FeltConstantOp>(
      op, FeltConstAttr::get(rewriter.getContext(), value, type));
  return success();
}

/// Fold an operation only when all its operands are field constants.
LogicalResult foldConstantArithmetic(Operation *op, PatternRewriter &rewriter) {
  auto lhs = getConstantValue(op->getOperand(0));
  if (!lhs)
    return failure();
  if (isa<NegFeltOp>(op))
    return replaceWithConstant(op, -*lhs, rewriter);

  auto rhs = getConstantValue(op->getOperand(1));
  if (!rhs)
    return failure();
  if (isa<AddFeltOp>(op))
    return replaceWithConstant(op, *lhs + *rhs, rewriter);
  if (isa<SubFeltOp>(op))
    return replaceWithConstant(op, *lhs - *rhs, rewriter);
  return replaceWithConstant(op, *lhs * *rhs, rewriter);
}

LogicalResult simplifyNegation(NegFeltOp op, PatternRewriter &rewriter) {
  auto inner = op.getOperand().getDefiningOp<NegFeltOp>();
  if (!inner)
    return failure();
  rewriter.replaceOp(op, inner.getOperand());
  return success();
}

bool areAdditiveInverses(Value lhs, Value rhs) {
  auto leftNegation = lhs.getDefiningOp<NegFeltOp>();
  auto rightNegation = rhs.getDefiningOp<NegFeltOp>();
  return (leftNegation && leftNegation.getOperand() == rhs) ||
         (rightNegation && rightNegation.getOperand() == lhs);
}

LogicalResult simplifyAddition(AddFeltOp op, PatternRewriter &rewriter) {
  Value lhs = op->getOperand(0), rhs = op->getOperand(1);
  if (areAdditiveInverses(lhs, rhs))
    return replaceWithConstant(op, DynamicAPInt(0), rewriter);
  if (isConstant(lhs, 0)) {
    rewriter.replaceOp(op, rhs);
    return success();
  }
  if (isConstant(rhs, 0)) {
    rewriter.replaceOp(op, lhs);
    return success();
  }
  return failure();
}

LogicalResult simplifySubtraction(SubFeltOp op, PatternRewriter &rewriter) {
  Value lhs = op->getOperand(0), rhs = op->getOperand(1);
  if (lhs == rhs)
    return replaceWithConstant(op, DynamicAPInt(0), rewriter);
  if (isConstant(rhs, 0)) {
    rewriter.replaceOp(op, lhs);
    return success();
  }
  if (isConstant(lhs, 0)) {
    rewriter.replaceOpWithNewOp<NegFeltOp>(op, op->getResult(0).getType(), rhs);
    return success();
  }
  return failure();
}

LogicalResult simplifyMultiplication(MulFeltOp op, PatternRewriter &rewriter) {
  Value lhs = op->getOperand(0), rhs = op->getOperand(1);
  if (isConstant(lhs, 0) || isConstant(rhs, 0))
    return replaceWithConstant(op, DynamicAPInt(0), rewriter);
  if (isConstant(lhs, 1)) {
    rewriter.replaceOp(op, rhs);
    return success();
  }
  if (isConstant(rhs, 1)) {
    rewriter.replaceOp(op, lhs);
    return success();
  }
  return failure();
}

struct FieldPeephole : RewritePattern {
  explicit FieldPeephole(MLIRContext *context)
      : RewritePattern(MatchAnyOpTypeTag(), 1, context) {}

  LogicalResult matchAndRewrite(Operation *op,
                                PatternRewriter &rewriter) const override {
    if (!isArithmetic(op) || isa<FeltConstantOp>(op))
      return failure();
    if (succeeded(foldConstantArithmetic(op, rewriter)))
      return success();
    if (auto negation = dyn_cast<NegFeltOp>(op))
      return simplifyNegation(negation, rewriter);
    if (auto addition = dyn_cast<AddFeltOp>(op))
      return simplifyAddition(addition, rewriter);
    if (auto subtraction = dyn_cast<SubFeltOp>(op))
      return simplifySubtraction(subtraction, rewriter);
    return simplifyMultiplication(cast<MulFeltOp>(op), rewriter);
  }
};

// Collect and serialize arithmetic expressions, keeping opaque SSA leaves.

StringRef getArithmeticName(Operation *op) {
  if (isa<AddFeltOp>(op))
    return "add";
  if (isa<SubFeltOp>(op))
    return "sub";
  if (isa<MulFeltOp>(op))
    return "mul";
  assert(isa<NegFeltOp>(op));
  return "neg";
}

/// One field type in one straight-line block. Roots are arithmetic results
/// consumed outside the DAG; rootUses are the precise operands to replace.
struct ExpressionGroup {
  FeltType type;
  Block *block;
  llvm::json::Array nodes;
  llvm::DenseMap<Value, unsigned> nodeIds;
  SmallVector<Value> leaves;
  SmallVector<Value> roots;
  SmallVector<SmallVector<OpOperand *>> rootUses;

  unsigned importValue(Value value) {
    if (auto found = nodeIds.find(value); found != nodeIds.end())
      return found->second;
    llvm::json::Object node = encodeValue(value);
    unsigned id = nodes.size();
    nodes.push_back(std::move(node));
    nodeIds[value] = id;
    return id;
  }

  llvm::json::Object encodeValue(Value value) {
    Operation *op = value.getDefiningOp();
    if (!op || op->getBlock() != block || !isArithmetic(op) ||
        value.getType() != type)
      return encodeLeaf(value);
    if (auto constant = dyn_cast<FeltConstantOp>(op))
      return llvm::json::Object{
          {"op", "const"},
          {"value",
           formatInteger(constant.getValueAttr().getReducedValueOrRaw())}};
    return encodeArithmetic(op);
  }

  llvm::json::Object encodeLeaf(Value value) {
    unsigned id = leaves.size();
    leaves.push_back(value);
    return llvm::json::Object{{"op", "leaf"},
                              {"leaf", static_cast<int64_t>(id)}};
  }

  llvm::json::Object encodeArithmetic(Operation *op) {
    llvm::json::Array operands;
    for (Value operand : op->getOperands())
      operands.push_back(static_cast<int64_t>(importValue(operand)));
    return llvm::json::Object{{"op", getArithmeticName(op)},
                              {"args", std::move(operands)}};
  }

  void addRoot(Value value, SmallVector<OpOperand *> uses) {
    roots.push_back(value);
    rootUses.push_back(std::move(uses));
    importValue(value);
  }

  bool fitsRankOneRows() const {
    if (!llvm::all_of(rootUses, [](const auto &uses) {
          return llvm::all_of(uses, [](OpOperand *use) {
            return isa<llzk::constrain::EmitEqualityOp>(use->getOwner());
          });
        }))
      return false;
    SmallVector<unsigned> degrees;
    for (const auto &node : nodes) {
      const auto &object = *node.getAsObject();
      StringRef op = *object.getString("op");
      unsigned degree = op == "leaf" ? 1 : 0;
      if (const auto *args = object.getArray("args")) {
        degree = degrees[*args->front().getAsInteger()];
        if (args->size() == 2) {
          unsigned right = degrees[*args->back().getAsInteger()];
          if (op == "mul") {
            degree += right;
          } else {
            if (degree == 2 && right == 2)
              return false;
            degree = std::max(degree, right);
          }
        }
      }
      if (degree > 2)
        return false;
      degrees.push_back(degree);
    }
    return true;
  }

  llvm::json::Object serialize() {
    llvm::json::Array rootIds;
    llvm::json::Array constraintRoots;
    for (auto [index, root] : llvm::enumerate(roots)) {
      rootIds.push_back(static_cast<int64_t>(nodeIds.lookup(root)));
      if (llvm::any_of(rootUses[index], [](OpOperand *use) {
            return isa<llzk::constrain::EmitEqualityOp>(use->getOwner());
          }))
        constraintRoots.push_back(static_cast<int64_t>(index));
    }
    return llvm::json::Object{
        {"modulus",
         type.hasField() ? formatInteger(type.getField().prime()) : ""},
        {"nodes", std::move(nodes)},
        {"roots", std::move(rootIds)},
        {"constraint_roots", std::move(constraintRoots)}};
  }
};

using ExpressionGroups = SmallVector<std::unique_ptr<ExpressionGroup>>;

/// Uses inside the same arithmetic DAG are rebuilt through their roots instead.
SmallVector<OpOperand *> collectExternalUses(Value value, Block &block) {
  SmallVector<OpOperand *> uses;
  for (OpOperand &use : value.getUses())
    if (!isArithmetic(use.getOwner()) || use.getOwner()->getBlock() != &block)
      uses.push_back(&use);
  return uses;
}

void collectBlockExpressions(Block &block, ExpressionGroups &groups) {
  if (llvm::any_of(block,
                   [](Operation &op) { return op.getNumRegions() != 0; }))
    return;

  llvm::MapVector<Type, ExpressionGroup *> groupsByType;
  for (Operation &op : block) {
    if (!isArithmetic(&op))
      continue;
    Value result = op.getResult(0);
    auto uses = collectExternalUses(result, block);
    if (uses.empty())
      continue;

    auto type = cast<FeltType>(result.getType());
    ExpressionGroup *&group = groupsByType[type];
    if (!group) {
      auto owned = std::make_unique<ExpressionGroup>();
      owned->type = type;
      owned->block = &block;
      group = owned.get();
      groups.push_back(std::move(owned));
    }
    group->addRoot(result, std::move(uses));
  }
}

ExpressionGroups collectExpressions(ModuleOp module) {
  ExpressionGroups groups;
  module.walk([&](llzk::function::FuncDefOp function) {
    // Preserve the witness program. Degree lowering reconstructs auxiliary
    // assignments from the independently optimized constraint expressions.
    if (function.isStructCompute())
      return;
    for (Block &block : function.getBody())
      collectBlockExpressions(block, groups);
  });
  return groups;
}

// Parse and validate extracted DAGs before rebuilding any of their IR.

struct ExtractedNode {
  std::string operation;
  DynamicAPInt constant;
  unsigned leafIndex = 0;
  SmallVector<unsigned> operands;
};

using LeafSet = llvm::SmallDenseSet<unsigned>;

struct ExtractedGraph {
  SmallVector<ExtractedNode> nodes;
  SmallVector<unsigned> roots;
  SmallVector<LeafSet> leafDependencies;
};

std::optional<unsigned> getIndex(const llvm::json::Value *value, size_t bound) {
  auto index = value ? value->getAsInteger() : std::nullopt;
  if (!index || *index < 0 || static_cast<uint64_t>(*index) >= bound)
    return std::nullopt;
  return static_cast<unsigned>(*index);
}

LogicalResult parseLeaf(const llvm::json::Object &object, size_t leafCount,
                        ExtractedNode &node, Operation *diagnostic) {
  auto index = getIndex(object.get("leaf"), leafCount);
  if (!index)
    return diagnostic->emitError("invalid egglog leaf");
  node.leafIndex = *index;
  return success();
}

LogicalResult parseConstant(const llvm::json::Object &object,
                            ExtractedNode &node, Operation *diagnostic) {
  auto value = object.getString("value");
  if (!value)
    return diagnostic->emitError("invalid egglog constant");
  auto parsed = llzk::parseDynamicAPInt(*value);
  if (!parsed) {
    llvm::consumeError(parsed.takeError());
    return diagnostic->emitError("invalid egglog integer");
  }
  node.constant = *parsed;
  return success();
}

LogicalResult parseOperands(const llvm::json::Object &object, size_t nodeCount,
                            ExtractedNode &node, Operation *diagnostic) {
  auto *operands = object.getArray("args");
  unsigned arity = node.operation == "neg" ? 1 : 2;
  if ((node.operation != "add" && node.operation != "mul" &&
       node.operation != "neg") ||
      !operands || operands->size() != arity)
    return diagnostic->emitError("invalid egglog operation");

  for (const auto &operand : *operands) {
    auto index = getIndex(&operand, nodeCount);
    if (!index)
      return diagnostic->emitError("egglog result is not a topological DAG");
    node.operands.push_back(*index);
  }
  return success();
}

FailureOr<ExtractedNode> parseNode(const llvm::json::Value &value,
                                   size_t leafCount, size_t nodeCount,
                                   Operation *diagnostic) {
  auto *object = value.getAsObject();
  if (!object || !object->getString("op")) {
    diagnostic->emitError("invalid egglog node");
    return failure();
  }

  ExtractedNode node;
  node.operation = object->getString("op")->str();
  LogicalResult parsed = failure();
  if (node.operation == "leaf")
    parsed = parseLeaf(*object, leafCount, node, diagnostic);
  else if (node.operation == "const")
    parsed = parseConstant(*object, node, diagnostic);
  else
    parsed = parseOperands(*object, nodeCount, node, diagnostic);
  if (failed(parsed))
    return failure();
  return node;
}

/// Children precede parents, so their transitive leaf sets are already known.
LeafSet collectLeafDependencies(const ExtractedNode &node,
                                ArrayRef<LeafSet> previousDependencies) {
  LeafSet leaves;
  if (node.operation == "leaf")
    leaves.insert(node.leafIndex);
  for (unsigned operand : node.operands)
    for (unsigned leaf : previousDependencies[operand])
      leaves.insert(leaf);
  return leaves;
}

LogicalResult parseRoots(const llvm::json::Array &roots, ExtractedGraph &graph,
                         Operation *diagnostic) {
  for (const auto &value : roots) {
    auto index = getIndex(&value, graph.nodes.size());
    if (!index)
      return diagnostic->emitError("invalid extracted root");
    graph.roots.push_back(*index);
  }
  return success();
}

FailureOr<ExtractedGraph> parseGraph(const llvm::json::Object &output,
                                     const ExpressionGroup &group,
                                     Operation *diagnostic) {
  auto *nodes = output.getArray("nodes");
  auto *roots = output.getArray("roots");
  if (!nodes || !roots || roots->size() != group.roots.size()) {
    diagnostic->emitError("invalid egglog result roots");
    return failure();
  }

  ExtractedGraph graph;
  for (const auto &value : *nodes) {
    auto node =
        parseNode(value, group.leaves.size(), graph.nodes.size(), diagnostic);
    if (failed(node))
      return failure();
    graph.leafDependencies.push_back(
        collectLeafDependencies(*node, graph.leafDependencies));
    graph.nodes.push_back(std::move(*node));
  }
  if (failed(parseRoots(*roots, graph, diagnostic)))
    return failure();
  return graph;
}

LogicalResult validateRootDominance(const ExpressionGroup &group,
                                    const ExtractedGraph &graph,
                                    DominanceInfo &dominance,
                                    Operation *diagnostic) {
  for (auto [index, root] : llvm::enumerate(graph.roots))
    for (OpOperand *use : group.rootUses[index])
      for (unsigned leaf : graph.leafDependencies[root])
        if (!dominance.dominates(group.leaves[leaf], use->getOwner()))
          return diagnostic->emitError(
              "extracted leaf does not dominate its use");
  return success();
}

/// Rebuild a validated DAG at its uses. A cached expression is shared only
/// when it dominates the new use; original operations survive until cleanup.
class ExpressionMaterializer {
public:
  ExpressionMaterializer(const ExpressionGroup &group,
                         const ExtractedGraph &graph, DominanceInfo &dominance)
      : group(group), graph(graph), dominance(dominance),
        cache(graph.nodes.size()) {}

  void replaceRootUses() {
    for (auto [index, root] : llvm::enumerate(graph.roots))
      for (OpOperand *use : group.rootUses[index])
        use->set(emit(root, use->getOwner()));
  }

private:
  Value emit(unsigned id, Operation *at) {
    if (cache[id] && dominance.dominates(cache[id], at))
      return cache[id];
    return cache[id] = emitNode(graph.nodes[id], at);
  }

  Value emitNode(const ExtractedNode &node, Operation *at) {
    if (node.operation == "leaf")
      return group.leaves[node.leafIndex];

    OpBuilder builder(at);
    Location location = at->getLoc();
    if (node.operation == "const")
      return FeltConstantOp::create(
          builder, location,
          FeltConstAttr::get(builder.getContext(), node.constant, group.type));

    Value lhs = emit(node.operands[0], at);
    if (node.operation == "neg")
      return NegFeltOp::create(builder, location, group.type, lhs);
    Value rhs = emit(node.operands[1], at);
    if (node.operation == "add")
      return AddFeltOp::create(builder, location, group.type, lhs, rhs);
    return MulFeltOp::create(builder, location, group.type, lhs, rhs);
  }

  const ExpressionGroup &group;
  const ExtractedGraph &graph;
  DominanceInfo &dominance;
  SmallVector<Value> cache;
};

LogicalResult applyWorkerResponse(ModuleOp module, ExpressionGroups &groups,
                                  const llvm::json::Value &response) {
  auto *object = response.getAsObject();
  auto *outputs = object ? object->getArray("groups") : nullptr;
  if (!outputs || outputs->size() != groups.size())
    return module.emitError("invalid egglog group count");

  DominanceInfo dominance(module);
  for (auto [index, group] : llvm::enumerate(groups)) {
    auto *output = (*outputs)[index].getAsObject();
    if (!output)
      return failure();
    auto graph = parseGraph(*output, *group, module);
    if (failed(graph) ||
        failed(validateRootDominance(*group, *graph, dominance, module)))
      return failure();
    ExpressionMaterializer(*group, *graph, dominance).replaceRootUses();
  }
  return success();
}

// Exchange JSON with the worker in a temporary directory. The subprocess
// keeps egglog's runtime separate from MLIR's LLVM libraries.

struct EgglogOptions {
  std::string python;
  std::string worker;
  unsigned iterations;
  unsigned maxNodes;
  unsigned timeout;
  unsigned nonlinearCost;
  unsigned linearCost;
};

LogicalResult validateOptions(const EgglogOptions &options,
                              Operation *diagnostic) {
  if (!options.timeout || !options.maxNodes || !options.nonlinearCost ||
      !options.linearCost)
    return diagnostic->emitError(
        "egglog timeout, max-nodes, and costs must be positive");
  return success();
}

LogicalResult validateInputBudgets(const ExpressionGroups &groups,
                                   unsigned maxNodes, Operation *diagnostic) {
  for (const auto &group : groups)
    if (group->nodes.size() > maxNodes)
      return diagnostic->emitError("egglog input exceeds max-nodes; partition "
                                   "the circuit or raise the limit");
  return success();
}

llvm::json::Object createWorkerRequest(ExpressionGroups &groups,
                                       const EgglogOptions &options) {
  llvm::json::Array inputs;
  for (auto &group : groups)
    inputs.push_back(group->serialize());
  return llvm::json::Object{
      {"groups", std::move(inputs)},
      {"options",
       llvm::json::Object{
           {"iterations", static_cast<int64_t>(options.iterations)},
           {"max_nodes", static_cast<int64_t>(options.maxNodes)},
           {"nonlinear_cost", static_cast<int64_t>(options.nonlinearCost)},
           {"linear_cost", static_cast<int64_t>(options.linearCost)}}}};
}

std::string getFilePath(StringRef directory, StringRef name) {
  llvm::SmallString<128> path(directory);
  llvm::sys::path::append(path, name);
  return path.str().str();
}

LogicalResult writeWorkerRequest(StringRef path, llvm::json::Object request,
                                 Operation *diagnostic) {
  std::error_code error;
  llvm::raw_fd_ostream file(path, error);
  if (error)
    return diagnostic->emitError("cannot write egglog request");
  file << llvm::json::Value(std::move(request));
  return success();
}

LogicalResult executeWorker(const EgglogOptions &options, StringRef input,
                            StringRef output, Operation *diagnostic) {
  auto executable = llvm::sys::findProgramByName(options.python);
  if (!executable)
    return diagnostic->emitError(
        "egglog Python not found; install requirements.txt and set python=...");

  SmallVector<StringRef> arguments{*executable, options.worker, input, output};
  int status = llvm::sys::ExecuteAndWait(*executable, arguments, std::nullopt,
                                         {}, options.timeout);
  if (status != 0)
    return diagnostic->emitError()
           << "egglog worker failed (status " << status
           << "); check requirements.txt, worker path, or timeout";
  return success();
}

FailureOr<llvm::json::Value> readWorkerResponse(StringRef path,
                                                Operation *diagnostic) {
  auto buffer = llvm::MemoryBuffer::getFile(path);
  if (!buffer) {
    diagnostic->emitError("cannot read egglog response");
    return failure();
  }
  auto parsed = llvm::json::parse((*buffer)->getBuffer());
  if (!parsed) {
    llvm::consumeError(parsed.takeError());
    diagnostic->emitError("invalid egglog response JSON");
    return failure();
  }
  return std::move(*parsed);
}

FailureOr<llvm::json::Value> runWorker(llvm::json::Object request,
                                       const EgglogOptions &options,
                                       Operation *diagnostic) {
  llvm::SmallString<128> directory;
  if (auto error =
          llvm::sys::fs::createUniqueDirectory("llzk-egglog", directory)) {
    diagnostic->emitError()
        << "cannot create egglog temporary directory: " << error.message();
    return failure();
  }
  auto cleanup =
      llvm::scope_exit([&] { llvm::sys::fs::remove_directories(directory); });
  std::string input = getFilePath(directory, "input.json");
  std::string output = getFilePath(directory, "output.json");
  if (failed(writeWorkerRequest(input, std::move(request), diagnostic)) ||
      failed(executeWorker(options, input, output, diagnostic)))
    return failure();
  return readWorkerResponse(output, diagnostic);
}

// Pass entry points describe the stages; helpers above implement each stage.

class PeepholePass : public PassWrapper<PeepholePass, OperationPass<ModuleOp>> {
public:
  MLIR_DEFINE_EXPLICIT_INTERNAL_INLINE_TYPE_ID(PeepholePass)
  StringRef getArgument() const final { return "zk-field-peephole"; }
  StringRef getDescription() const final {
    return "Simplify pure field arithmetic with ring identities";
  }
  void runOnOperation() override {
    RewritePatternSet patterns(&getContext());
    patterns.add<FieldPeephole>(&getContext());
    if (failed(applyPatternsGreedily(getOperation(), std::move(patterns))))
      signalPassFailure();
  }
};

class EgglogPass : public PassWrapper<EgglogPass, OperationPass<ModuleOp>> {
public:
  MLIR_DEFINE_EXPLICIT_INTERNAL_INLINE_TYPE_ID(EgglogPass)
  EgglogPass() = default;
  explicit EgglogPass(bool skipRankOne) : skipRankOne(skipRankOne) {}
  EgglogPass(const EgglogPass &other)
      : PassWrapper(other), skipRankOne(other.skipRankOne) {}
  StringRef getArgument() const final { return "zk-egglog-opt"; }
  StringRef getDescription() const final {
    return "Optimize pure field DAGs with egglog equality saturation";
  }
  void runOnOperation() override {
    ModuleOp module = getOperation();
    EgglogOptions options = getWorkerOptions();
    if (failed(validateOptions(options, module)))
      return signalPassFailure();

    ExpressionGroups groups = collectExpressions(module);
    if (skipRankOne)
      llvm::erase_if(
          groups, [](const auto &group) { return group->fitsRankOneRows(); });
    if (groups.empty())
      return;
    if (failed(validateInputBudgets(groups, options.maxNodes, module)))
      return signalPassFailure();

    auto response =
        runWorker(createWorkerRequest(groups, options), options, module);
    if (failed(response) ||
        failed(applyWorkerResponse(module, groups, *response)))
      signalPassFailure();
  }

private:
  bool skipRankOne = false;

  EgglogOptions getWorkerOptions() const {
    return {python,  worker,        iterations, maxNodes,
            timeout, nonlinearCost, linearCost};
  }

  Option<std::string> python{*this, "python",
                             llvm::cl::desc("Python with egglog installed"),
                             llvm::cl::init(ZK_EGGLOG_PYTHON)};
  Option<std::string> worker{*this, "worker",
                             llvm::cl::desc("egglog JSON worker"),
                             llvm::cl::init(ZK_EGGLOG_WORKER)};
  Option<unsigned> iterations{*this, "iterations",
                              llvm::cl::desc("Saturation round limit"),
                              llvm::cl::init(4)};
  Option<unsigned> maxNodes{
      *this, "max-nodes",
      llvm::cl::desc("Per-group input and saturation node budget"),
      llvm::cl::init(30000)};
  Option<unsigned> timeout{*this, "timeout",
                           llvm::cl::desc("Worker timeout in seconds"),
                           llvm::cl::init(30)};
  Option<unsigned> nonlinearCost{
      *this, "nonlinear-cost", llvm::cl::desc("Nonlinear multiply proxy cost"),
      llvm::cl::init(1000)};
  Option<unsigned> linearCost{*this, "linear-cost",
                              llvm::cl::desc("Linear operation proxy cost"),
                              llvm::cl::init(1)};
};

using llzk::component::MemberReadOp;
using llzk::component::MemberWriteOp;
using llzk::constrain::EmitEqualityOp;

struct WireStorage {
  MemberReadOp member;
  int64_t index = -1;
};

/// Support direct scalar reads and unaliased, statically indexed felt arrays.
DenseMap<Value, WireStorage>
collectPrivateWires(llzk::component::StructDefOp main, Block &block,
                    Value instance, Block &compute) {
  DenseMap<StringAttr, unsigned> initializations;
  for (Operation *use : instance.getUsers()) {
    if (auto write = dyn_cast<MemberWriteOp>(use)) {
      if (write->getBlock() != &compute || write.getComponent() != instance)
        return DenseMap<Value, WireStorage>();
      ++initializations[write.getMemberNameAttr().getAttr()];
    } else if (!isa<MemberReadOp, llzk::function::ReturnOp>(use)) {
      return DenseMap<Value, WireStorage>();
    }
  }

  DenseMap<Value, WireStorage> wires;
  llvm::DenseSet<StringAttr> seen;
  for (Operation *use : block.getArgument(0).getUsers()) {
    auto read = dyn_cast<MemberReadOp>(use);
    if (!read || read.getComponent() != block.getArgument(0) ||
        read.getTableOffset() || !read.getMapOperands().empty() ||
        !seen.insert(read.getMemberNameAttr().getAttr()).second)
      return DenseMap<Value, WireStorage>();
    StringAttr name = read.getMemberNameAttr().getAttr();
    auto member = main.getMemberDef(name);
    if (!member || !llzk::isLayoutSignalMember(member, true) ||
        member.hasPublicAttr() || initializations.lookup(name) != 1)
      continue;
    if (isa<FeltType>(read.getType())) {
      wires[read.getResult()] = {read};
      continue;
    }
    auto array = dyn_cast<llzk::array::ArrayType>(read.getType());
    if (!array || !array.hasStaticShape() || array.getRank() != 1 ||
        !isa<FeltType>(array.getElementType()))
      continue;
    llvm::DenseMap<int64_t, Value> elements;
    for (Operation *arrayUse : read->getUsers()) {
      auto element = dyn_cast<llzk::array::ReadArrayOp>(arrayUse);
      APInt index;
      if (!element || element.getIndices().size() != 1 ||
          !matchPattern(element.getIndices().front(), m_ConstantInt(&index)) ||
          !index.isSignedIntN(64) || index.isNegative() ||
          index.getSExtValue() >= array.getShape()[0] ||
          !elements.try_emplace(index.getSExtValue(), element.getResult())
               .second) {
        elements.clear();
        break;
      }
    }
    if (std::cmp_equal(elements.size(), array.getShape()[0])) {
      for (auto [index, element] : elements)
        wires[element] = {read, index};
    }
  }
  return wires;
}

struct WireShift {
  Value expression;
  Value wire;
  BlockArgument input;
  FeltConstantOp constant;
  EmitEqualityOp definition;
  unsigned wireOperand;
};

std::optional<WireShift> validateWireShift(Value expression, Value wire,
                                           BlockArgument input,
                                           FeltConstantOp constant) {
  // Independently check the worker's proposed identity and isolate the old
  // wire's uses. An accepted shift changes a definition and all of its uses.
  SmallVector<Value, 4> pending{expression}, leaves;
  llvm::DenseSet<Operation *> additions;
  while (!pending.empty()) {
    Value current = pending.pop_back_val();
    if (auto add = current.getDefiningOp<AddFeltOp>()) {
      if (!additions.insert(add).second || additions.size() > 2 ||
          (current != expression && !current.hasOneUse()))
        return std::nullopt;
      pending.append(add->operand_begin(), add->operand_end());
    } else {
      leaves.push_back(current);
    }
  }
  SmallVector<Value, 3> expected{wire};
  if (input)
    expected.push_back(input);
  if (constant)
    expected.push_back(constant.getResult());
  if (expected.size() < 2 ||
      !std::is_permutation(leaves.begin(), leaves.end(), expected.begin(),
                           expected.end()))
    return std::nullopt;

  EmitEqualityOp definition;
  unsigned wireOperand = 0;
  for (OpOperand &use : wire.getUses()) {
    if (additions.contains(use.getOwner()))
      continue;
    auto equality = dyn_cast<EmitEqualityOp>(use.getOwner());
    if (!equality || definition)
      return std::nullopt;
    wireOperand = use.getOperandNumber();
    auto product =
        equality->getOperand(1 - wireOperand).getDefiningOp<MulFeltOp>();
    if (!product || llvm::any_of(product->getOperands(), [](Value value) {
          return value.getDefiningOp<FeltConstantOp>() != nullptr;
        }))
      return std::nullopt;
    definition = equality;
  }

  // Charge the added coefficients once at the defining row. Require their
  // removal from multiple nonlinear product factors in the consuming rows.
  if (!definition || llvm::range_size(expression.getUses()) < 2 ||
      !llvm::all_of(expression.getUses(), [&](OpOperand &use) {
        auto product = dyn_cast<MulFeltOp>(use.getOwner());
        return product &&
               llvm::all_of(product->getOperands(), [&](Value value) {
                 return value == expression || isa<BlockArgument>(value) ||
                        value.getDefiningOp<MemberReadOp>() ||
                        value.getDefiningOp<llzk::array::ReadArrayOp>();
               });
      }))
    return std::nullopt;
  return WireShift{expression, wire, input, constant, definition, wireOperand};
}

Value addShift(OpBuilder &builder, Location loc, Value value,
               const WireShift &shift, Block *compute = nullptr) {
  if (shift.input) {
    Value input = compute ? compute->getArgument(shift.input.getArgNumber() - 1)
                          : shift.input;
    value = AddFeltOp::create(builder, loc, value.getType(), value, input);
  }
  if (shift.constant) {
    Value constant = shift.constant->getResult(0);
    if (compute)
      constant = builder.clone(*shift.constant)->getResult(0);
    value = AddFeltOp::create(builder, loc, value.getType(), value, constant);
  }
  return value;
}

class EgglogWireShiftPass
    : public PassWrapper<EgglogWireShiftPass, OperationPass<ModuleOp>> {
public:
  MLIR_DEFINE_EXPLICIT_INTERNAL_INLINE_TYPE_ID(EgglogWireShiftPass)

  void runOnOperation() override {
    ModuleOp module = getOperation();
    SymbolTableCollection tables;
    auto found = llzk::getMainInstanceDef(tables, module);
    if (failed(found) || !*found)
      return;
    auto main = found->get();
    auto compute = main.getComputeFuncOp();
    auto constrain = main.getConstrainFuncOp();
    if (!compute || !constrain || !compute.getBody().hasOneBlock() ||
        !constrain.getBody().hasOneBlock() ||
        compute.getNumArguments() + 1 != constrain.getNumArguments())
      return;
    Block &computeBlock = compute.getBody().front();
    Block &block = constrain.getBody().front();
    auto ret = dyn_cast<llzk::function::ReturnOp>(computeBlock.getTerminator());
    if (!ret || ret->getNumOperands() != 1 ||
        !ret->getOperand(0).getDefiningOp<llzk::component::CreateStructOp>() ||
        llvm::any_of(block,
                     [](Operation &op) { return op.getNumRegions() != 0; }))
      return;
    Value instance = ret->getOperand(0);
    auto wires = collectPrivateWires(main, block, instance, computeBlock);
    if (wires.empty())
      return;

    llvm::MapVector<Value, int64_t> ids;
    auto id = [&](Value value) {
      return ids.try_emplace(value, ids.size()).first->second;
    };
    llvm::json::Array adds, constants, inputs, privateWires;
    for (BlockArgument arg : block.getArguments().drop_front()) {
      if (isa<FeltType>(arg.getType()) &&
          arg.getType() ==
              computeBlock.getArgument(arg.getArgNumber() - 1).getType())
        inputs.push_back(id(arg));
    }
    for (Operation &op : block) {
      if (op.getNumResults() == 1 && wires.contains(op.getResult(0)))
        privateWires.push_back(id(op.getResult(0)));
      if (auto constant = dyn_cast<FeltConstantOp>(op))
        constants.push_back(id(constant.getResult()));
      else if (auto add = dyn_cast<AddFeltOp>(op))
        adds.push_back(llvm::json::Array{id(add.getResult()),
                                         id(add->getOperand(0)),
                                         id(add->getOperand(1))});
    }
    if (adds.empty())
      return;

    EgglogOptions options{
        ZK_EGGLOG_PYTHON, ZK_EGGLOG_WORKER, 4, 30000, 30, 1000, 1};
    if (ids.size() > options.maxNodes)
      return;
    auto response = runWorker(
        llvm::json::Object{
            {"wire_shift_problem",
             llvm::json::Object{{"adds", std::move(adds)},
                                {"constants", std::move(constants)},
                                {"inputs", std::move(inputs)},
                                {"wires", std::move(privateWires)}}}},
        options, module);
    if (failed(response))
      return signalPassFailure();
    auto *object = response->getAsObject();
    auto *candidates = object ? object->getArray("wire_shifts") : nullptr;
    if (!candidates) {
      module.emitError("invalid egglog wire shift response");
      return signalPassFailure();
    }

    auto decode = [&](const llvm::json::Value &item) -> Value {
      auto index = getIndex(&item, ids.size());
      return index ? ids.begin()[*index].first : Value{};
    };
    llvm::MapVector<Value, WireShift> shifts;
    for (const auto &candidate : *candidates) {
      auto *tuple = candidate.getAsArray();
      if (!tuple || tuple->size() != 4)
        continue;
      auto expression = decode((*tuple)[0]);
      auto wire = decode((*tuple)[1]);
      auto input = dyn_cast_or_null<BlockArgument>(decode((*tuple)[2]));
      auto constant = decode((*tuple)[3]);
      FeltConstantOp literal = constant
                                   ? constant.getDefiningOp<FeltConstantOp>()
                                   : FeltConstantOp{};
      if (!expression || !wires.contains(wire) ||
          (input &&
           (input.getOwner() != &block || input.getArgNumber() == 0 ||
            input.getType() !=
                computeBlock.getArgument(input.getArgNumber() - 1).getType())))
        continue;
      if (auto shift = validateWireShift(expression, wire, input, literal))
        shifts.try_emplace(wire, *shift);
    }

    llvm::MapVector<StringAttr,
                    SmallVector<std::pair<WireStorage, const WireShift *>>>
        members;
    for (auto &[wire, shift] : shifts) {
      shift.expression.replaceAllUsesWith(wire);
      auto storage = wires.lookup(wire);
      members[storage.member.getMemberNameAttr().getAttr()].emplace_back(
          storage, &shift);
    }
    for (auto &[wire, shift] : shifts) {
      OpBuilder builder(shift.definition);
      auto &rhs = shift.definition->getOpOperand(1 - shift.wireOperand);
      rhs.set(addShift(builder, shift.definition.getLoc(), rhs.get(), shift));
    }

    // Change the completed witness at return, leaving earlier computations
    // in the original coordinates. A fresh array preserves existing aliases.
    OpBuilder builder(ret);
    Location loc = ret.getLoc();
    for (auto &[member, updates] : members) {
      Type type = updates.front().first.member.getType();
      Value value = MemberReadOp::create(builder, loc, type, instance, member);
      if (auto array = dyn_cast<llzk::array::ArrayType>(type)) {
        DenseMap<int64_t, const WireShift *> offsets;
        for (auto [storage, shift] : updates)
          offsets[storage.index] = shift;
        SmallVector<Value> elements;
        for (int64_t i = 0; i < array.getShape()[0]; ++i) {
          Value index = arith::ConstantIndexOp::create(builder, loc, i);
          Value element = llzk::array::ReadArrayOp::create(
              builder, loc, array.getElementType(), value, ValueRange{index});
          if (auto *shift = offsets.lookup(i))
            element = addShift(builder, loc, element, *shift, &computeBlock);
          elements.push_back(element);
        }
        value =
            llzk::array::CreateArrayOp::create(builder, loc, array, elements);
      } else {
        value = addShift(builder, loc, value, *updates.front().second,
                         &computeBlock);
      }
      MemberWriteOp::create(builder, loc, instance, member, value);
    }
  }
};

void addCanonicalizationAndCSE(OpPassManager &pm) {
  pm.addPass(createCanonicalizerPass());
  pm.addPass(createCSEPass());
}

void addArithmeticCleanup(OpPassManager &pm) {
  pm.addPass(std::make_unique<PeepholePass>());
  addCanonicalizationAndCSE(pm);
}

void addArithmeticPipeline(OpPassManager &pm, bool forR1CS) {
  llzk::buildConstraintFlatteningPipeline(pm);
  llzk::buildRemoveUnnecessaryOpsPipeline(pm);
  addArithmeticCleanup(pm);
  pm.addPass(std::make_unique<EgglogPass>(forR1CS));
  addArithmeticCleanup(pm);
  llzk::buildRemoveUnnecessaryOpsPipeline(pm);
}

void buildArithmeticPipeline(OpPassManager &pm) {
  addArithmeticPipeline(pm, false);
}

struct OutputOptions : PassPipelineOptions<OutputOptions> {
  Option<bool> rowSearch{*this, "row-search",
                         llvm::cl::desc("Search for sparse R1CS row combinations"),
                         llvm::cl::init(true)};
  Option<unsigned> rowSearchTimeout{
      *this, "row-search-timeout",
      llvm::cl::desc("R1CS row search time limit in seconds"),
      llvm::cl::init(5)};
  Option<std::string> llzk{*this, "output-llzk",
                           llvm::cl::desc("Witness LLZK snapshot"),
                           llvm::cl::init("")};
  Option<std::string> layout{*this, "output-layout",
                             llvm::cl::desc("Layout CSV"), llvm::cl::init("")};
};

void buildR1CSPipeline(OpPassManager &pm, const OutputOptions &options) {
  addArithmeticPipeline(pm, true);
  pm.addPass(llzk::createPolyLoweringPass(
      llzk::PolyLoweringPassOptions{.mainOnly = true, .maxDegree = 2}));
  addCanonicalizationAndCSE(pm);
  pm.addPass(std::make_unique<EgglogWireShiftPass>());
  if (options.rowSearch)
    pm.addPass(zkcompiler::createR1CSConversionWithSearchPass(
        options.llzk, options.layout, options.rowSearchTimeout));
  else
    pm.addPass(r1cs::createR1CSLoweringPass(r1cs::R1CSLoweringPassOptions{
        .outputLLZK = options.llzk, .outputLayout = options.layout}));
  pm.addPass(createCSEPass());
}
} // namespace

void zkcompiler::registerArithmeticPasses() {
  PassRegistration<PeepholePass>();
  PassRegistration<EgglogPass>();
  PassPipelineRegistration<>(
      "zk-optimize-arithmetic",
      "Flatten constraints, simplify, saturate with egglog, and clean up",
      buildArithmeticPipeline);
  PassPipelineRegistration<OutputOptions>(
      "zk-optimize-r1cs",
      "Optimize arithmetic with egglog before degree lowering and R1CS "
      "conversion",
      buildR1CSPipeline);
}
