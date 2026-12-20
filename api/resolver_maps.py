const MUNICIPIOS_COSTA_DEL_SOL = [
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
  "Ronda"
];

export default async function handler(req, res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Access-Control-Allow-Methods", "POST, OPTIONS");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type");

  if (req.method === "OPTIONS") {
    return res.status(200).end();
  }

  if (req.method !== "POST") {
    return res.status(405).json({
      ok: false,
      error: "Método no permitido. Usa POST."
    });
  }

  try {
    const body = typeof req.body === "string"
      ? JSON.parse(req.body || "{}")
      : (req.body || {});
    const rawUrl = String(body.url || "").trim();

    if (!rawUrl || !/^https?:\/\//i.test(rawUrl)) {
      return res.status(400).json({
        ok: false,
        error: "URL inválida o vacía."
      });
    }

    const headers = {
      "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
      "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
      "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
      "Cookie": "SOCS=CAESEwgDEgk0ODE3Nzk3MjQaAmVzIAEaBgiA_LyuBg"
    };

    let currentUrl = rawUrl;
    let html = "";
    let finalStatus = 0;

    for (let hop = 0; hop < 10; hop++) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 9000);

      let response;
      try {
        response = await fetch(currentUrl, {
          method: "GET",
          redirect: "manual",
          headers,
          signal: controller.signal
        });
      } finally {
        clearTimeout(timeout);
      }

      finalStatus = response.status;
      const locationHeader = response.headers.get("location");

      if (response.status >= 300 && response.status < 400 && locationHeader) {
        currentUrl = new URL(locationHeader, currentUrl).toString();
        continue;
      }

      if (response.url) {
        currentUrl = response.url;
      }

      const contentType = response.headers.get("content-type") || "";
      if (
        contentType.includes("text/html") ||
        contentType.includes("text/plain") ||
        contentType.includes("application/json") ||
        !contentType
      ) {
        html = await response.text().catch(() => "");
      }
      break;
    }

    const metaUrl = extraerUrlSecundariaHtml(html, currentUrl);
    const urlFinal = metaUrl || currentUrl;
    const esConsentimiento = esPaginaConsentimiento(urlFinal, html);

    const coords =
      extraerCoords(urlFinal) ||
      extraerCoords(html) ||
      extraerCoords(rawUrl);

    if (!coords) {
      return res.status(200).json({
        ok: false,
        url_final: urlFinal,
        status: finalStatus,
        consent_wall: esConsentimiento,
        error: esConsentimiento
          ? "Google devolvió una pantalla de consentimiento sin coordenadas."
          : "No se pudieron extraer coordenadas de la URL ni del HTML devuelto."
      });
    }

    const nombre = extraerNombre(urlFinal, html);
    const zona = extraerZona(urlFinal, html, nombre);

    return res.status(200).json({
      ok: true,
      lat: coords.lat,
      lng: coords.lng,
      url_final: urlFinal,
      nombre,
      zona
    });
  } catch (err) {
    return res.status(500).json({
      ok: false,
      error: `Error interno al resolver el enlace: ${err?.message || err}`
    });
  }
}

function esPaginaConsentimiento(url, html) {
  if (/consent\.google\./i.test(url || "") || /\/sorry\//i.test(url || "")) {
    return true;
  }
  if (!html) return false;
  return /before you continue to google|antes de ir a google|consent\.google\.com/i.test(html);
}

function extraerUrlSecundariaHtml(html, baseUrl) {
  if (!html) return "";

  const candidatos = [
    html.match(/<meta[^>]+http-equiv=["']?refresh["']?[^>]+content=["'][^"']*url=([^"'>\s]+)/i)?.[1],
    html.match(/<meta[^>]+property=["']og:url["'][^>]+content=["']([^"']+)["']/i)?.[1],
    html.match(/<link[^>]+rel=["']canonical["'][^>]+href=["']([^"']+)["']/i)?.[1]
  ].filter(Boolean);

  for (const raw of candidatos) {
    try {
      const resolved = new URL(decodificarEntidades(raw), baseUrl).toString();
      if (/^https?:\/\//i.test(resolved) && !esPaginaConsentimiento(resolved, "")) {
        return resolved;
      }
    } catch (_) {}
  }

  return "";
}

function extraerCoords(texto) {
  if (!texto || typeof texto !== "string") return null;

  let limpio = texto;
  for (let i = 0; i < 3; i++) {
    try {
      const dec = decodeURIComponent(limpio);
      if (dec === limpio) break;
      limpio = dec;
    } catch (_) {
      break;
    }
  }

  // 1. Coordenadas exactas del marcador (!3dLAT!4dLNG)
  const m34 = [...limpio.matchAll(/!3d(-?\d{1,2}(?:\.\d+)?)!4d(-?\d{1,3}(?:\.\d+)?)/g)];
  if (m34.length > 0) {
    const last = m34[m34.length - 1];
    const lat = parseFloat(last[1]);
    const lng = parseFloat(last[2]);
    if (coordsValidas(lat, lng)) return { lat, lng };
  }

  // 2. @lat,lng
  const mAt = limpio.match(/@(-?\d{1,2}(?:\.\d+)?),\s*(-?\d{1,3}(?:\.\d+)?)/);
  if (mAt) {
    const lat = parseFloat(mAt[1]);
    const lng = parseFloat(mAt[2]);
    if (coordsValidas(lat, lng)) return { lat, lng };
  }

  // 3. Parámetros q=, query=, ll=, center=
  const mParam = limpio.match(
    /[?&](?:q|query|ll|center)=(-?\d{1,2}(?:\.\d+)?)\s*(?:,|%2C|\+)\s*(-?\d{1,3}(?:\.\d+)?)/i
  );
  if (mParam) {
    const lat = parseFloat(mParam[1]);
    const lng = parseFloat(mParam[2]);
    if (coordsValidas(lat, lng)) return { lat, lng };
  }

  // 4. Patrones JSON embebidos de Google Maps
  const patronesJson = [
    /\[null,null,(-?\d{1,2}\.\d{4,}),(-?\d{1,3}\.\d{4,})\]/,
    /"lat"\s*:\s*(-?\d{1,2}\.\d{4,})\s*,\s*"lng"\s*:\s*(-?\d{1,3}\.\d{4,})/
  ];
  for (const r of patronesJson) {
    const m = limpio.match(r);
    if (m) {
      const lat = parseFloat(m[1]);
      const lng = parseFloat(m[2]);
      if (coordsValidas(lat, lng)) return { lat, lng };
    }
  }

  return null;
}

function coordsValidas(lat, lng) {
  return (
    Number.isFinite(lat) &&
    Number.isFinite(lng) &&
    Math.abs(lat) <= 90 &&
    Math.abs(lng) <= 180
  );
}

function extraerNombre(urlFinal, html) {
  try {
    const mPlace = urlFinal.match(/\/maps\/place\/([^/?#]+)/i);
    if (mPlace?.[1]) {
      const limpio = decodeURIComponent(mPlace[1].replace(/\+/g, " ")).trim();
      if (limpio && !limpio.startsWith("@")) return limpio;
    }
  } catch (_) {}

  if (html) {
    const og = html.match(/<meta[^>]+property=["']og:title["'][^>]+content=["']([^"']+)["']/i);
    if (og?.[1]) {
      const limpio = limpiarTituloMaps(decodificarEntidades(og[1]));
      if (limpio) return limpio;
    }

    const title = html.match(/<title[^>]*>([^<]+)<\/title>/i);
    if (title?.[1]) {
      const limpio = limpiarTituloMaps(decodificarEntidades(title[1]));
      if (limpio) return limpio;
    }
  }

  return "";
}

function limpiarTituloMaps(txt) {
  return String(txt || "")
    .replace(/\s*[-–|]\s*Google Maps$/i, "")
    .replace(/^Google Maps$/i, "")
    .replace(/^Antes de ir a Google$/i, "")
    .trim();
}

function extraerZona(urlFinal, html, nombre) {
  const fuente = `${urlFinal} ${html || ""}`;
  for (const municipio of MUNICIPIOS_COSTA_DEL_SOL) {
    const escapado = municipio.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const regex = new RegExp(`\\b${escapado}\\b`, "i");
    if (regex.test(fuente) && (!nombre || !regex.test(nombre))) {
      return municipio;
    }
  }
  return "";
}

function decodificarEntidades(str) {
  return String(str || "")
    .replace(/&amp;/g, "&")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">");
}