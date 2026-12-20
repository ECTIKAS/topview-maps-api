from http.server import BaseHTTPRequestHandler
import json
import os
import re
from urllib.parse import parse_qs, quote, unquote, urlparse
from urllib.request import Request, urlopen


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def extraer_coords(texto: str):
    if not texto:
        return None

    m34 = re.findall(r"!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)", texto)
    if m34:
        return float(m34[-1][0]), float(m34[-1][1])

    m_at = re.search(r"@(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)", texto)
    if m_at:
        return float(m_at.group(1)), float(m_at.group(2))

    m_q = re.search(r"[?&](?:q|query|ll)=(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)", texto)
    if m_q:
        return float(m_q.group(1)), float(m_q.group(2))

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


def seguir_redireccion(url: str):
    actual = url
    html = ""
    for _ in range(8):
        req = Request(
            actual,
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            },
        )
        try:
            with urlopen(req, timeout=8) as resp:
                final_url = resp.geturl() or actual
                cuerpo = resp.read(250000).decode("utf-8", errors="ignore")
                return final_url, cuerpo
        except Exception as exc:
            headers = getattr(exc, "headers", None)
            loc = headers.get("Location") if headers else None
            if not loc:
                break
            actual = loc if loc.startswith("http") else f"https://www.google.com{loc}"

    m_meta = re.search(r'url=([^"\'\s;>]+)', html, re.IGNORECASE)
    if m_meta:
        actual = unquote(m_meta.group(1))
    return actual, html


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
            req = Request(endpoint, headers={"User-Agent": USER_AGENT})
            with urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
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
        req = Request(endpoint, headers={"User-Agent": "ObrasTopView/1.0"})
        with urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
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
    def _set_cors(self, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_OPTIONS(self):
        self._set_cors(204)

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        url = (qs.get("url") or [""])[0].strip()
        self._procesar(url)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length).decode("utf-8", errors="ignore") if length > 0 else "{}"
        try:
            body = json.loads(raw)
        except Exception:
            body = {}
        url = str(body.get("url") or "").strip()
        self._procesar(url)

    def _procesar(self, url: str):
        if not url or not re.match(r"^https?://", url, re.IGNORECASE):
            self._set_cors(400)
            self.wfile.write(json.dumps({"ok": False, "error": "URL inválida"}).encode("utf-8"))
            return

        url_final, html = seguir_redireccion(url)
        coords = extraer_coords(url_final) or extraer_coords(html)

        if not coords:
            m_canon = re.search(r"https://www\.google\.[a-z.]+/maps[^\s\"'<>)]+", html)
            if m_canon:
                url_final = m_canon.group(0)
                coords = extraer_coords(url_final)

        if not coords:
            self._set_cors(422)
            self.wfile.write(
                json.dumps({
                    "ok": False,
                    "url_final": url_final,
                    "error": "No se pudieron extraer coordenadas del enlace",
                }).encode("utf-8")
            )
            return

        lat, lng = coords
        nombre = extraer_nombre_url(url_final)
        _, zona = buscar_bar_cercano(lat, lng)
        if not nombre:
            nombre, zona_fallback = buscar_bar_cercano(lat, lng)
            zona = zona or zona_fallback

        self._set_cors(200)
        self.wfile.write(
            json.dumps({
                "ok": True,
                "url_final": url_final,
                "lat": lat,
                "lng": lng,
                "nombre": nombre,
                "zona": zona,
            }, ensure_ascii=False).encode("utf-8")
        )
