import os
import sys
# Stop PaddleOCR from pinging servers on startup
os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
from datetime import datetime
from tqdm import tqdm
import shutil
from concurrent.futures import ProcessPoolExecutor, as_completed
from docx import Document
from tabulate import tabulate
import subprocess
import logging
import re
from paddleocr import PaddleOCR
import tempfile



# --- DIACRITIC FAST-MAPPING ---
# Unambiguous OCR artifacts: a combining-style mark glued to its letter.
DIACRITIC_MAP = {
    's¸': 'ș', 'S¸': 'Ș',
    't¸': 'ț', 'T¸': 'Ț',
    'ˆı': 'î', 'ıˆ': 'î',
    'ˆI': 'Î', 'Iˆ': 'Î',
    'ˆa': 'â', 'ˆA': 'Â',
    'aˆ': 'â', 'Aˆ': 'Â',
    '˘a': 'ă', '˘A': 'Ă',
    'a˘': 'ă', 'A˘': 'Ă'
}
# Comma/tilde artifacts (",si" -> "și") look exactly like real punctuation ("f(x,s)", "a,b,c,s"),
# so they are only fixed when a letter follows, i.e. the s/t is inside a word.
COMMA_MAP = {',s': 'ș', ',S': 'Ș', ',t': 'ț', ',T': 'Ț', '~s': 'ș', '~t': 'ț'}

DIACRITIC_PATTERN = re.compile(
    "|".join(map(re.escape, DIACRITIC_MAP))
    + "|(?:" + "|".join(map(re.escape, COMMA_MAP)) + r")(?=[^\W\d_])"
)
# Math spans are never touched: $$...$$ blocks and $...$ inline formulas.
MATH_PATTERN = re.compile(r"(\$\$.*?\$\$|\$[^$\n]*\$)", re.DOTALL)
_ALL_DIACRITICS = {**DIACRITIC_MAP, **COMMA_MAP}


def fix_diacritics(text):
    parts = MATH_PATTERN.split(text)
    # split() with one capture group puts math spans at the odd indexes
    for i in range(0, len(parts), 2):
        parts[i] = DIACRITIC_PATTERN.sub(lambda m: _ALL_DIACRITICS[m.group(0)], parts[i])
    return "".join(parts)


assert fix_diacritics(",si pa,su $u(x,t)$ f(x,s) a,b,c,s (S,T) s¸i") == "și pașu $u(x,t)$ f(x,s) a,b,c,s (S,T) și"

# Initialize PaddleOCR globally so it doesn't reload the AI model for every single image
logging.getLogger("ppocr").setLevel(logging.ERROR) # Mute PaddleOCR spam


# It will only initialize the first time an image is processed
_ocr_instance=None
def get_ocr():
    global _ocr_instance
    if _ocr_instance is None:
        _ocr_instance = PaddleOCR(use_textline_orientation=True, lang='ro')
    return _ocr_instance


def _title(file_path):
    return os.path.splitext(os.path.basename(file_path))[0]


# terminal progression bar
def _process_wrapper(args):
    func, instance, path = args
    # ASCII only: a cp1252 stdout (pipe, IDE console) cannot encode emoji
    print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Started: {os.path.basename(path)}")
    try:
        res = func(instance, path)
    except Exception as e:  # one bad file must never abort the batch
        res = {"file": path, "error": str(e)}
    print(f"[{datetime.now().strftime('%H:%M:%S')}] Finished: {os.path.basename(path)}")
    return (path, res)
'''
Reader Class:
    1) parses a file type (see the file_handler at the bottom)

    2) extracts content as

        "file": file_path,
        "title": file_title,
        "text": content

    to be written using generators/md_builder.py

    3) transforms path into tasks in a list and
       calls multiprocess
'''

class Reader:
    def __init__(self, folder_path, attachment_dir=None):
        self.folder = folder_path
        self.attachment_dir = attachment_dir

        # Ensure attachment directory exists if provided
        if self.attachment_dir:
            os.makedirs(self.attachment_dir, exist_ok=True)


    def readtxt(self, file_path):
        try:
            with open(file_path, "rb") as file:
                raw = file.read()
            try:
                content = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                # Older Romanian text files are usually Windows-1250
                content = raw.decode("cp1250", errors="replace")
                print(f"[INFO] {os.path.basename(file_path)} is not UTF-8, read it as Windows-1250.")

            return {"file": file_path,
                    "title": _title(file_path),
                    "text": content
            }
        except Exception as x:
            return {"file": file_path, "error": str(x)}

    def readocx(self, file_path):
        try:
            document = Document(file_path)
            all_content = [] # Store everything sequentially here

            for para in document.paragraphs:
                cleaned_text = para.text.strip()
                if cleaned_text:
                    all_content.append(cleaned_text)

            # Tables as Markdown pipe tables, appended at the end
            for table in document.tables:
                table_data = [[cell.text.strip().replace("\n", " ").replace("|", "\\|") for cell in row.cells] for row in table.rows]
                if table_data:
                    all_content.append(tabulate(table_data, headers="firstrow", tablefmt="pipe"))

            links = {rel_id: rel._target for rel_id, rel in document.part.rels.items() if "hyperlink" in rel.reltype}

            # append the links to the bottom of the document
            if links:
                all_content.append("**Extracted Links:**")
                all_content.append("\n".join(f"- {link}" for link in links.values()))

            # Join everything into one string
            final_markdown = "\n\n".join(all_content)

            return {
                "file": file_path,
                "title": _title(file_path),
                "text": final_markdown,
            }
        except Exception as x:
            return {"file": file_path, "error": str(x)}

    def readpho(self, file_path):
        try:
            # PaddleOCR 3.x: predict() returns one OCRResult per page/image
            results = get_ocr().predict(file_path)

            text_lines = []
            for res in results or []:
                text_lines.extend(t for t in res["rec_texts"] if t.strip())

            final_markdown = "\n\n".join(text_lines)

            return {
                "file": file_path,
                "title": _title(file_path),
                "text": final_markdown
            }

        except Exception as e:
            return {"file": file_path, "error": str(e)}

    #
    def readpdf(self, file_path):
        try:
            file_title = _title(file_path)
            # Unique per call: same-named PDFs in different folders must not share it
            temp_out_dir = tempfile.mkdtemp(prefix="mineru_temp_")

            try:
                # This allows MinerU's live progress bars to render beautifully in the terminal!
                subprocess.run(
                    ["magic-pdf", "-p", file_path, "-o", temp_out_dir, "-m", "auto"],
                    check=True
                )
            except subprocess.CalledProcessError:
                return {"file": file_path, "error": f"MinerU encountered an error during execution. Output kept in: {temp_out_dir}"}
            except FileNotFoundError:
                return {"file": file_path, "error": "magic-pdf was not found. Start the app from the project's virtual environment (run.bat)."}

            md_file_path = None
            images_dir = None

            for root, _, files in os.walk(temp_out_dir):
                for file in files:
                    if file.endswith('.md'):
                        md_file_path = os.path.join(root, file)
                        images_dir = os.path.join(root, "images")
                        break
                if md_file_path:
                    break

            if not md_file_path or not os.path.exists(md_file_path):
                 return {"file": file_path, "error": f"No .md file found. Go check the folder: {temp_out_dir}"}

            with open(md_file_path, "r", encoding="utf-8") as f:
                md_content = f.read()

            md_content = fix_diacritics(md_content)

            if images_dir and os.path.exists(images_dir) and self.attachment_dir:
                for img_file in os.listdir(images_dir):
                    src_img_path = os.path.join(images_dir, img_file)
                    obsidian_img_name = f"{file_title}_{img_file}"
                    dest_img_path = os.path.join(self.attachment_dir, obsidian_img_name)
                    shutil.move(src_img_path, dest_img_path)

                    old_img_tag = f"images/{img_file}"
                    md_content = md_content.replace(old_img_tag, obsidian_img_name)

            # Local images become Obsidian embeds; web images stay standard Markdown
            md_content = re.sub(r'!\[[^\]]*\]\((?!https?://)([^)]*)\)', r'![[\1]]', md_content)

            # Cleanup only on success
            shutil.rmtree(temp_out_dir, ignore_errors=True)

            return {
                "file": file_path,
                "title": file_title,
                "text": md_content
            }

        except Exception as e:
            return {"file": file_path, "error": str(e)}
    # Convert .doc to .docx using antiword
    def readdoc(self, file_path):
        try:
            # Work in a private temp dir: never touch a real .docx next to the .doc
            with tempfile.TemporaryDirectory() as tmp:
                docx_path = os.path.join(tmp, _title(file_path) + ".docx")
                try:
                    result = subprocess.run(['antiword', file_path], capture_output=True, text=True, encoding="utf-8", errors="replace")
                except FileNotFoundError:
                    return {"file": file_path, "error": "antiword is not installed; legacy .doc files cannot be read. Save the file as .docx instead."}
                if result.returncode != 0:
                    return {"file": file_path, "error": f"antiword failed: {result.stderr.strip()}"}

                doc = Document()
                doc.add_paragraph(f"Note: {os.path.basename(file_path)} is a legacy .doc file. Only text was extracted.\n")
                doc.add_paragraph(result.stdout)
                doc.save(docx_path)

                extracted_content = self.readocx(docx_path)
            extracted_content["file"] = file_path
            return extracted_content

        except Exception as e:
            return {"file": file_path, "error": str(e)}

    # Scan for files recursevly (maintain order),
    # gets file paths, appends them to a list for multiprocces.
    # skip(path) -> True leaves a file out (e.g. its note is already up to date).
    def scanner(self, folder, use_multiprocessing=True, skip=None):
        file_entries, sub_dirs, tasks = [], [], []
        results = []

        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_file():
                    file_entries.append(entry.path)
                elif entry.is_dir():
                    sub_dirs.append(entry.path)  # Separate files from directories

        for file_path in file_entries:
            _, extension = os.path.splitext(file_path)
            handler = file_handlers.get(extension.lower())

            if handler and not (skip and skip(file_path)):
                tasks.append((handler, self, file_path))

        if use_multiprocessing and tasks:
            # 2 workers to prevent system crashes on heavy ML tasks.
            # ProcessPoolExecutor (not Pool) raises BrokenProcessPool if a worker dies instead of hanging forever.
            # No stderr (pythonw) or not a terminal -> no progress bar (tqdm crashes on a missing stderr).
            show_bar = bool(getattr(sys.stderr, "isatty", lambda: False)())
            try:
                with ProcessPoolExecutor(max_workers=2) as pool:
                    futures = {pool.submit(_process_wrapper, task): task[2] for task in tasks}
                    for fut in tqdm(as_completed(futures), total=len(futures), desc="Overall Progress", unit="file", disable=not show_bar):
                        try:
                            results.append(fut.result())
                        except Exception as e:
                            results.append((futures[fut], {"error": f"Worker crashed: {e}"}))
            except Exception as e:
                results.append(("System_Error", {"error": f"Multiprocessing error: {e}"}))
        else:
            for task in tasks:
                results.append(_process_wrapper(task))

        for sub_dir in sub_dirs:  # Recursively scan subdirectories
            results += self.scanner(sub_dir, use_multiprocessing=use_multiprocessing, skip=skip)

        return results

file_handlers = {
    ".txt": Reader.readtxt,
    ".docx": Reader.readocx,
    ".png": Reader.readpho,
    ".jpeg": Reader.readpho,
    ".jpg": Reader.readpho,
    ".webp": Reader.readpho,
    ".bmp": Reader.readpho,
    ".pdf":Reader.readpdf,
    ".doc":Reader.readdoc,
}
