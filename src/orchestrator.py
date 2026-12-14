import os
from parsers.document_reader import Reader, file_handlers
from generators import md_builder
try:
    import cpp_runner
    HAS_CPP_ENGINE = True
    print("[SUCCESS] Loaded C++ Engine.")
except ImportError as e:
    HAS_CPP_ENGINE = False
    print("[!] Warning: Native C++ engine not found. Notes will be generated without keyword links.")
    print(f"[DEBUG] The exact import error was: {e}")


def note_title(path, input_dir):
    """Note name for a source file, fixed before parsing so up-to-date notes can be skipped.
    Files in subfolders get the folder in the name ("Analiza - Curs 1"), and files that share a
    name with another supported file in the same folder get their extension ("Curs 1 (pdf)")."""
    rel_stem, ext = os.path.splitext(os.path.relpath(path, input_dir))
    title = rel_stem.replace(os.sep, " - ")
    folder, base = os.path.split(path)
    stem = os.path.splitext(base)[0]
    twins = [f for f in os.listdir(folder)
             if f != base and os.path.splitext(f)[0] == stem and os.path.splitext(f)[1].lower() in file_handlers]
    if twins:
        title += f" ({ext[1:].lower()})"
    return title


def run_pipeline(input_dir, vault_dir, prompt_keywords=True):
    input_dir, vault_dir = str(input_dir), str(vault_dir)
    notes_dir = os.path.join(vault_dir, "Notes")
    attachments_dir = os.path.join(vault_dir, "attachments")

    # Ensure Obsidian folders exist
    os.makedirs(notes_dir, exist_ok=True)
    os.makedirs(attachments_dir, exist_ok=True)

    master_glossary = []

    # Only prompt for keywords if explicitly requested (controlled by CLI)
    if HAS_CPP_ENGINE == True and prompt_keywords:
        user_input = input("Enter the words you wish to convert to an Obsidian Link (separated by commas):\n ")
        raw_keywords = user_input.split(',')
        master_glossary = [word.strip() for word in raw_keywords if word.strip()]

    # master_glossary used for creating links in Obsidian between files,
    # input for cpp_engine
    master_glossary = list(set(master_glossary))

    if not master_glossary:
        print("[WARNING] You introduced no words to be turned into links. The text will not be modified.")
    else:
        print(f"Registered {len(master_glossary)} words: {master_glossary} ")

    if HAS_CPP_ENGINE and master_glossary:
        cpp_runner.init(master_glossary)

    def note_path(source):
        return os.path.join(notes_dir, note_title(source, input_dir) + ".md")

    skipped = []
    def is_up_to_date(source):
        # A note newer than its source keeps the links and edits made since it was generated
        note = note_path(source)
        if os.path.exists(note) and os.path.getmtime(note) >= os.path.getmtime(source):
            skipped.append(source)
            return True
        return False

    # --- PASS 1: Multiprocessing Extraction ---
    print("\n--- Pass 1: Extracting Documents ---")

    doc_reader = Reader(folder_path=input_dir, attachment_dir=attachments_dir)
    raw_results = doc_reader.scanner(input_dir, skip=is_up_to_date)
    if skipped:
        print(f"[SKIP] {len(skipped)} file(s) already have an up-to-date note. Delete a note to regenerate it.")

    parsed_documents = {}

    for filepath, data in raw_results:
        if "error" in data:
            print(f"[FAILED] {os.path.basename(filepath)}: {data['error']}")
            continue

        title = note_title(filepath, input_dir)
        parsed_documents[title] = data
        print(f"[SUCCESS] Parsed: {title}")

    # --- PASS 2: Linking & Markdown Generation ---
    print("\n--- Pass 2: Building Obsidian Vault ---")
    for title, doc_data in parsed_documents.items():
        raw_text = doc_data.get('text', "")

        # We only inject links if the engine is present and a glossary was provided
        if HAS_CPP_ENGINE and master_glossary:
            linked_text = cpp_runner.link(raw_text)
        else:
            linked_text = raw_text

        out_path = os.path.join(notes_dir, f"{title}.md")

        # Write to Markdown
        success = md_builder.write_markdown(out_path, title, linked_text)
        if success:
            print(f"Created Note: {title}.md")

    print(f"\nVault Generation Complete! Open '{vault_dir}' in Obsidian.")
