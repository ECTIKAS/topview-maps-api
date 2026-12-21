from http.server import BaseHTTPRequestHandler
import html as html_lib
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

USER_AGENTS = [
    (
        "Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP2A.240905.003) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
]

PATRONES_COORDS_URL = [
    r"!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)",
    r"@(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"[?&](?:q|query|ll|daddr|saddr)=(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)",
    r"center=(-?\d{1,2}(?:\.\d+)?)%2C(-?\d{1,3}(?:\.\d+)?)",
]


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def coords_en_region_malaga(lat: float, lng: float) -> bool:
    if lat == 0.0 and lng == 0.0:
        return False
    return 35.8 <= lat <= 38.8 and -7.6 <= lng <= -1.5


def extraer_url_limpia(texto: str) -> str:
    if not texto:
        return ""
    m = re.search(r"https?://\S+", texto.strip())
    if not m:
        return ""
    return m.group(0).rstrip(").,;\"'")


def desempaquetar_url(url: str) -> str:
    if not url:
        return ""
    actual = html_lib.unescape(url.strip())
    if actual.lower().startswith("intent://"):
        m_fb = re.search(r"S\.browser_fallback_url=([^;]+)", actual)
        if m_fb:
            actual = unquote(m_fb.group(1))
    parsed = urlparse(actual)
    qs = parse_qs(parsed.query)
    for clave in ("link", "url", "continue", "q"):
        vals = qs.get(clave)
        if vals and vals[0]:
            candidata = unquote(html_lib.unescape(vals[0]))
            if candidata.startswith("http"):
                return candidata
    return actual


def extraer_coords_url(url: str):
    if not url:
        return None
    decod = unquote(url)
    for patron in PATRONES_COORDS_URL:
        matches = list(re.finditer(patron, decod))
        if matches:
            m = matches[-1] if "!3d" in patron else matches[0]
            lat, lng = float(m.group(1)), float(m.group(2))
            if coords_en_region_malaga(lat, lng):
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


def construir_consultas_calle(consulta: str):
    if not consulta:
        return []
    limpia = re.sub(r"\bC\.\s*", "Calle ", consulta, flags=re.IGNORECASE).strip()
    partes = [p.strip() for p in limpia.split(",") if p.strip()]
    candidatas = []

    if len(partes) >= 2:
        # Sin nombre comercial (calle + resto)
        sin_poi = ", ".join(partes[1:])
        candidatas.append(sin_poi)
        # Calle + número + CP/Málaga si existen
        calle_num = partes[1]
        cp_parte = next((p for p in partes[2:] if re.search(r"\b29\d{3}\b", p)), "")
        ciudad_parte = next((p for p in partes[2:] if "malaga" in p.lower() or "málaga" in p.lower()), "")
        zona_parte = next((p for p in partes[2:] if "campanillas" in p.lower()), "")
        if cp_parte or ciudad_parte:
            candidatas.append(", ".join([x for x in (calle_num, zona_parte, cp_parte, ciudad_parte or "Málaga") if x]))
        if zona_parte:
            candidatas.append(f"{zona_parte}, Málaga, España")

    candidatas.append(limpia)
    candidatas.append(consulta)

    ordenadas = []
    vistas = set()
    for c in candidatas:
        clave = c.lower()
        if c and clave not in vistas:
            vistas.add(clave)
            ordenadas.append(c)
    return ordenadas


def extraer_url_de_html(cuerpo: str, base_url: str) -> str:
    if not cuerpo:
        return ""
    for pat in (
        r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)',
        r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)',
        r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*url=([^"\'>\s]+)',
    ):
        m = re.search(pat, cuerpo, flags=re.IGNORECASE)
        if m:
            candidata = desempaquetar_url(urljoin(base_url, html_lib.unescape(m.group(1).strip())))
            if "google.com/maps" in candidata or "maps.google." in candidata:
                return candidata

    for pat in (
        r'https?://(?:www\.)?google\.[a-z.]+/maps/place/[^"\'\\\s<>]+',
        r'https?://(?:www\.)?google\.[a-z.]+/maps/[^"\'\\\s<>]+',
        r'https?://maps\.google\.[a-z.]+/[^"\'\\\s<>]+',
    ):
        m = re.search(pat, cuerpo, flags=re.IGNORECASE)
        if m:
            candidata = html_lib.unescape(m.group(0)).replace("\\u0026", "&").replace("\\/", "/")
            candidata = desempaquetar_url(candidata)
            if "google.com/maps" in candidata or "maps.google." in candidata:
                return candidata
    return ""


def _seguir_cadena(url_inicial: str, user_agent: str, con_cookie: bool):
    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
    }
    if con_cookie:
        headers["Cookie"] = (
            "CONSENT=YES+cb.20210720-07-p0.es+FX+410; "
            "SOCS=CAESEwgDEgk0ODE3Nzk3ODEaAmVzIAEaBgiA_LyuBg"
        )

    opener = build_opener(_NoRedirectHandler())
    url_actual = desempaquetar_url(url_inicial)
    cuerpo_final = ""
    vistas = set()

    for _ in range(10):
        if not url_actual or url_actual in vistas:
            break
        vistas.add(url_actual)
        req = Request(url_actual, headers=headers, method="GET")
        try:
            with opener.open(req, timeout=8) as resp:
                cuerpo_final = resp.read(300000).decode("utf-8", errors="ignore")
                siguiente = extraer_url_de_html(cuerpo_final, url_actual)
                if siguiente and siguiente not in vistas and "consent.google" not in siguiente:
                    url_actual = siguiente
                    if extraer_coords_url(url_actual) and "/maps/place/" in url_actual:
                        break
                    continue
                break
        except HTTPError as exc:
            location = exc.headers.get("Location") if exc.headers else None
            if exc.code in (301, 302, 303, 307, 308) and location:
                url_actual = desempaquetar_url(urljoin(url_actual, html_lib.unescape(location)))
                continue
            break
        except (URLError, Exception):
            break

    return url_actual, cuerpo_final


def resolver_url_y_html(url_corta: str):
    mejor_url, mejor_html = url_corta, ""
    for ua in USER_AGENTS:
        for con_cookie in (False, True):
            url_cand, html_cand = _seguir_cadena(url_corta, ua, con_cookie)
            if html_cand and not mejor_html:
                mejor_html = html_cand
            if url_cand != url_corta and ("google.com/maps" in url_cand or "maps.google." in url_cand):
                mejor_url = url_cand
                if html_cand:
                    mejor_html = html_cand
                if extraer_coords_url(url_cand) or "/maps/place/" in url_cand:
                    return mejor_url, mejor_html
    return mejor_url, mejor_html


def geocodificar_nominatim(consulta: str):
    if not consulta:
        return None
    for q in construir_consultas_calle(consulta):
        try:
            endpoint = (
                "https://nominatim.openstreetmap.org/search"
                f"?format=jsonv2&limit=1&countrycodes=es"
                f"&viewbox=-5.6,37.1,-3.8,36.2&bounded=0&q={quote(q)}"
            )
            req = Request(
                endpoint,
                headers={
                    "User-Agent": "ObrasTopView/1.0 (contacto@topview.local)",
                    "Accept": "application/json",
                },
            )
            opener = build_opener(HTTPRedirectHandler())
            with opener.open(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if isinstance(data, list) and data:
                lat, lng = float(data[0]["lat"]), float(data[0]["lon"])
                if coords_en_region_malaga(lat, lng):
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
        raw_url = (qs.get("url") or [""])[0]
        raw_q = (qs.get("q") or qs.get("query") or [""])[0]
        if raw_url:
            self._procesar_url(raw_url)
        elif raw_q:
            self._procesar_texto(raw_q)
        else:
            self._send_json(400, {"ok": False, "error": "URL inválida"})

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
        raw_url = str(body.get("url") or "")
        raw_q = str(body.get("q") or body.get("query") or "")
        if raw_url:
            self._procesar_url(raw_url)
        elif raw_q:
            self._procesar_texto(raw_q)
        else:
            self._send_json(400, {"ok": False, "error": "URL inválida"})

    def _procesar_texto(self, consulta: str):
        q = consulta.strip()
        nombre, zona = separar_nombre_y_zona(q)
        coords = geocodificar_nominatim(q)
        if not coords:
            self._send_json(404, {"ok": False, "nombre": nombre, "zona": zona, "error": "Sin coordenadas"})
            return
        lat, lng = coords
        self._send_json(
            200,
            {
                "ok": True,
                "url_final": f"https://www.google.com/maps/search/?api=1&query={quote(q)}",
                "lat": lat,
                "lng": lng,
                "nombre": nombre or q,
                "zona": zona,
                "origen_coords": "nominatim",
            },
        )

    def _procesar_url(self, raw_texto: str):
        url = extraer_url_limpia(raw_texto)
        if not url:
            self._send_json(400, {"ok": False, "error": "URL inválida"})
            return

        url_final, cuerpo_html = resolver_url_y_html(url)
        direccion = extraer_direccion_url(url_final)
        nombre, zona = separar_nombre_y_zona(direccion)

        if not nombre and cuerpo_html:
            m_title = re.search(r"<title>(.*?)</title>", cuerpo_html, flags=re.IGNORECASE | re.DOTALL)
            if m_title:
                titulo = re.sub(r"\s+", " ", html_lib.unescape(m_title.group(1))).strip()
                titulo = re.sub(r"\s*[-–|]\s*Google Maps$", "", titulo, flags=re.IGNORECASE).strip()
                if titulo and titulo.lower() != "google maps":
                    nombre = titulo

        coords = extraer_coords_url(url_final)
        origen_coords = "url"
        if not coords and direccion:
            coords = geocodificar_nominatim(direccion)
            if coords:
                origen_coords = "nominatim"

        if coords and ("google.com/maps" not in url_final and "maps.google." not in url_final):
            lat, lng = coords
            url_final = f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lng:.6f}"

        expandida = url_final != url and ("google.com/maps" in url_final or "maps.google." in url_final)
        if not coords:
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