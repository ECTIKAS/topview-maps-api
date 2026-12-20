from http.server import BaseHTTPRequestHandler
import html as html_lib
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener


USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
)

PATRONES_COORDS_URL = [
    r"!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)",
    r"@(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"[?&](?:q|query|ll)=(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"ll=(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"center=(-?\d{1,2}(?:\.\d+)?)%2C(-?\d{1,3}(?:\.\d+)?)",
]


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def extraer_url_limpia(texto: str) -> str:
    if not texto:
        return ""
    m = re.search(r"https?://\S+", texto.strip())
    if not m:
        return ""
    return m.group(0).rstrip(").,;\"'")


def extraer_coords_url(texto: str):
    if not texto:
        return None
    for patron in PATRONES_COORDS_URL:
        matches = list(re.finditer(patron, texto))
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


def extraer_url_de_html(cuerpo: str, base_url: str) -> str:
    if not cuerpo:
        return ""

    # Meta refresh
    m_meta = re.search(
        r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*url=([^"\'>\s]+)',
        cuerpo,
        flags=re.IGNORECASE,
    )
    if m_meta:
        destino = html_lib.unescape(m_meta.group(1).strip().strip("'\""))
        return urljoin(base_url, destino)

    # Enlace directo a google.com/maps dentro del HTML
    for pat in (
        r'https?://(?:www\.)?google\.[a-z.]+/maps/[^"\'\\\s<>]+',
        r'https?://maps\.google\.[a-z.]+/[^"\'\\\s<>]+',
    ):
        m = re.search(pat, cuerpo, flags=re.IGNORECASE)
        if m:
            candidata = html_lib.unescape(m.group(0)).replace("\\u0026", "&").replace("\\/", "/")
            if "/maps/place/" in candidata or "@" in candidata or "q=" in candidata:
                return candidata

    # Parámetro continue= en consentimiento
    m_cont = re.search(r'[?&]continue=([^"&\'<>]+)', cuerpo)
    if m_cont:
        candidata = unquote(html_lib.unescape(m_cont.group(1)))
        if candidata.startswith("http"):
            return candidata

    return ""


def resolver_url_y_html(url_corta: str):
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        "Cookie": "CONSENT=YES+cb.20210720-07-p0.es+FX+410; SOCS=CAESEwgDEgk0ODE3Nzk3ODEaAmVzIAEaBgiA_LyuBg",
    }
    opener = build_opener(_NoRedirectHandler())
    url_actual = url_corta
    cuerpo_final = ""

    for _ in range(8):
        req = Request(url_actual, headers=headers, method="GET")
        try:
            with opener.open(req, timeout=8) as resp:
                cuerpo_final = resp.read(262144).decode("utf-8", errors="ignore")
                siguiente = extraer_url_de_html(cuerpo_final, url_actual)
                if siguiente and siguiente != url_actual and "consent.google" not in siguiente:
                    url_actual = siguiente
                    if extraer_coords_url(url_actual) or "/maps/place/" in url_actual:
                        break
                    continue
                break
        except HTTPError as exc:
            location = exc.headers.get("Location") if exc.headers else None
            if exc.code in (301, 302, 303, 307, 308) and location:
                url_actual = urljoin(url_actual, html_lib.unescape(location))
                continue
            break
        except (URLError, Exception):
            break

    return url_actual, cuerpo_final


def _http_get_json(url: str, headers: dict, timeout: int = 6):
    req = Request(url, headers=headers)
    opener = build_opener(HTTPRedirectHandler())
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
        return json.loads(raw)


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
    def _send_json(self, status: int, payload: dict):
        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(body_bytes)))
        self.end_headers()
        self.wfile.write(body_bytes)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("", "/"):
            self._send_json(200, {"ok": True, "service": "resolver_maps"})
            return
        qs = parse_qs(parsed.query)
        raw = (qs.get("url") or [""])[0]
        self._procesar(raw)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        raw_body = self.rfile.read(length).decode("utf-8", errors="ignore") if length > 0 else "{}"
        try:
            body = json.loads(raw_body)
        except Exception:
            body = {}
        self._procesar(str(body.get("url") or ""))

    def _procesar(self, raw_texto: str):
        url = extraer_url_limpia(raw_texto)
        if not url:
            self._send_json(400, {"ok": False, "error": "URL inválida"})
            return

        url_final, cuerpo_html = resolver_url_y_html(url)
        direccion = extraer_direccion_url(url_final)
        nombre, zona = separar_nombre_y_zona(direccion)

        coords = extraer_coords_url(url_final)
        origen_coords = "url"
        if not coords and cuerpo_html:
            coords = extraer_coords_url(cuerpo_html)
            if coords:
                origen_coords = "html"
        if not coords and direccion:
            coords = geocodificar_direccion(direccion)
            if coords:
                origen_coords = "geocoding"

        if not coords:
            # Devolvemos 200 con ok=False o url_final para que el frontend pueda rellenar el input largo
            expandida = url_final != url and "google.com/maps" in url_final
            self._send_json(
                200 if expandida else 422,
                {
                    "ok": expandida,
                    "url_final": url_final,
                    "lat": None,
                    "lng": None,
                    "nombre": nombre,
                    "zona": zona,
                    "error": "No se pudieron obtener coordenadas fiables del enlace",
                },
            )
            return

        lat, lng = coords
        self._send_json(
            200,
            {
                "ok": True,
                "url_final": url_final,
                "lat": lat,
                "lng": lng,
                "nombre": nombre,
                "zona": zona,
                "origen_coords": origen_coords,
            },
        )