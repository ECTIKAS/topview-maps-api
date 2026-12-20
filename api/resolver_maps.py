from http.server import BaseHTTPRequestHandler
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

PATRONES_COORDS_URL = [
    r"!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)",
    r"@(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"[?&](?:q|query|ll)=(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"ll=(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"center=(-?\d{1,2}(?:\.\d+)?)%2C(-?\d{1,3}(?:\.\d+)?)",
]


def extraer_url_limpia(texto: str) -> str:
    if not texto:
        return ""
    m = re.search(r"https?://\S+", texto.strip())
    if not m:
        return ""
    return m.group(0).rstrip(").,;\"'")


def extraer_coords_url(url: str):
    if not url:
        return None
    for patron in PATRONES_COORDS_URL:
        matches = list(re.finditer(patron, url))
        if matches:
            m = matches[-1] if "!3d" in patron else matches[0]
            lat, lng = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def extraer_direccion_url(url: str) -> str:
    if not url:
        return ""
    m_place = re.search(r"/maps/place/([^/?#]+)", url, re.IGNORECASE)
    if m_place:
        texto = unquote(m_place.group(1).replace("+", " ")).strip()
        if texto and not texto.startswith("@"):
            return texto

    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    for key in ("q", "query"):
        vals = qs.get(key)
        if vals and vals[0]:
            candidato = unquote(vals[0].replace("+", " ")).strip()
            if not re.match(r"^-?\d{1,2}(?:\.\d+)?\s*,\s*-?\d{1,3}(?:\.\d+)?$", candidato):
                return candidato
    return ""


def separar_nombre_y_zona(direccion: str):
    if not direccion:
        return "", ""
    partes = [p.strip() for p in direccion.split(",") if p.strip()]
    nombre = partes[0] if partes else ""
    resto = [p for p in partes[1:] if p.lower() not in ("españa", "spain")]

    for i, p in enumerate(resto):
        if re.match(r"^\d{5}$", p) and i > 0:
            return nombre, resto[i - 1]

    sin_cp = [p for p in resto if not re.match(r"^\d{5}$", p)]
    if len(sin_cp) >= 2:
        return nombre, sin_cp[-2]
    return nombre, (sin_cp[-1] if sin_cp else "")


def _http_get_json(url: str, headers: dict, timeout: int = 6):
    req = Request(url, headers=headers)
    opener = build_opener(HTTPRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
        return json.loads(raw)


def resolver_url_final(url_corta: str) -> str:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        "Cookie": "CONSENT=YES+cb.20210720-07-p0.es+FX+410",
    }
    url_final = url_corta
    try:
        req = Request(url_corta, headers=headers)
        opener = build_opener(HTTPRedirectHandler())
        with opener.open(req, timeout=10) as resp:
            url_final = resp.geturl() or url_corta
            resp.read(16384)
    except HTTPError as exc:
        url_final = exc.geturl() or url_corta
    except (URLError, Exception):
        return url_corta
    return url_final


def geocodificar_direccion(direccion: str):
    if not direccion:
        return None
    api_key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if api_key:
        try:
            endpoint = (
                "https://maps.googleapis.com/maps/api/geocode/json"
                f"?address={quote(direccion)}&region=es&key={quote(api_key)}"
            )
            data = _http_get_json(endpoint, {"User-Agent": USER_AGENT}, timeout=6)
            results = data.get("results") or []
            if results:
                loc = (results[0].get("geometry") or {}).get("location") or {}
                if "lat" in loc and "lng" in loc:
                    return float(loc["lat"]), float(loc["lng"])
        except Exception:
            pass

    try:
        endpoint = (
            "https://nominatim.openstreetmap.org/search"
            f"?format=jsonv2&limit=1&countrycodes=es&q={quote(direccion)}"
        )
        data = _http_get_json(endpoint, {"User-Agent": "ObrasTopView/1.0"}, timeout=6)
        if isinstance(data, list) and data:
            lat = float(data[0]["lat"])
            lng = float(data[0]["lon"])
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    except Exception:
        pass
    return None


class handler(BaseHTTPRequestHandler):
    def _set_cors(self, status=200, body_bytes=b""):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        if body_bytes:
            self.send_header("Content-Length", str(len(body_bytes)))
        self.end_headers()
        if body_bytes:
            self.wfile.write(body_bytes)

    def do_OPTIONS(self):
        self._set_cors(204)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("", "/"):
            body = json.dumps({"ok": True, "service": "resolver_maps"}).encode("utf-8")
            self._set_cors(200, body)
            return
        qs = parse_qs(parsed.query)
        raw = (qs.get("url") or [""])[0]
        self._procesar(raw)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_body = self.rfile.read(length).decode("utf-8", errors="ignore") if length > 0 else "{}"
        try:
            body = json.loads(raw_body)
        except Exception:
            body = {}
        self._procesar(str(body.get("url") or ""))

    def _procesar(self, raw_texto: str):
        url = extraer_url_limpia(raw_texto)
        if not url:
            body = json.dumps({"ok": False, "error": "URL inválida"}).encode("utf-8")
            self._set_cors(400, body)
            return

        url_final = resolver_url_final(url)
        direccion = extraer_direccion_url(url_final)
        nombre, zona = separar_nombre_y_zona(direccion)

        coords = extraer_coords_url(url_final)
        origen_coords = "url"
        if not coords and direccion:
            coords = geocodificar_direccion(direccion)
            origen_coords = "geocoding"

        if not coords:
            body = json.dumps(
                {
                    "ok": False,
                    "url_final": url_final,
                    "nombre": nombre,
                    "zona": zona,
                    "error": "No se pudieron obtener coordenadas fiables del enlace",
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self._set_cors(422, body)
            return

        lat, lng = coords
        body = json.dumps(
            {
                "ok": True,
                "url_final": url_final,
                "lat": lat,
                "lng": lng,
                "nombre": nombre,
                "zona": zona,
                "origen_coords": origen_coords,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self._set_cors(200, body)