"""Build an ablation-only driver using the application's existing CMake build."""
import json
from pathlib import Path
import shlex
import subprocess

root = Path(__file__).resolve().parents[2]
build = root / "build"
scratch = build / "pass-ablation-integrated"
scratch.mkdir(exist_ok=True)
original = root / "src/ArithmeticOptimization.cpp"
source = original.read_text()
option = '  Option<unsigned> omitPass{*this, "omit-pass", llvm::cl::init(0)};\n'
anchor = 'struct OutputOptions : PassPipelineOptions<OutputOptions> {\n'
assert source.count(anchor) == 1
source = source.replace(anchor, anchor + option)
anchor = "void buildR1CSPipeline(OpPassManager &pm, const OutputOptions &options) {"
assert source.count(anchor) == 1
source = source.replace(anchor, anchor + """
  if (options.omitPass) {
    // Order and defaults are cross-checked against the built-in pipeline dump.
    const StringRef stages[] = {
        "canonicalize", "llzk-monomorphize-templates", "llzk-expose-child-members",
        "canonicalize", "llzk-flatten-constraints", "llzk-duplicate-read-write-elim",
        "llzk-duplicate-op-elim", "zk-field-peephole", "canonicalize", "cse",
        "", "zk-field-peephole", "canonicalize", "cse", "llzk-duplicate-read-write-elim",
        "llzk-duplicate-op-elim", "llzk-poly-lowering-pass{main-only=true max-degree=2}",
        "canonicalize", "cse", "", "", "cse"};
    for (auto [offset, stage] : llvm::enumerate(stages)) {
      unsigned index = offset + 1;
      if (index == options.omitPass)
        continue;
      if (index == 11)
        pm.addPass(std::make_unique<EgglogPass>(true));
      else if (index == 20)
        pm.addPass(std::make_unique<EgglogWireShiftPass>());
      else if (index == 21 && options.omitPass == 23)
        pm.addPass(r1cs::createR1CSLoweringPass(r1cs::R1CSLoweringPassOptions{
            .outputLLZK = options.llzk, .outputLayout = options.layout}));
      else if (index == 21)
        pm.addPass(zkcompiler::createR1CSConversionWithSearchPass(
            options.llzk, options.layout, options.rowSearchTimeout));
      else if (failed(mlir::parsePassPipeline(stage, pm)))
        llvm::report_fatal_error("Invalid ablation pass pipeline");
    }
    return;
  }
""")
instrumented = scratch / original.name
instrumented.write_text(source)
commands = json.loads((build / "compile_commands.json").read_text())
compile_entry = next(c for c in commands if Path(c["file"]) == original and "llzk_mlir_app.dir" in c["command"])
args = shlex.split(compile_entry["command"])
obj = scratch / "ArithmeticOptimization.cpp.o"
args[args.index("-o") + 1] = str(obj)
args[args.index(str(original))] = str(instrumented)
subprocess.run(args, cwd=compile_entry["directory"], check=True)
link = shlex.split((build / "CMakeFiles/llzk_mlir_app.dir/link.txt").read_text())
link[link.index("-o") + 1] = str(scratch / "llzk_mlir_app")
link[link.index("CMakeFiles/llzk_mlir_app.dir/src/ArithmeticOptimization.cpp.o")] = str(obj)
subprocess.run(link, cwd=build, check=True)
(scratch / "build_commands.json").write_text(json.dumps([args, link], indent=2) + "\n")
