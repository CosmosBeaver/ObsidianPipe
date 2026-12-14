import os
import io
import re
import json
from pathlib import Path

# Bypass the strict scope checking:
os.environ['OAUTHLIB_RELAX_TOKEN_SCOPE'] = '1'

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

SCOPES = [
    'https://www.googleapis.com/auth/classroom.courses.readonly',
    'https://www.googleapis.com/auth/classroom.courseworkmaterials.readonly',
    'https://www.googleapis.com/auth/classroom.coursework.me.readonly',
    'https://www.googleapis.com/auth/drive.readonly'
]

# Native Google files can't be downloaded as-is; they are exported to a format the pipeline reads.
GOOGLE_EXPORTS = {
    'document': ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', '.docx'),
    'presentation': ('application/pdf', '.pdf'),
    'spreadsheet': ('application/pdf', '.pdf'),
    'drawing': ('image/png', '.png'),
}

# Used when config.json lacks a key. Same folders install.py creates and the README describes.
DEFAULT_PATHS = {"input_directory": "input_files", "obsidian_vault_path": "ObsidianVault"}

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def get_project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def load_settings() -> dict:
    """Returns config.json as a dict ({} if it doesn't exist)."""
    config_path = get_project_root() / "config.json"
    if not config_path.exists():
        return {}
    with open(config_path, "r", encoding="utf-8") as f:
        return json.load(f)


def resolve_path(value, key) -> Path:
    """Turns a configured path into an absolute one. Relative paths are relative to the project root."""
    path = Path(value or DEFAULT_PATHS[key])
    return path if path.is_absolute() else get_project_root() / path


def get_input_directory() -> Path:
    """Reads config.json to find the input directory."""
    input_dir = resolve_path(load_settings().get("input_directory"), "input_directory")
    input_dir.mkdir(parents=True, exist_ok=True)
    return input_dir


def safe_filename(name: str) -> str:
    """Makes a Drive/Classroom title usable as a single Windows file name (no ':' streams, no '../')."""
    name = _INVALID_CHARS.sub('_', name).strip().rstrip('. ')
    if not name or name.split('.')[0].upper() in _RESERVED_NAMES:
        name = '_' + name
    return name


def _list_all(list_method, key, **kwargs):
    """Follows nextPageToken so courses/materials beyond the first page aren't lost."""
    items, token = [], None
    while True:
        response = list_method(pageToken=token, **kwargs).execute()
        items += response.get(key, [])
        token = response.get('nextPageToken')
        if not token:
            return items


def get_active_courses(creds):
    """Returns a list of active courses without prompting the user."""
    classroom_service = build('classroom', 'v1', credentials=creds)
    return _list_all(classroom_service.courses().list, 'courses', courseStates=['ACTIVE'])


def get_course_materials(creds, course_id):
    """Returns a list of downloadable dictionaries for a specific course."""
    classroom_service = build('classroom', 'v1', credentials=creds)
    materials = _list_all(classroom_service.courses().courseWorkMaterials().list, 'courseWorkMaterial', courseId=course_id)

    downloadable_files = []
    for item in materials:
        for material in item.get('materials', []):
            if 'driveFile' in material:
                drive_file = material['driveFile']['driveFile']
                downloadable_files.append({
                    'id': drive_file['id'],
                    'title': drive_file.get('title') or drive_file['id']
                })
    return downloadable_files


def download_selected_files(creds, files, save_dir):
    """Downloads a list of file dictionaries. A failed file is reported and skipped. Returns how many succeeded."""
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    drive_service = build('drive', 'v3', credentials=creds)
    ok = 0
    for f in files:
        try:
            download_file(drive_service, f['id'], f['title'], save_dir)
            ok += 1
        except Exception as e:
            print(f"[!] Failed to download {f['title']}: {e}")
    return ok


def _save_token(token_path, creds):
    # Owner-only permissions where the OS supports them (POSIX); the token grants Drive read access.
    fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as token:
        token.write(creds.to_json())
    os.chmod(token_path, 0o600)


def authenticate_google():
    """Handles OAuth 2.0 authentication. Raises FileNotFoundError if credentials.json is missing."""
    creds = None
    base_dir = get_project_root()
    token_path = base_dir / "token.json"
    credentials_path = base_dir / "credentials.json"

    if token_path.exists():
        try:
            with open(token_path, "r", encoding="utf-8") as f:
                info = json.load(f)
            granted = info.get('scopes')
            # A token saved with fewer scopes would "work" until the first 403
            if not granted or set(SCOPES) <= set(granted):
                creds = Credentials.from_authorized_user_info(info, SCOPES)
        except (ValueError, KeyError):
            creds = None  # unreadable token: sign in again

    if creds and not creds.valid:
        if creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                _save_token(token_path, creds)
            except RefreshError:
                print("[i] The saved Google sign-in expired or was revoked. Signing in again...")
                creds = None
        else:
            creds = None

    if not creds:
        if not credentials_path.exists():
            raise FileNotFoundError(f"{credentials_path.name} not found in {base_dir}. Download your OAuth client file from Google Cloud Console.")
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
        creds = flow.run_local_server(port=0)
        _save_token(token_path, creds)
    return creds


def download_file(drive_service, file_id, file_name, save_dir):
    """Downloads (or exports, for Google Docs/Slides/Sheets) a single Drive file into save_dir."""
    mime = drive_service.files().get(fileId=file_id, fields='mimeType', supportsAllDrives=True).execute()['mimeType']
    name = safe_filename(file_name)

    if mime.startswith('application/vnd.google-apps.'):
        kind = mime.rsplit('.', 1)[1]
        if kind not in GOOGLE_EXPORTS:
            raise ValueError(f"it is a Google {kind}, which has no document to download")
        export_mime, ext = GOOGLE_EXPORTS[kind]
        request = drive_service.files().export_media(fileId=file_id, mimeType=export_mime)
        if not name.lower().endswith(ext):
            name += ext
    else:
        request = drive_service.files().get_media(fileId=file_id, supportsAllDrives=True)

    file_path = Path(save_dir) / name
    part_path = file_path.with_name(file_path.name + ".part")  # unknown extension: the parser ignores leftovers

    print(f"Downloading {name}...")
    try:
        with io.FileIO(part_path, mode='wb') as fh:
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                status, done = downloader.next_chunk(num_retries=5)  # retries 429/5xx with backoff
                print(f"Download {int(status.progress() * 100)}%.")
        os.replace(part_path, file_path)
    except BaseException:
        part_path.unlink(missing_ok=True)
        raise
    print(f"Saved to {file_path}")


def interactive_sync():
    """Main CLI menu to select classes and download materials.
    Returns False if the user typed 'exit' (skip vault generation), True otherwise."""
    try:
        creds = authenticate_google()
        print("\nFetching active courses...")
        courses = get_active_courses(creds)
    except Exception as e:
        print(f"[!] Google Classroom is unavailable: {e}")
        print("[i] Continuing with the files already in the input folder.")
        return True

    if not courses:
        print("No active courses found.")
        return True

    # --- MAIN APPLICATION LOOP ---
    while True:
        # 1. Select a Class
        print("\n==============================")
        print("      AVAILABLE CLASSES       ")
        print("==============================")
        for i, course in enumerate(courses):
            print(f"[{i}] {course.get('name')}")

        selected_course = None
        while True:
            user_input = input("\nEnter class number, 'back', 'done' (to parse), or 'exit': ").strip().lower()

            if user_input == 'done':
                print("\n[i] Sync complete. Proceeding to Markdown generation...")
                return True
            if user_input == 'exit':
                print("Exiting Classroom Sync. Vault generation skipped.")
                return False
            if user_input == 'back':
                print("[i] You are already at the main menu.")
                continue

            try:
                course_idx = int(user_input)
                if 0 <= course_idx < len(courses):
                    selected_course = courses[course_idx]
                    break
                else:
                    print(f"[!] Invalid selection. Please enter a number between 0 and {len(courses) - 1}.")
            except ValueError:
                print("[!] Invalid input. Please enter a valid number, 'back', or 'exit'.")

        # 2. Fetch Materials for that Class
        course_name = selected_course.get('name') or selected_course['id']
        print(f"\nFetching materials for '{course_name}'...")
        try:
            downloadable_files = get_course_materials(creds, selected_course['id'])
        except Exception as e:
            print(f"[!] Could not fetch materials: {e}")
            continue

        if not downloadable_files:
            print("\n[i] No Drive materials found for this class.")
            input("Press Enter to return to the class list...")
            continue  # Skips the rest of the loop and goes back to AVAILABLE CLASSES

        # 3. Select Files to Download
        print(f"\n--- Materials for {course_name} ---")
        for i, f in enumerate(downloadable_files):
            print(f"[{i}] {f['title']}")

        while True:
            selection = input("\nEnter file numbers (e.g., 0, 2), 'all', 'back', 'done', or 'exit': ").strip().lower()

            if selection == 'done':
                print("\n[i] Sync complete. Proceeding to Markdown generation...")
                return True
            if selection == 'exit':
                print("Exiting Classroom Sync. Vault generation skipped.")
                return False
            if selection == 'back':
                break

            if selection == 'all':
                to_download = downloadable_files
            else:
                raw_indices = selection.replace(',', ' ').split()
                valid = True
                indices = []

                for x in raw_indices:
                    if x.isdigit() and 0 <= int(x) < len(downloadable_files):
                        indices.append(int(x))
                    else:
                        print(f"[!] '{x}' is not a valid file number.")
                        valid = False
                        break

                if not valid:
                    continue
                if not indices:
                    print("[!] No numbers entered. Please try again.")
                    continue

                to_download = [downloadable_files[i] for i in sorted(set(indices))]

            # One folder per course, so same-named files from different courses don't overwrite each other
            save_dir = get_input_directory() / safe_filename(course_name)
            print(f"\nSaving files to: {save_dir}")
            ok = download_selected_files(creds, to_download, save_dir)
            print(f"\n[SUCCESS] Downloaded {ok}/{len(to_download)} file(s). You can select more files, or type 'done' / 'back'.")

if __name__ == '__main__':
    interactive_sync()
