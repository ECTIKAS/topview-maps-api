export default async function handler(req, res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Access-Control-Allow-Methods", "GET, OPTIONS");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type");

  if (req.method === "OPTIONS") {
    return res.status(204).end();
  }

  const target = req.query?.url;
  if (!target) {
    return res.status(400).json({ error: "Falta url" });
  }

  try {
    const response = await fetch(String(target), { redirect: "follow" });
    return res.status(200).json({ finalUrl: response.url });
  } catch (err) {
    return res.status(500).json({ error: err.message || "Error al expandir" });
  }
}