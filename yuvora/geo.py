from __future__ import annotations

import math
import re

EARTH_RADIUS_KM = 6371.0088

STUDENT_LOCATION_PRESETS: dict[str, dict] = {
    "iit_mandi": {
        "label": "IIT Mandi (Kamand)",
        "city": "Mandi",
        "pincode": "175075",
        "lat": 31.7754,
        "lng": 76.9861,
        "source": "campus",
    },
    "mandi": {
        "label": "Mandi",
        "city": "Mandi",
        "pincode": "175001",
        "lat": 31.7084,
        "lng": 76.9318,
        "source": "manual",
    },
    "nit_hamirpur": {
        "label": "NIT Hamirpur",
        "city": "Hamirpur",
        "pincode": "177005",
        "lat": 31.7084,
        "lng": 76.5274,
        "source": "campus",
    },
    "hamirpur": {
        "label": "Hamirpur",
        "city": "Hamirpur",
        "pincode": "177001",
        "lat": 31.6862,
        "lng": 76.5213,
        "source": "manual",
    },
    "hpu_shimla": {
        "label": "HPU Shimla",
        "city": "Shimla",
        "pincode": "171005",
        "lat": 31.1128,
        "lng": 77.1404,
        "source": "campus",
    },
    "st_bedes_shimla": {
        "label": "St. Bede's Shimla",
        "city": "Shimla",
        "pincode": "171002",
        "lat": 31.1014,
        "lng": 77.1846,
        "source": "campus",
    },
    "shimla": {
        "label": "Shimla",
        "city": "Shimla",
        "pincode": "171001",
        "lat": 31.1048,
        "lng": 77.1734,
        "source": "manual",
    },
    "coep_pune": {
        "label": "COEP Pune",
        "city": "Pune",
        "pincode": "411005",
        "lat": 18.5293,
        "lng": 73.8565,
        "source": "campus",
    },
    "symbiosis_pune": {
        "label": "Symbiosis Pune",
        "city": "Pune",
        "pincode": "411014",
        "lat": 18.5236,
        "lng": 73.8295,
        "source": "campus",
    },
    "pune": {
        "label": "Pune",
        "city": "Pune",
        "pincode": "411004",
        "lat": 18.5204,
        "lng": 73.8567,
        "source": "manual",
    },
    "mnit_jaipur": {
        "label": "MNIT Jaipur",
        "city": "Jaipur",
        "pincode": "302017",
        "lat": 26.8640,
        "lng": 75.8108,
        "source": "campus",
    },
    "jaipur": {
        "label": "Jaipur",
        "city": "Jaipur",
        "pincode": "302001",
        "lat": 26.9124,
        "lng": 75.7873,
        "source": "manual",
    },
    "davv_indore": {
        "label": "DAVV Indore",
        "city": "Indore",
        "pincode": "452017",
        "lat": 22.6889,
        "lng": 75.8736,
        "source": "campus",
    },
    "indore": {
        "label": "Indore",
        "city": "Indore",
        "pincode": "452001",
        "lat": 22.7196,
        "lng": 75.8577,
        "source": "manual",
    },
    "vnit_nagpur": {
        "label": "VNIT Nagpur",
        "city": "Nagpur",
        "pincode": "440010",
        "lat": 21.1232,
        "lng": 79.0515,
        "source": "campus",
    },
    "nagpur": {
        "label": "Nagpur",
        "city": "Nagpur",
        "pincode": "440001",
        "lat": 21.1458,
        "lng": 79.0882,
        "source": "manual",
    },
    "manit_bhopal": {
        "label": "MANIT Bhopal",
        "city": "Bhopal",
        "pincode": "462003",
        "lat": 23.2148,
        "lng": 77.4066,
        "source": "campus",
    },
    "bhopal": {
        "label": "Bhopal",
        "city": "Bhopal",
        "pincode": "462001",
        "lat": 23.2599,
        "lng": 77.4126,
        "source": "manual",
    },
    "graphic_era_dehradun": {
        "label": "Graphic Era Dehradun",
        "city": "Dehradun",
        "pincode": "248002",
        "lat": 30.2686,
        "lng": 77.9949,
        "source": "campus",
    },
    "dehradun": {
        "label": "Dehradun",
        "city": "Dehradun",
        "pincode": "248001",
        "lat": 30.3165,
        "lng": 78.0322,
        "source": "manual",
    },
    "pec_chandigarh": {
        "label": "PEC Chandigarh",
        "city": "Chandigarh",
        "pincode": "160012",
        "lat": 30.7672,
        "lng": 76.7866,
        "source": "campus",
    },
    "chandigarh": {
        "label": "Chandigarh",
        "city": "Chandigarh",
        "pincode": "160017",
        "lat": 30.7333,
        "lng": 76.7794,
        "source": "manual",
    },
    "nit_trichy": {
        "label": "NIT Trichy",
        "city": "Tiruchirappalli",
        "pincode": "620015",
        "lat": 10.7589,
        "lng": 78.8132,
        "source": "campus",
    },
    "coimbatore": {
        "label": "Coimbatore",
        "city": "Coimbatore",
        "pincode": "641001",
        "lat": 11.0168,
        "lng": 76.9558,
        "source": "manual",
    },
    "mysuru": {
        "label": "Mysuru",
        "city": "Mysuru",
        "pincode": "570001",
        "lat": 12.2958,
        "lng": 76.6394,
        "source": "manual",
    },
    "kochi": {
        "label": "Kochi",
        "city": "Kochi",
        "pincode": "682001",
        "lat": 9.9312,
        "lng": 76.2673,
        "source": "manual",
    },
    "bhu_varanasi": {
        "label": "BHU Varanasi",
        "city": "Varanasi",
        "pincode": "221005",
        "lat": 25.2677,
        "lng": 82.9913,
        "source": "campus",
    },
    "surat": {
        "label": "Surat",
        "city": "Surat",
        "pincode": "395003",
        "lat": 21.1702,
        "lng": 72.8311,
        "source": "manual",
    },
    "vadodara": {
        "label": "Vadodara",
        "city": "Vadodara",
        "pincode": "390001",
        "lat": 22.3072,
        "lng": 73.1812,
        "source": "manual",
    },
    "visakhapatnam": {
        "label": "Visakhapatnam",
        "city": "Visakhapatnam",
        "pincode": "530001",
        "lat": 17.6868,
        "lng": 83.2185,
        "source": "manual",
    },
    "bhubaneswar": {
        "label": "Bhubaneswar",
        "city": "Bhubaneswar",
        "pincode": "751001",
        "lat": 20.2961,
        "lng": 85.8245,
        "source": "manual",
    },
}

CITY_PRESETS: dict[str, dict] = {
    key: preset for key, preset in STUDENT_LOCATION_PRESETS.items() if preset.get("source") == "manual"
}
LOCATION_PRESETS: dict[str, dict] = STUDENT_LOCATION_PRESETS

_ALIASES: dict[str, str] = {
    "trichy": "nit_trichy",
    "mysore": "mysuru",
    "vizag": "visakhapatnam",
    "banaras": "bhu_varanasi",
    "kamand": "iit_mandi",
}


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    a = max(0.0, min(1.0, a))
    return 2.0 * EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def bounding_box(lat: float, lng: float, radius_km: float) -> tuple[float, float, float, float]:
    """Return (min_lat, max_lat, min_lng, max_lng) enclosing radius_km around (lat, lng)."""
    r_km = max(0.0, float(radius_km))
    lat_delta = math.degrees(r_km / EARTH_RADIUS_KM)
    min_lat = max(-90.0, lat - lat_delta)
    max_lat = min(90.0, lat + lat_delta)

    cos_lat = math.cos(math.radians(lat))
    if abs(cos_lat) < 1e-6 or min_lat <= -90.0 or max_lat >= 90.0:
        min_lng, max_lng = -180.0, 180.0
    else:
        lng_delta = math.degrees(r_km / (EARTH_RADIUS_KM * cos_lat))
        min_lng = max(-180.0, lng - lng_delta)
        max_lng = min(180.0, lng + lng_delta)
    return (min_lat, max_lat, min_lng, max_lng)


def round_coord(value: float, decimals: int = 2) -> float:
    """Round a coordinate (~1.1 km privacy grid at 2 decimal places)."""
    return round(float(value), decimals)


def format_distance(dist_km: float | None) -> str:
    """Format distance in km into a coarse, privacy-friendly display label."""
    if dist_km is None:
        return ""
    if dist_km <= 1.0:
        return "Within 1 km"
    if dist_km <= 25.0:
        return f"~{round(dist_km)} km away"
    return "25+ km away"


def proximity_rank_score(
    dist_km: float | None,
    skill_ratio: float,
    verified: bool,
    age_days: float,
    is_remote: bool,
) -> float:
    """Composite relevance score combining proximity, skill overlap, verification, and recency."""
    skill = max(0.0, min(1.0, float(skill_ratio)))
    ver = 1.0 if verified else 0.0
    recency = math.exp(-max(0.0, float(age_days)) / 14.0)

    if is_remote:
        score = 0.65 * skill + 0.25 * ver + 0.10 * recency
        if dist_km is not None:
            score += 0.02 * math.exp(-max(0.0, float(dist_km)) / 25.0)
        return score

    prox = math.exp(-max(0.0, float(dist_km)) / 10.0) if dist_km is not None else 0.0
    return 0.50 * prox + 0.30 * skill + 0.15 * ver + 0.05 * recency


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.strip().lower()).strip()


def resolve_location_preset(query: str, *, allow_campuses: bool = True) -> dict | None:
    """Resolve a location preset by key, label, city, or pincode (case-insensitive)."""
    if not query or not query.strip():
        return None

    presets = STUDENT_LOCATION_PRESETS if allow_campuses else CITY_PRESETS
    raw = query.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "_", raw).strip("_")
    norm_q = _norm(query)

    # 1. Direct key or alias match
    if raw in presets:
        return dict(presets[raw])
    if slug in presets:
        return dict(presets[slug])
    alias_key = _ALIASES.get(norm_q)
    if alias_key and alias_key in presets:
        return dict(presets[alias_key])

    # 2. Exact label match (raw or normalized)
    for preset in presets.values():
        if preset["label"].lower() == raw or _norm(preset["label"]) == norm_q:
            return dict(preset)

    # 3. Exact pincode match (prefer city-level manual preset if shared)
    pin_matches = [p for p in presets.values() if p["pincode"].lower() == raw]
    if pin_matches:
        pin_matches.sort(key=lambda p: 0 if p["source"] == "manual" else 1)
        return dict(pin_matches[0])

    # 4. Exact city match (prefer city-level manual preset over campus)
    city_matches = [
        p for p in presets.values() if p["city"].lower() == raw or _norm(p["city"]) == norm_q
    ]
    if city_matches:
        city_matches.sort(key=lambda p: 0 if p["source"] == "manual" else 1)
        return dict(city_matches[0])

    # 5. Substring match on normalized label or city
    if len(norm_q) >= 3:
        for preset in presets.values():
            if norm_q in _norm(preset["label"]):
                return dict(preset)
        for preset in presets.values():
            if norm_q in _norm(preset["city"]):
                return dict(preset)

    return None
