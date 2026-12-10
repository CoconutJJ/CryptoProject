#include "zkcompiler/Transforms/Passes.h"

#include "llzk/Util/DynamicAPIntHelper.h"
#include "llzk/Util/Field.h"
#include "r1cs/Dialect/IR/Constants.h"
#include "r1cs/Dialect/IR/Ops.h"
#include "r1cs/Target/R1CSBinary.h"
#include "r1cs/Transforms/TransformationPasses.h"

#include <mlir/IR/Builders.h>
#include <mlir/IR/Verifier.h>
#include <mlir/Pass/Pass.h>
#include <mlir/Pass/PassManager.h>

#include <llvm/ADT/ScopeExit.h>
#include <llvm/Support/FileSystem.h>
#include <llvm/Support/JSON.h>
#include <llvm/Support/MemoryBuffer.h>
#include <llvm/Support/Path.h>
#include <llvm/Support/Program.h>

#include <array>

using namespace mlir;
namespace {
using LinearForm = SmallVector<std::pair<unsigned, r1cs::FeltAttr>>;
using Row = std::array<LinearForm, 3>;

struct SearchResult {
  SmallVector<unsigned> survivors;
  SmallVector<Row, 0> rows;
};

std::string findPrime(ModuleOp module) {
  llzk::FieldSet fields;
  if (failed(llzk::collectFields(module, fields)) || fields.size() != 1)
    return {};
  const llzk::Field &field = *fields.begin();
  std::string prime;
  llvm::raw_string_ostream(prime) << field.prime();
  return prime;
}

std::string pathIn(StringRef directory, StringRef basename) {
  llvm::SmallString<128> path(directory);
  llvm::sys::path::append(path, basename);
  return path.str().str();
}

LogicalResult exportCircuit(ModuleOp module, StringRef prime, StringRef path) {
  std::error_code error;
  llvm::raw_fd_ostream stream(path, error);
  if (error)
    return module.emitError("cannot open row-search R1CS input");
  if (failed(r1cs::exportR1CSBinary(module, stream, prime)))
    return failure();
  stream.close();
  if (stream.has_error()) {
    stream.clear_error();
    return module.emitError("cannot write row-search R1CS input");
  }
  return success();
}

FailureOr<std::optional<llvm::json::Value>>
runSearch(ModuleOp module, StringRef prime, unsigned timeout) {
  llvm::SmallString<128> directory;
  if (llvm::sys::fs::createUniqueDirectory("llzk-r1cs-search", directory)) {
    module.emitError("cannot create row-search temporary directory");
    return failure();
  }
  auto cleanup =
      llvm::scope_exit([&] { llvm::sys::fs::remove_directories(directory); });
  std::string input = pathIn(directory, "input.r1cs");
  std::string output = pathIn(directory, "output.json");
  if (failed(exportCircuit(module, prime, input)))
    return failure();

  auto python = llvm::sys::findProgramByName(ZK_EGGLOG_PYTHON);
  if (!python) {
    module.emitError("cannot find Python for R1CS row search");
    return failure();
  }
  SmallVector<StringRef> args{
      *python,    "-B",  ZK_R1CS_SEARCH_WORKER, input, "--compiler-response",
      "--output", output};
  std::string error;
  int status = llvm::sys::ExecuteAndWait(*python, args, std::nullopt, {},
                                         timeout, 0, &error);
  if (status == -2 && StringRef(error).contains_insensitive("timed out")) {
    emitRemark(module.getLoc(),
               "R1CS row search timed out; original constraints retained");
    return std::optional<llvm::json::Value>{};
  }
  if (status != 0) {
    module.emitError() << "R1CS row search failed (status " << status << ")"
                       << (error.empty() ? "" : ": ") << error;
    return failure();
  }
  auto buffer = llvm::MemoryBuffer::getFile(output);
  if (!buffer) {
    module.emitError("cannot read R1CS row-search response");
    return failure();
  }
  auto response = llvm::json::parse((*buffer)->getBuffer());
  if (!response) {
    module.emitError() << "invalid R1CS row-search JSON: "
                       << llvm::toString(response.takeError());
    return failure();
  }
  return std::optional<llvm::json::Value>(std::move(*response));
}

std::optional<LinearForm> readForm(const llvm::json::Value &value,
                                   size_t columns, MLIRContext *context) {
  const auto *terms = value.getAsArray();
  if (!terms)
    return std::nullopt;
  LinearForm result;
  for (const auto &term : *terms) {
    const auto *pair = term.getAsArray();
    if (!pair || pair->size() != 2)
      return std::nullopt;
    auto column = (*pair)[0].getAsInteger();
    auto literal = (*pair)[1].getAsString();
    if (!column || *column < 0 || static_cast<uint64_t>(*column) >= columns ||
        (!result.empty() && result.back().first >= *column) || !literal)
      return std::nullopt;
    auto coefficient = llzk::parseDynamicAPInt(*literal);
    if (!coefficient) {
      llvm::consumeError(coefficient.takeError());
      return std::nullopt;
    }
    if (*coefficient <= 0)
      return std::nullopt;
    result.emplace_back(static_cast<unsigned>(*column),
                        r1cs::FeltAttr::get(context, *coefficient));
  }
  return result;
}

std::optional<SearchResult> readResult(const llvm::json::Object &response,
                                       r1cs::CircuitDefOp circuit) {
  Block &block = circuit.getBody().front();
  size_t columns = block.getNumArguments() + 1;
  size_t protectedColumns = columns;
  for (auto def : block.getOps<r1cs::SignalDefOp>()) {
    ++columns;
    protectedColumns += static_cast<bool>(def.getPub());
  }
  auto *survivors = response.getArray("surviving_variables");
  auto *rows = response.getArray("rows");
  if (!survivors || survivors->size() < protectedColumns || !rows ||
      rows->size() > llvm::range_size(block.getOps<r1cs::ConstrainOp>()))
    return std::nullopt;

  SearchResult result;
  for (auto [index, value] : llvm::enumerate(*survivors)) {
    auto column = value.getAsInteger();
    if (!column || *column < 0 || static_cast<uint64_t>(*column) >= columns ||
        (index < protectedColumns && static_cast<uint64_t>(*column) != index) ||
        (index && result.survivors.back() >= *column))
      return std::nullopt;
    result.survivors.push_back(static_cast<unsigned>(*column));
  }
  for (const auto &value : *rows) {
    const auto *sides = value.getAsArray();
    if (!sides || sides->size() != 3)
      return std::nullopt;
    Row row;
    for (unsigned side = 0; side < 3; ++side) {
      auto form = readForm((*sides)[side], result.survivors.size(),
                           circuit.getContext());
      if (!form)
        return std::nullopt;
      row[side] = std::move(*form);
    }
    result.rows.push_back(std::move(row));
  }
  return result;
}

Value emitForm(OpBuilder &builder, Location loc, const LinearForm &form,
               ValueRange linearVariables) {
  auto type = builder.getType<r1cs::LinearType>();
  Value result;
  for (auto [column, coefficient] : form) {
    Value term;
    if (column == 0) {
      term = r1cs::ConstOp::create(builder, loc, type, coefficient);
    } else if (coefficient.getValue() == 1) {
      term = linearVariables[column - 1];
    } else {
      term = r1cs::MulConstOp::create(builder, loc, type,
                                      linearVariables[column - 1], coefficient);
    }
    result =
        result
            ? r1cs::AddOp::create(builder, loc, type, result, term).getResult()
            : term;
  }
  if (result)
    return result;
  return r1cs::ConstOp::create(
      builder, loc, type,
      r1cs::FeltAttr::get(builder.getContext(), llvm::DynamicAPInt(0)));
}

void rebuildCircuit(r1cs::CircuitDefOp circuit, const SearchResult &result) {
  Block &block = circuit.getBody().front();
  auto inputLabels =
      circuit->getAttrOfType<DenseI64ArrayAttr>(r1cs::INPUT_LABELS_ATTR);
  DenseMap<unsigned, Value> original;
  for (auto [argument, label] :
       llvm::zip_equal(block.getArguments(), inputLabels.asArrayRef()))
    original[label] = argument;
  for (auto def : block.getOps<r1cs::SignalDefOp>())
    original[def.getLabel()] = def.getOut();

  for (Operation &op : llvm::make_early_inc_range(llvm::reverse(block)))
    if (!isa<r1cs::SignalDefOp>(op))
      op.erase();

  OpBuilder builder = OpBuilder::atBlockEnd(&block);
  SmallVector<Value> linearVariables;
  for (auto [index, previous] :
       llvm::enumerate(ArrayRef(result.survivors).drop_front())) {
    Value variable = original.lookup(previous);
    original.erase(previous);
    if (auto def = variable.getDefiningOp<r1cs::SignalDefOp>())
      def.setLabel(index + 1);
    linearVariables.push_back(r1cs::ToLinearOp::create(
        builder, circuit.getLoc(), builder.getType<r1cs::LinearType>(),
        variable));
  }
  for (Value value : llvm::make_second_range(original))
    value.getDefiningOp()->erase();

  for (const auto &row : result.rows) {
    std::array<Value, 3> forms;
    for (unsigned side = 0; side < 3; ++side)
      forms[side] =
          emitForm(builder, circuit.getLoc(), row[side], linearVariables);
    r1cs::ConstrainOp::create(builder, circuit.getLoc(), forms[0], forms[1],
                              forms[2]);
  }
}

// The CSV writer quotes the access path. Find record boundaries outside quotes,
// then replace the final numeric field while keeping the original access path.
FailureOr<std::string> projectLayout(StringRef csv,
                                     ArrayRef<unsigned> survivors) {
  constexpr StringLiteral header = "access_path,llzk_layout_id,r1cs_wire_id\n";
  if (!csv.consume_front(header))
    return failure();
  std::string result = header.str();
  size_t start = 0;
  bool quoted = false;
  llvm::DenseSet<unsigned> seen;
  for (auto [index, character] : llvm::enumerate(csv)) {
    if (character == '"')
      quoted = !quoted;
    if (character != '\n' || quoted)
      continue;
    auto [prefix, id] = csv.slice(start, index).rsplit(',');
    start = index + 1;
    unsigned column;
    if (id.getAsInteger(10, column) || column == 0 ||
        !seen.insert(column).second)
      return failure();
    auto found = llvm::lower_bound(survivors, column);
    if (found != survivors.end() && *found == column)
      result +=
          (prefix + "," + llvm::Twine(found - survivors.begin()) + "\n").str();
  }
  if (start != csv.size() ||
      !llvm::all_of(survivors.drop_front(),
                    [&](unsigned id) { return seen.contains(id); }))
    return failure();
  return result;
}

LogicalResult rewriteLayout(ModuleOp module, StringRef path,
                            ArrayRef<unsigned> survivors) {
  auto input = llvm::MemoryBuffer::getFile(path);
  if (!input)
    return module.emitError("cannot read witness layout for row search");
  auto projected = projectLayout((*input)->getBuffer(), survivors);
  if (failed(projected))
    return module.emitError("invalid witness layout for row search");

  llvm::SmallString<128> temporary;
  int fd;
  if (llvm::sys::fs::createUniqueFile(path + ".%%%%%%", fd, temporary))
    return module.emitError("cannot create projected witness layout");
  auto cleanup = llvm::scope_exit([&] { llvm::sys::fs::remove(temporary); });
  llvm::raw_fd_ostream stream(fd, true);
  stream << *projected;
  stream.close();
  if (stream.has_error()) {
    stream.clear_error();
    return module.emitError("cannot write projected witness layout");
  }
  if (llvm::sys::fs::rename(temporary, path))
    return module.emitError("cannot replace projected witness layout");
  return success();
}

class RowSearchPass
    : public PassWrapper<RowSearchPass, OperationPass<ModuleOp>> {
public:
  MLIR_DEFINE_EXPLICIT_INTERNAL_INLINE_TYPE_ID(RowSearchPass)
  RowSearchPass(std::string snapshot, std::string layout, unsigned timeout)
      : snapshot(std::move(snapshot)), layout(std::move(layout)),
        timeout(timeout) {}
  RowSearchPass(const RowSearchPass &) = default;

  void getDependentDialects(DialectRegistry &registry) const override {
    registry.insert<r1cs::R1CSDialect>();
  }

  void runOnOperation() override {
    ModuleOp module = getOperation();
    if (!timeout) {
      module.emitError("R1CS row-search timeout must be positive");
      return signalPassFailure();
    }
    std::string prime = findPrime(module);
    OpPassManager lowering(ModuleOp::getOperationName());
    lowering.addPass(r1cs::createR1CSLoweringPass(
        {.outputLLZK = snapshot, .outputLayout = layout}));
    if (failed(runPipeline(lowering, module)) ||
        failed(optimize(module, prime)))
      signalPassFailure();
  }

private:
  LogicalResult optimize(ModuleOp module, StringRef prime) {
    if (prime.empty() || prime == "2") {
      emitRemark(module.getLoc(),
                 "R1CS row search requires a known odd prime field");
      return success();
    }
    auto circuits = module.getOps<r1cs::CircuitDefOp>();
    if (llvm::range_size(circuits) != 1)
      return module.emitError("expected one circuit for R1CS row search");
    r1cs::CircuitDefOp circuit = *circuits.begin();
    if (!circuit->hasAttr(r1cs::INPUT_LABELS_ATTR))
      return module.emitError(
          "R1CS row search requires explicit variable labels");

    auto response = runSearch(module, prime, timeout);
    if (failed(response))
      return failure();
    if (!*response)
      return success();
    const auto *object = (**response).getAsObject();
    auto changed = object ? object->getBoolean("changed") : std::nullopt;
    if (!changed)
      return module.emitError("invalid R1CS row-search response");
    if (!*changed)
      return success();
    auto result = readResult(*object, circuit);
    if (!result)
      return module.emitError("invalid optimized rows or variable projection");

    OwningOpRef<r1cs::CircuitDefOp> replacement(circuit.clone());
    rebuildCircuit(*replacement, *result);
    if (failed(verify(*replacement)))
      return failure();
    if (!layout.empty() &&
        failed(rewriteLayout(module, layout, result->survivors)))
      return failure();
    OpBuilder(circuit).insert(replacement.release());
    circuit.erase();
    return success();
  }

  std::string snapshot, layout;
  unsigned timeout;
};
} // namespace

std::unique_ptr<Pass> zkcompiler::createR1CSConversionWithSearchPass(
    std::string snapshot, std::string layout, unsigned timeout) {
  return std::make_unique<RowSearchPass>(std::move(snapshot), std::move(layout),
                                         timeout);
}
