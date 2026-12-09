---
name: stack-cmake-cpp
description: Working rules for C and C++ code built with CMake. Preloaded into native builders.
user-invocable: false
---
# C and C++ with CMake

- Build out of source: `cmake -S . -B build && cmake --build build`, then `ctest --test-dir build --output-on-failure`. Report compiler warnings as well as errors.
- Prefer the sanitizer build if the project has one (`-DCMAKE_BUILD_TYPE=Debug` with ASan/UBSan). A test that passes only without sanitizers is not passing.
- Do not change compiler flags, standards (`CMAKE_CXX_STANDARD`) or third-party dependency versions unless the task says so.
- Ownership and lifetime are the usual source of bugs. State in your report who owns any new allocation and how it is freed.
