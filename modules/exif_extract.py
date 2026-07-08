"""
straightforward EXIF pull - camera info + GPS if it's there. same
extraction logic already proven out in the other tools, just standalone
here since this project doesn't share a codebase with them.
"""

from io import BytesIO
from PIL import Image
from PIL.ExifTags import TAGS, GPSTAGS


def _dms_to_decimal(dms, ref):
    degrees, minutes, seconds = dms
    decimal = float(degrees) + float(minutes) / 60 + float(seconds) / 3600
    if ref in ("S", "W"):
        decimal = -decimal
    return decimal


def extract_exif(file_bytes):
    result = {"ok": True, "has_gps": False, "gps": None, "camera": {}, "timestamp": None, "warnings": []}
    try:
        img = Image.open(BytesIO(file_bytes))
        result["dimensions"] = f"{img.width}x{img.height}"

        exif_data = img.getexif()
        if not exif_data:
            result["warnings"].append("No EXIF data - likely stripped (common on social media re-uploads).")
            return result

        gps_info = {}
        for tag_id, value in exif_data.items():
            tag = TAGS.get(tag_id, tag_id)
            if tag == "GPSInfo":
                try:
                    gps_ifd = exif_data.get_ifd(0x8825)
                except Exception:
                    gps_ifd = value if isinstance(value, dict) else {}
                for gps_tag_id, gps_value in gps_ifd.items():
                    gps_info[GPSTAGS.get(gps_tag_id, gps_tag_id)] = gps_value
            elif tag in ("Make", "Model", "Software"):
                result["camera"][tag] = str(value)
            elif tag == "DateTime":
                result["timestamp"] = str(value)

        if gps_info and "GPSLatitude" in gps_info and "GPSLongitude" in gps_info:
            lat = _dms_to_decimal(gps_info["GPSLatitude"], gps_info.get("GPSLatitudeRef", "N"))
            lon = _dms_to_decimal(gps_info["GPSLongitude"], gps_info.get("GPSLongitudeRef", "E"))
            result["has_gps"] = True
            result["gps"] = {"lat": lat, "lon": lon}
        elif not result["camera"] and not result["timestamp"]:
            result["warnings"].append("EXIF block present but empty after parsing.")

    except Exception as e:
        result["ok"] = False
        result["error"] = f"Could not parse image: {e}"

    return result
