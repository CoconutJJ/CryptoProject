cmake_minimum_required(VERSION 3.23)

project(llzk_mlir_app VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# The vendored copy may not retain LLZK's Git tags. A caller building from a
# tagged checkout can override this with -DLLZK_VERSION_OVERRIDE=<version>.
set(LLZK_VERSION_OVERRIDE "1.0.0" CACHE STRING "Version used for vendored LLZK")

# This application needs the LLZK dialect and pass registration targets, but
# does not need LLZK's Python bindings or its test suite.
set(BUILD_TESTING OFF CACHE BOOL "" FORCE)
set(LLZK_ENABLE_BINDINGS_PYTHON OFF CACHE BOOL "" FORCE)

# Import MLIR targets in this scope as well as in the vendored subdirectory.
find_package(MLIR REQUIRED CONFIG)

# LLZK finds the pinned LLVM/MLIR toolchain through its own CMake package
# configuration (for example, when configured from `nix develop`).
add_subdirectory(lib/llzk-lib)

# LLZK's tablegen executable and lowering implementation use C++ exceptions.
# Some LLVM distributions (notably Homebrew's) export -fno-exceptions through
# their CMake targets, so restore exceptions for those LLZK targets.
target_compile_options(llzk-tblgen PRIVATE -fexceptions)
target_compile_options(LLZKTransforms PRIVATE -fexceptions)

add_executable(llzk_mlir_app tools/zk-opt.cpp src/ArithmeticOptimization.cpp
  src/R1CSRowSearch.cpp)
target_include_directories(llzk_mlir_app PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/include)

# LLZK::DialectRegistration transitively links the aggregate dialect library
# plus every optimization, analysis, validation, conversion, and lowering pass
# implementation. It is also the single entry point for registering them.
target_link_libraries(llzk_mlir_app PRIVATE LLZK::DialectRegistration
  R1CS::DialectRegistration R1CS::Target MLIROptLib MLIRSCFDialect MLIRArithDialect)

# Application tests remain available even though dependency tests are disabled.
find_package(Python3 REQUIRED COMPONENTS Interpreter)
set(ZK_EGGLOG_PYTHON "${CMAKE_CURRENT_SOURCE_DIR}/.venv/bin/python" CACHE FILEPATH
    "Python interpreter with requirements.txt installed")
target_compile_definitions(llzk_mlir_app PRIVATE
  ZK_EGGLOG_PYTHON="${ZK_EGGLOG_PYTHON}"
  ZK_EGGLOG_WORKER="${CMAKE_CURRENT_SOURCE_DIR}/scripts/egglog_optimizer.py"
  ZK_R1CS_SEARCH_WORKER="${CMAKE_CURRENT_SOURCE_DIR}/scripts/egglog_r1cs_search.py")
add_custom_target(check-optimizer
  COMMAND ${ZK_EGGLOG_PYTHON} ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_optimizer.py
          $<TARGET_FILE:llzk_mlir_app>
  DEPENDS llzk_mlir_app
  WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
  USES_TERMINAL)
