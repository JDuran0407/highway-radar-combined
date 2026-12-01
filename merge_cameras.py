import datetime
import gzip
import io
import json
import lzma
import os
import urllib.parse
import urllib.request
import zipfile

OVERPASS_HOSTS = [
    "overpass-api.de",
    "overpass.private.coffee",
]

OVERPASS_QUERY = """
[out:json][timeout:180][maxsize:536870912];
area["ISO3166-1"="US"][admin_level=2]->.searchArea;
node["man_made"="surveillance"]["surveillance:type"~"^alpr$",i](area.searchArea);
out body;
""".strip()

LOCAL_BASE_CANDIDATES = [
    "base_cameras.excam",
    "V143ExCam.excam",
    "V143ExCam.json",
    "base_cameras.json",
]

OUTPUT_EXCAM = "combined_cameras.excam"
POINTER_FILE = "update.json"
REPO_RAW_BASE = os.environ.get("REPO_RAW_BASE", "")

COMPASS_MAP = {
    "N": 0, "NNE": 22, "NE": 45, "ENE": 67,
    "E": 90, "ESE": 112, "SE": 135, "SSE": 157,
    "S": 180, "SSW": 202, "SW": 225, "WSW": 247,
    "W": 270, "WNW": 292, "NW": 315, "NNW": 337,
}


def parse_directions(raw_dir):
    if not raw_dir:
        return None
    dirs = []
    for part in str(raw_dir).replace(",", ";").split(";"):
        token = part.strip().upper()
        if not token:
            continue
        if token in COMPASS_MAP:
            dirs.append(COMPASS_MAP[token])
        else:
            try:
                val = int(round(float(token))) % 360
                dirs.append(val)
            except ValueError:
                pass
    return sorted(set(dirs)) if dirs else None


def fetch_alpr_from_overpass():
    encoded = urllib.parse.urlencode({"data": OVERPASS_QUERY}).encode("utf-8")
    last_err = None
    data = None
    for host in OVERPASS_HOSTS:
        endpoint = "https://" + host + "/api/interpreter"
        try:
            print(f"Querying {endpoint} for US ALPR cameras...")
            req = urllib.request.Request(
                endpoint,
                data=encoded,
                headers={"User-Agent": "HighwayRadar-ExCam-Builder/1.0"},
            )
            with urllib.request.urlopen(req, timeout=200) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except Exception as e:
            print(f"Endpoint failed ({e}), trying backup...")
            last_err = e

    if data is None:
        raise RuntimeError(f"All Overpass endpoints failed: {last_err}")

    lines = []
    for el in data.get("elements", []):
        if el.get("type") != "node":
            continue
        lat = el.get("lat")
        lon = el.get("lon")
        if lat is None or lon is None:
            continue
        tags = el.get("tags", {})
        entry = {
            "lat": round(float(lat), 6),
            "lon": round(float(lon), 6),
            "flg": 8192,
        }
        dirs = parse_directions(tags.get("direction") or tags.get("camera:direction"))
        if dirs:
            entry["dir"] = dirs
        brand = tags.get("manufacturer") or tags.get("operator") or tags.get("brand")
        entry["str"] = f"{brand} ALPR" if brand else "ALPR"
        lines.append(json.dumps(entry, separators=(",", ":")))
    return lines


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

    alpr_entries = fetch_alpr_from_overpass()
    print(f"Loaded {len(alpr_entries)} live US ALPR cameras.")

    base_entries = []
    local_file = next((f for f in LOCAL_BASE_CANDIDATES if os.path.exists(f)), None)
    if local_file:
        print(f"Loading local base file ({local_file})...")
        base_entries = read_excam_from_file(local_file)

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
