#include <pybind11/pybind11.h>
#include <pybind11/stl.h> // Very important: automatically converts lists/strings

namespace py = pybind11;

// Declaring functions from smart_linker.cpp in order to use them here
void init_tree(const std::vector<std::string>& words);
std::string inject_links(const std::string& text);

PYBIND11_MODULE(cpp_linker, m){
  m.doc() = "C++ Engine for Aho-Corasick string matching in ObsidiantPipe";

  // Exposing functions to Python
  // Release the GIL while C++ works, so the GUI stays responsive on large notes (smart_linker.cpp holds its own mutex)
  m.def("initialize_search_tree", &init_tree, "Initialize the Aho-Corasick trie with a list of keywords",
        py::call_guard<py::gil_scoped_release>());
  m.def("inject_obsidian_links", &inject_links, "Parse text and replace keywords with Obsidian links",
        py::call_guard<py::gil_scoped_release>());
}

