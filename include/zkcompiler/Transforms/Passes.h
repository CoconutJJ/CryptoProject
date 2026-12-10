#pragma once

#include <memory>
#include <string>

namespace mlir {
class Pass;
}

namespace zkcompiler {
/// Register field peepholes, egglog equality saturation, and staged pipelines.
void registerArithmeticPasses();
std::unique_ptr<mlir::Pass>
createR1CSConversionWithSearchPass(std::string snapshot, std::string layout,
                                   unsigned timeout);
} // namespace zkcompiler
