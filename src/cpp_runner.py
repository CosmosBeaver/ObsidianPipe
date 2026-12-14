"""The one entry point to the C++ linker. Raises ImportError if cpp_linker isn't compiled.

Text and keywords are NFC-normalized first: a note saved in NFD (decomposed accents)
would otherwise never match a keyword typed in NFC, because the engine compares bytes.
"""
import unicodedata
import cpp_linker


def init(keywords):
    cpp_linker.initialize_search_tree([unicodedata.normalize("NFC", k) for k in keywords])


def link(text):
    return cpp_linker.inject_obsidian_links(unicodedata.normalize("NFC", text))
