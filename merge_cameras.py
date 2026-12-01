import datetime
import gzip
import io
import json
import lzma
import os
import urllib.request
import zipfile

ALPR_URL = "https://github.com"
ALPR_API_URL = "https://github.com"
LOCAL_BASE_CANDIDATES = [
    "base_cameras.excam",
    "V143ExCam.excam",
    "V143ExCam.json",
    "base_cameras.json",
]
BASE_EXCAM_URL = ""

OUTPUT_EXCAM = "combined_cameras.excam"
POINTER_FILE = "update.json"
REPO_RAW_BASE = os.environ.get("REPO_RAW_BASE", "")


def decode_bytes_auto(data):
    if data.startswith(b"\xfd7zXZ\x00") or data.startswith(b"\x5d\x00\x00"):
        return lzma.decompress(data).decode("utf-8")
    if data.startswith(b"\x1f\x8b"):
        return gzip.decompress(data).decode("utf-8")
    if data.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for name in zf.namelist():
                if name.endswith((".excam", ".json")) and not name.startswith("__MACOSX"):
                    return decode_bytes_auto(zf.read(name))
    return data.decode("utf-8", errors="replace")


def parse_excam_text(raw_text):
    lines = []
    stripped = raw_text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("<"):
        raise ValueError("Downloaded HTML instead of camera data.")
    if stripped.startswith("["):
        for obj in json.loads(stripped):
            if isinstance(obj, dict) and "_meta" not in obj:
                lines.append(json.dumps(obj, separators=(",", ":")))
    else:
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and "_meta" not in obj:
                lines.append(json.dumps(obj, separators=(",", ":")))
    return lines


def fetch_url_bytes(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req) as resp:
        return resp.read()


def read_alpr_entries():
    try:
        raw_text = decode_bytes_auto(fetch_url_bytes(ALPR_URL))
        return parse_excam_text(raw_text)
    except Exception as first_err:
        print(f"Direct ALPR URL fallback triggered ({first_err}); checking GitHub releases API...")
        api_data = json.loads(fetch_url_bytes(ALPR_API_URL).decode("utf-8"))
        for asset in api_data.get("assets", []):
            name = asset.get("name", "")
            if name.endswith((".excam", ".geojson", ".json")):
                dl_url = asset["browser_download_url"]
                print(f"Found release asset: {name}")
                raw_text = decode_bytes_auto(fetch_url_bytes(dl_url))
                return parse_excam_text(raw_text)
        raise RuntimeError("Could not find a valid ALPR asset in latest release.")


def read_excam_from_url(url):
    raw_text = decode_bytes_auto(fetch_url_bytes(url))
    return parse_excam_text(raw_text)


def read_excam_from_file(filepath):
    with open(filepath, "rb") as f:
        raw_text = decode_bytes_auto(f.read())
    return parse_excam_text(raw_text)


def get_next_revision():
    if os.path.exists(POINTER_FILE):
        with open(POINTER_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("_link", {}).get("revision", 0) + 1
    return 1


def main():
    today_str = datetime.date.today().isoformat()
    revision = get_next_revision()

    print("Downloading ALPR database...")
    alpr_entries = read_alpr_entries()
    print(f"Loaded {len(alpr_entries)} ALPR cameras.")

    base_entries = []
    local_file = next((f for f in LOCAL_BASE_CANDIDATES if os.path.exists(f)), None)
    if local_file:
        print(f"Loading local base file ({local_file})...")
        base_entries = read_excam_from_file(local_file)
    elif BASE_EXCAM_URL:
        print("Downloading base Speed/Red Light database...")
        base_entries = read_excam_from_url(BASE_EXCAM_URL)
    else:
        print("No base file or URL provided; building ALPR-only database.")

    print(f"Loaded {len(base_entries)} Speed/Red Light cameras.")

    meta_line = json.dumps(
        {
            "_meta": {
                "date": today_str,
                "name": "Combined Speed, Red Light & ALPR",
                "revision": revision,
            }
        },
        separators=(",", ":"),
    )

    all_lines = [meta_line] + base_entries + alpr_entries
    payload = ("\n".join(all_lines) + "\n").encode("utf-8")

    print(f"Compressing {len(base_entries) + len(alpr_entries)} total cameras...")
    with lzma.open(OUTPUT_EXCAM, "wb", preset=9) as f:
        f.write(payload)

    pointer_data = {
        "_link": {
            "dataUrl": f"{REPO_RAW_BASE}/{OUTPUT_EXCAM}",
            "date": today_str,
            "revision": revision,
        }
    }
    with open(POINTER_FILE, "w", encoding="utf-8") as f:
        json.dump(pointer_data, f, indent=2)

    print(f"Done! Revision {revision} written.")


if __name__ == "__main__":
    main()
