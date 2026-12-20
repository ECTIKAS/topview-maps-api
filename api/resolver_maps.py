import html as html_lib
import json
import re
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler

MUNICIPIOS_COSTA_DEL_SOL = [
    "Málaga",
    "Marbella",
    "Fuengirola",
    "Mijas",
    "Benalmádena",
    "Torremolinos",
    "Estepona",
    "Manilva",
    "Casares",
    "Nerja",
    "Torrox",
    "Vélez-Málaga",
    "Rincón de la Victoria",
    "Alhaurín de la Torre",
    "Alhaurín el Grande",
    "Coín",
    "Ronda",
]

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _coords_validas(lat, lng):
    return (
        isinstance(lat, (int, float))
        and isinstance(lng, (int, float))
        and -90.0 <= lat <= 90.0
        and -180.0 <= lng <= 180.0
    )


def _extraer_coords(texto):
    if not texto or not isinstance(texto, str):
        return None

    limpio = texto
    for _ in range(3):
        dec = urllib.parse.unquote(limpio)
        if dec == limpio:
            break
        limpio = dec

    matches_34 = re.findall(r"!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)", limpio)
    if matches_34:
        lat, lng = float(matches_34[-1][0]), float(matches_34[-1][1])
        if _coords_validas(lat, lng):
            return lat, lng

    m_at = re.search(r"@(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)", limpio)
    if m_at:
        lat, lng = float(m_at.group(1)), float(m_at.group(2))
        if _coords_validas(lat, lng):
            return lat, lng

    m_param = re.search(
        r"[?&](?:q|query|ll|center)=(-?\d{1,2}(?:\.\d+)?)\s*(?:,|%2C|\+)\s*(-?\d{1,3}(?:\.\d+)?)",
        limpio,
        re.IGNORECASE,
    )
    if m_param:
        lat, lng = float(m_param.group(1)), float(m_param.group(2))
        if _coords_validas(lat, lng):
            return lat, lng

    for patron in (
        r"\[null,null,(-?\d{1,2}\.\d{4,}),(-?\d{1,3}\.\d{4,})\]",
        r'"lat"\s*:\s*(-?\d{1,2}\.\d{4,})\s*,\s*"lng"\s*:\s*(-?\d{1,3}\.\d{4,})',
    ):
        m = re.search(patron, limpio)
        if m:
            lat, lng = float(m.group(1)), float(m.group(2))
            if _coords_validas(lat, lng):
                return lat, lng

    return None


def _es_consentimiento(url, texto_html):
    if re.search(r"consent\.google\.|/sorry/", url or "", re.IGNORECASE):
        return True
    if not texto_html:
        return False
    return bool(
        re.search(
            r"before you continue to google|antes de ir a google|consent\.google\.com",
            texto_html,
            re.IGNORECASE,
        )
    )


def _extraer_url_secundaria(texto_html, base_url):
    if not texto_html:
        return ""
    patrones = (
        r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*url=([^"\'>\s]+)',
        r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)["\']',
        r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']',
    )
    for patron in patrones:
        m = re.search(patron, texto_html, re.IGNORECASE)
        if not m:
            continue
        raw = html_lib.unescape(m.group(1)).strip()
        resolved = urllib.parse.urljoin(base_url, raw)
        if re.match(r"^https?://", resolved, re.IGNORECASE) and not _es_consentimiento(resolved, ""):
            return resolved
    return ""


def _limpiar_titulo(titulo):
    txt = html_lib.unescape(titulo or "")
    txt = re.sub(r"\s*[-–|]\s*Google Maps$", "", txt, flags=re.IGNORECASE)
    txt = re.sub(r"^(Google Maps|Antes de ir a Google)$", "", txt, flags=re.IGNORECASE)
    return txt.strip()


def _extraer_nombre(url_final, texto_html):
    m_place = re.search(r"/maps/place/([^/?#]+)", url_final or "", re.IGNORECASE)
    if m_place:
        limpio = urllib.parse.unquote(m_place.group(1).replace("+", " ")).strip()
        if limpio and not limpio.startswith("@"):
            return limpio

    if texto_html:
        for patron in (
            r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
            r"<title[^>]*>([^<]+)</title>",
        ):
            m = re.search(patron, texto_html, re.IGNORECASE)
            if m:
                limpio = _limpiar_titulo(m.group(1))
                if limpio:
                    return limpio
    return ""


def _extraer_zona(url_final, texto_html, nombre):
    fuente = f"{url_final or ''} {texto_html or ''}"
    for municipio in MUNICIPIOS_COSTA_DEL_SOL:
        patron = rf"\b{re.escape(municipio)}\b"
        if re.search(patron, fuente, re.IGNORECASE):
            if not nombre or not re.search(patron, nombre, re.IGNORECASE):
                return municipio
    return ""


def _resolver_url(raw_url):
    opener = urllib.request.build_opener(_NoRedirectHandler())
    current_url = raw_url
    html_body = ""
    final_status = 0

    for _ in range(10):
        req = urllib.request.Request(
            current_url,
            method="GET",
            headers={
                "User-Agent": USER_AGENT,
                "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        )
        try:
            resp = opener.open(req, timeout=8)
            final_status = resp.getcode() or 200
            current_url = resp.geturl() or current_url
            raw_bytes = resp.read(250_000)
            html_body = raw_bytes.decode("utf-8", errors="ignore")
            resp.close()
            break
        except urllib.error.HTTPError as err:
            final_status = err.code
            location = err.headers.get("Location") if err.headers else None
            if err.code in (301, 302, 303, 307, 308) and location:
                current_url = urllib.parse.urljoin(current_url, location)
                err.close()
                continue
            try:
                html_body = err.read(250_000).decode("utf-8", errors="ignore")
            except Exception:
                html_body = ""
            err.close()
            break

    meta_url = _extraer_url_secundaria(html_body, current_url)
    url_final = meta_url or current_url
    consent_wall = _es_consentimiento(url_final, html_body)

    coords = (
        _extraer_coords(url_final)
        or _extraer_coords(html_body)
        or _extraer_coords(raw_url)
    )

    if not coords:
        return 200, {
            "ok": False,
            "url_final": url_final,
            "status": final_status,
            "consent_wall": consent_wall,
            "error": (
                "Google devolvió pantalla de consentimiento sin coordenadas."
                if consent_wall
                else "No se pudieron extraer coordenadas del enlace."
            ),
        }

    lat, lng = coords
    nombre = _extraer_nombre(url_final, html_body)
    zona = _extraer_zona(url_final, html_body, nombre)

    return 200, {
        "ok": True,
        "lat": lat,
        "lng": lng,
        "url_final": url_final,
        "nombre": nombre,
        "zona": zona,
    }


class handler(BaseHTTPRequestHandler):
    def _set_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, status_code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self._set_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self._set_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        self._send_json(200, {"ok": True, "service": "resolver_maps", "runtime": "python"})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw_body = self.rfile.read(length).decode("utf-8", errors="ignore") if length > 0 else "{}"
            data = json.loads(raw_body or "{}")
            raw_url = str(data.get("url") or "").strip()

            if not raw_url or not re.match(r"^https?://", raw_url, re.IGNORECASE):
                self._send_json(400, {"ok": False, "error": "URL inválida o vacía."})
                return

            status_code, result = _resolver_url(raw_url)
            self._send_json(status_code, result)
        except Exception as err:
            self._send_json(500, {"ok": False, "error": f"Error en resolver_maps.py: {err}"})