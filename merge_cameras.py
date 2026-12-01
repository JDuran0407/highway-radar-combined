import datetime
import json
import lzma
import os
import urllib.request

ALPR_URL = "https://github.com"
LOCAL_BASE_CANDIDATES = ["base_cameras.excam", "base_cameras.xz"]
BASE_EXCAM_URL = ""

OUTPUT_EXCAM = "combined_cameras.excam"
POINTER_FILE = "update.json"
REPO_RAW_BASE = os.environ.get("REPO_RAW_BASE", "")


def parse_excam_bytes(compressed_data):
    raw_text = lzma.decompress(compressed_data).decode("utf-8")
    lines = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if "_meta" not in obj:
            lines.append(json.dumps(obj, separators=(",", ":")))
    return lines


def read_excam_from_url(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req) as resp:
        return parse_excam_bytes(resp.read())


def read_excam_from_file(filepath):
    with open(filepath, "rb") as f:
        return parse_excam_bytes(f.read())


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
    alpr_entries = read_excam_from_url(ALPR_URL)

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
