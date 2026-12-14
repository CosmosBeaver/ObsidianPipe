cmake_minimum_required(VERSION 3.15)
project(cpp_engine)

# Searching Pybind11
find_package(Python3 COMPONENTS Interpreter Development REQUIRED)

execute_process(
    COMMAND "${Python3_EXECUTABLE}" -c "import pybind11; print(pybind11.get_cmake_dir())"
    OUTPUT_VARIABLE pybind11_DIR
    OUTPUT_STRIP_TRAILING_WHITESPACE
)

find_package(pybind11 REQUIRED)

# Creating cpp_linker from the two source files
pybind11_add_module(cpp_linker smart_linker.cpp bindings.cpp)

set_target_properties(cpp_linker PROPERTIES
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_SOURCE_DIR}/../src"
    LIBRARY_OUTPUT_DIRECTORY_RELEASE "${CMAKE_SOURCE_DIR}/../src"
    LIBRARY_OUTPUT_DIRECTORY_DEBUG "${CMAKE_SOURCE_DIR}/../src"
)

# Optimization for performance while parsing text (MSVC doesn't understand -O3/-std flags)
target_compile_features(cpp_linker PRIVATE cxx_std_17)
if(MSVC)
    target_compile_options(cpp_linker PRIVATE /O2 /utf-8)
else()
    target_compile_options(cpp_linker PRIVATE -O3)
endif()