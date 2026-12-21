export default async function handler(req, res) {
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