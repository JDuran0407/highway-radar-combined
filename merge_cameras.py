import datetime
import gzip
import hashlib
import io
import json
import lzma
import math
import os
import urllib.parse
import urllib.request
import zipfile

LUDENS_URL = "/".join([
    "https:/",
    "github.com",
    "ludensdriver",
    "ALPR-Atlas",
    "releases",
    "latest",
    "download",
    "US.excam",
])

OVERPASS_HOSTS = [
    "overpass-api.de",
    "overpass.private.coffee",
]

US_REGIONS = [
    ("West Coast", 24.0, -125.0, 50.0, -114.0),
    ("Mountain", 24.0, -114.0, 50.0, -102.0),
    ("Plains", 24.0, -102.0, 50.0, -90.0),
    ("Midwest/South", 24.0, -90.0, 50.0, -80.0),
    ("Northeast/East", 24.0, -80.0, 50.0, -66.0),
    ("AK/HI", 18.0, -170.0, 72.0, -129.0),
]

LOCAL_BASE_CANDIDATES = [
    "base_cameras.excam",
    "V143ExCam.excam",
    "V143ExCam.json",
    "base_cameras.json",
]

OUTPUT_EXCAM = "combined_cameras.excam"
POINTER_FILE = "update.json"

COMPASS_MAP = {
    "N": 0, "NNE": 22, "NE": 45, "ENE": 67,
    "E": 90, "ESE": 112, "SE": 135, "SSE": 157,
    "S": 180, "SSW": 202, "SW": 225, "WSW": 247,
    "W": 270, "WNW": 292, "NW": 315, "NNW": 337,
}


def get_raw_base_url():
    repo = os.environ.get("GITHUB_REPOSITORY", "JDuran0407/highway-radar-combined")
    return "https://" + "raw." + "githubusercontent." + "com/" + repo + "/main"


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


def parse_excam_objects(raw_text):
    objects = []
    stripped = raw_text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("<"):
        raise ValueError("Received HTML instead of JSON data.")
    if stripped.startswith("["):
        for obj in json.loads(stripped):
            if isinstance(obj, dict) and "_meta" not in obj:
                objects.append(obj)
    else:
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if isinstance(obj, dict) and "_meta" not in obj:
                objects.append(obj)
    return objects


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
                dirs.append(int(round(float(token))) % 360)
            except ValueError:
                pass
    return sorted(set(dirs)) if dirs else None


def fetch_alpr_fast():
    try:
        print(f"Downloading pre-built ALPR database from {LUDENS_URL}...")
        req = urllib.request.Request(LUDENS_URL, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=45) as resp:
            raw_text = decode_bytes_auto(resp.read())
        entries = parse_excam_objects(raw_text)
        if len(entries) > 1000:
            return entries
    except Exception as e:
        print(f"Pre-built download skipped ({e}); falling back to regional Overpass...")

    seen_ids = set()
    entries = []
    for name, s, w, n, e in US_REGIONS:
        query = f'[out:json][timeout:60];node["surveillance:type"="ALPR"]({s},{w},{n},{e});out body;'
        encoded = urllib.parse.urlencode({"data": query}).encode("utf-8")
        region_data = None
        for host in OVERPASS_HOSTS:
            endpoint = "https://" + host + "/api/interpreter"
            try:
                print(f"Querying {name} via {host}...")
                req = urllib.request.Request(
                    endpoint,
                    data=encoded,
                    headers={"User-Agent": "HighwayRadar-ExCam-Builder/1.0"},
                )
                with urllib.request.urlopen(req, timeout=70) as resp:
                    region_data = json.loads(resp.read().decode("utf-8"))
                break
            except Exception as err:
                print(f"  {host} failed ({err}), trying next...")
        if not region_data:
            raise RuntimeError(f"Failed to fetch region: {name}")

        for el in region_data.get("elements", []):
            nid = el.get("id")
            if nid in seen_ids or el.get("type") != "node":
                continue
            seen_ids.add(nid)
            lat, lon = el.get("lat"), el.get("lon")
            if lat is None or lon is None:
                continue
            tags = el.get("tags", {})
            entry = {"lat": round(float(lat), 6), "lon": round(float(lon), 6), "flg": 8192}
            dirs = parse_directions(tags.get("direction") or tags.get("camera:direction"))
            if dirs:
                entry["dir"] = dirs
            brand = tags.get("manufacturer") or tags.get("operator") or tags.get("brand")
            entry["str"] = f"{brand} ALPR" if brand else "ALPR"
            entries.append(entry)
    return entries


def read_excam_from_file(filepath):
    with open(filepath, "rb") as f:
        raw_text = decode_bytes_auto(f.read())
    return parse_excam_objects(raw_text)
def is_valid_coord(obj):
    try:
        lat = float(obj.get("lat"))
        lon = float(obj.get("lon"))
    except (TypeError, ValueError):
        return False
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return False
    if abs(lat) < 0.001 and abs(lon) < 0.001:
        return False
    return True


def approx_meters(lat1, lon1, lat2, lon2):
    lat_m = (lat1 - lat2) * 111320.0
    lon_m = (lon1 - lon2) * 111320.0 * math.cos(math.radians((lat1 + lat2) * 0.5))
    return math.hypot(lat_m, lon_m)


def directions_overlap(dir1, dir2, tolerance=25):
    if not dir1 or not dir2:
        return True
    for d1 in dir1:
        for d2 in dir2:
            diff = abs((int(d1) - int(d2) + 180) % 360 - 180)
            if diff <= tolerance:
                return True
    return False


def deduplicate_cameras(base_objs, alpr_objs, cross_radius_m=20.0, self_radius_m=15.0):
    cell_deg = 0.0005
    base_grid = {}
    clean_base = []

    for obj in base_objs:
        if not is_valid_coord(obj):
            continue
        lat, lon = float(obj["lat"]), float(obj["lon"])
        clean_base.append(obj)
        cell = (int(lat / cell_deg), int(lon / cell_deg))
        base_grid.setdefault(cell, []).append((lat, lon))

    alpr_grid = {}
    clean_alpr = []
    dropped_cross = 0
    dropped_self = 0

    for obj in alpr_objs:
        if not is_valid_coord(obj):
            continue
        lat, lon = float(obj["lat"]), float(obj["lon"])
        cx, cy = int(lat / cell_deg), int(lon / cell_deg)

        near_base = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for blat, blon in base_grid.get((cx + dx, cy + dy), ()):
                    if approx_meters(lat, lon, blat, blon) <= cross_radius_m:
                        near_base = True
                        break
                if near_base:
                    break
            if near_base:
                break

        if near_base:
            dropped_cross += 1
            continue

        dirs = obj.get("dir")
        dup_alpr = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for alat, alon, adirs in alpr_grid.get((cx + dx, cy + dy), ()):
                    if approx_meters(lat, lon, alat, alon) <= self_radius_m and directions_overlap(dirs, adirs):
                        dup_alpr = True
                        break
                if dup_alpr:
                    break
            if dup_alpr:
                break

        if dup_alpr:
            dropped_self += 1
            continue

        clean_alpr.append(obj)
        alpr_grid.setdefault((cx, cy), []).append((lat, lon, dirs))

    print(
        f"Deduplication complete: removed {dropped_cross} ALPRs overlapping speed/red-light cameras "
        f"and {dropped_self} same-direction ALPR duplicates."
    )
    return clean_base + clean_alpr


def compute_camera_hash(camera_lines):
    digest = hashlib.sha256()
    for line in camera_lines:
        digest.update(line.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def get_next_revision():
    if os.path.exists(POINTER_FILE):
        with open(POINTER_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("_link", {}).get("revision", 0) + 1
    return 1


def main():
    alpr_objs = fetch_alpr_fast()
    print(f"Loaded {len(alpr_objs)} raw US ALPR cameras.")

    base_objs = []
    local_file = next((f for f in LOCAL_BASE_CANDIDATES if os.path.exists(f)), None)
    if local_file:
        print(f"Loading local base file ({local_file})...")
        base_objs = read_excam_from_file(local_file)

    print(f"Loaded {len(base_objs)} raw Speed/Red Light cameras.")

    merged_objs = deduplicate_cameras(base_objs, alpr_objs)
    camera_lines = [json.dumps(obj, separators=(",", ":")) for obj in merged_objs]
    new_hash = compute_camera_hash(camera_lines)

    if os.path.exists(OUTPUT_EXCAM) and os.path.exists(POINTER_FILE):
        try:
            existing_objs = read_excam_from_file(OUTPUT_EXCAM)
            existing_lines = [json.dumps(obj, separators=(",", ":")) for obj in existing_objs]
            if compute_camera_hash(existing_lines) == new_hash:
                print("No camera changes detected; skipping rebuild and revision bump.")
                return
        except Exception as err:
            print(f"Could not read existing archive ({err}); proceeding with rebuild.")

    today_str = datetime.date.today().isoformat()
    revision = get_next_revision()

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

    all_lines = [meta_line] + camera_lines
    payload = ("\n".join(all_lines) + "\n").encode("utf-8")

    print(f"Compressing {len(camera_lines)} deduplicated cameras...")
    with lzma.open(OUTPUT_EXCAM, "wb", preset=9) as f:
        f.write(payload)

    pointer_data = {
        "_link": {
            "dataUrl": f"{get_raw_base_url()}/{OUTPUT_EXCAM}",
            "date": today_str,
            "revision": revision,
        }
    }
    with open(POINTER_FILE, "w", encoding="utf-8") as f:
        json.dump(pointer_data, f, indent=2)

    print(f"Done! Revision {revision} written.")


if __name__ == "__main__":
    main()
