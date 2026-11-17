#include "llzk/Dialect/DialectRegistration.h"
#include "r1cs/DialectRegistration.h"
#include "zkcompiler/Transforms/Passes.h"

#include <mlir/IR/DialectRegistry.h>
#include <mlir/Tools/mlir-opt/MlirOptMain.h>

int main(int argc, char **argv) {
  mlir::DialectRegistry registry;
  llzk::registerDialects(registry);
  llzk::registerPasses(registry);
  r1cs::registerDialects(registry);
  r1cs::registerPasses(registry);
  zkcompiler::registerCoRPasses();
  return mlir::asMainReturnCode(mlir::MlirOptMain(
      argc, argv, "LLZK compiler with CoR loop condensation\n", registry));
}
