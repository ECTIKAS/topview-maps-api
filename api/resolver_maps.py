from http.server import BaseHTTPRequestHandler
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

PATRONES_COORDS = [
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


def extraer_coords(texto: str):
    if not texto:
        return None
    for patron in PATRONES_COORDS:
        matches = list(re.finditer(patron, texto))
        if matches:
            m = matches[-1] if "!3d" in patron else matches[0]
            lat, lng = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lng <= 180:
                return lat, lng
    return None


def extraer_nombre_url(url: str) -> str:
    if not url:
        return ""
    m_place = re.search(r"/maps/place/([^/?#]+)", url, re.IGNORECASE)
    if m_place:
        nombre = unquote(m_place.group(1).replace("+", " ")).strip()
        if nombre and not nombre.startswith("@"):
            return nombre

    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    for key in ("q", "query"):
        vals = qs.get(key)
        if vals and vals[0]:
            candidato = unquote(vals[0].replace("+", " ")).strip()
            if not re.match(r"^-?\d{1,2}(?:\.\d+)?\s*,\s*-?\d{1,3}(?:\.\d+)?$", candidato):
                return candidato
    return ""


def extraer_nombre_html(html: str) -> str:
    if not html:
        return ""
    for patron in [
        r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
        r"<title[^>]*>([^<]+)</title>",
    ]:
        m = re.search(patron, html, re.IGNORECASE)
        if m:
            titulo = re.sub(r"\s*[-–|]\s*Google Maps.*$", "", m.group(1), flags=re.IGNORECASE).strip()
            if titulo and titulo.lower() not in ("google maps", "antes de ir a google maps"):
                return titulo
    return ""


def _http_get_json(url: str, headers: dict, timeout: int = 6):
    req = Request(url, headers=headers)
    opener = build_opener(HTTPRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
        return json.loads(raw)


def resolver_con_urllib(url_corta: str):
    headers = {
        "User-Agent": USER_AGENT,
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        "Cookie": "CONSENT=YES+cb.20210720-07-p0.es+FX+410",
    }
    url_final = url_corta
    html = ""
    try:
        req = Request(url_corta, headers=headers)
        opener = build_opener(HTTPRedirectHandler())
        with opener.open(req, timeout=10) as resp:
            url_final = resp.geturl() or url_corta
            html = resp.read(300000).decode("utf-8", errors="ignore")
    except HTTPError as exc:
        url_final = exc.geturl() or url_corta
    except (URLError, Exception):
        return url_corta, "", None

    coords = extraer_coords(url_final) or extraer_coords(html)
    if not coords:
        m_canon = re.search(r"https://www\.google\.[a-z.]+/maps[^\s\"'<>)]+", html)
        if m_canon:
            url_final = m_canon.group(0)
            coords = extraer_coords(url_final)
    return url_final, html, coords


def buscar_bar_cercano(lat: float, lng: float):
    nombre = ""
    zona = ""

    api_key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if api_key:
        try:
            endpoint = (
                "https://maps.googleapis.com/maps/api/place/nearbysearch/json"
                f"?location={lat},{lng}&radius=25&type=bar&key={quote(api_key)}"
            )
            data = _http_get_json(endpoint, {"User-Agent": USER_AGENT}, timeout=6)
            results = data.get("results") or []
            if results:
                nombre = (results[0].get("name") or "").strip()
                vicinity = (results[0].get("vicinity") or "").strip()
                if vicinity:
                    zona = vicinity.split(",")[-1].strip()
                if nombre:
                    return nombre, zona
        except Exception:
            pass

    try:
        endpoint = (
            "https://nominatim.openstreetmap.org/reverse"
            f"?format=jsonv2&lat={lat}&lon={lng}&zoom=19&addressdetails=1"
        )
        data = _http_get_json(endpoint, {"User-Agent": "ObrasTopView/1.0"}, timeout=6)
        addr = data.get("address") or {}
        nombre = (
            data.get("name")
            or addr.get("amenity")
            or addr.get("bar")
            or addr.get("pub")
            or addr.get("cafe")
            or ""
        ).strip()
        zona = (
            addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("suburb")
            or ""
        ).strip()
    except Exception:
        pass

    return nombre, zona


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

        url_final, html, coords = resolver_con_urllib(url)
        if not coords:
            body = json.dumps(
                {
                    "ok": False,
                    "url_final": url_final,
                    "error": "No se pudieron extraer coordenadas del enlace",
                },
                ensure_ascii=False,
            ).encode("utf-8")
            self._set_cors(422, body)
            return

        lat, lng = coords
        nombre = extraer_nombre_url(url_final) or extraer_nombre_html(html)
        nombre_geo, zona = buscar_bar_cercano(lat, lng)
        if not nombre:
            nombre = nombre_geo

        body = json.dumps(
            {
                "ok": True,
                "url_final": url_final,
                "lat": lat,
                "lng": lng,
                "nombre": nombre,
                "zona": zona,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        self._set_cors(200, body)