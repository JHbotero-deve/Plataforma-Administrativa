export const config = { runtime: "edge" };

const HOP_BY_HOP_HEADERS = [
  "connection",
  "content-length",
  "host",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
];

export default async function handler(request) {
  const configuredBase = process.env.CENTRAL_API_URL || "";
  if (!configuredBase) {
    return Response.json(
      { detail: "La API de Central aún no está configurada en este entorno." },
      { status: 503, headers: { "Cache-Control": "no-store" } },
    );
  }

  let base;
  try {
    base = new URL(configuredBase);
  } catch {
    return Response.json(
      { detail: "CENTRAL_API_URL no es una URL válida." },
      { status: 500, headers: { "Cache-Control": "no-store" } },
    );
  }
  if (base.protocol !== "https:" || base.pathname !== "/" || base.search || base.hash) {
    return Response.json(
      { detail: "CENTRAL_API_URL debe ser el origen HTTPS de Cloud Run." },
      { status: 500, headers: { "Cache-Control": "no-store" } },
    );
  }

  const incoming = new URL(request.url);
  const apiPath = incoming.pathname.startsWith("/api/v1")
    ? incoming.pathname
    : incoming.pathname === "/api"
      ? "/api/v1"
      : `/api/v1${incoming.pathname.slice(4)}`;
  const upstream = new URL(apiPath, base.origin);
  upstream.search = incoming.search;

  const headers = new Headers(request.headers);
  for (const name of HOP_BY_HOP_HEADERS) headers.delete(name);
  headers.set("x-forwarded-host", incoming.host);
  headers.set("x-forwarded-proto", incoming.protocol.slice(0, -1));

  const method = request.method.toUpperCase();
  const body = method === "GET" || method === "HEAD"
    ? undefined
    : await request.arrayBuffer();

  try {
    const upstreamResponse = await fetch(upstream, {
      method,
      headers,
      body,
      redirect: "manual",
      cache: "no-store",
    });
    const responseHeaders = new Headers(upstreamResponse.headers);
    for (const name of HOP_BY_HOP_HEADERS) responseHeaders.delete(name);
    responseHeaders.set("Cache-Control", "no-store");
    const location = responseHeaders.get("location");
    if (location && location.startsWith(base.origin)) {
      responseHeaders.set("location", `${incoming.origin}${location.slice(base.origin.length)}`);
    }
    return new Response(upstreamResponse.body, {
      status: upstreamResponse.status,
      headers: responseHeaders,
    });
  } catch {
    return Response.json(
      { detail: "No fue posible conectar con la API de Central." },
      { status: 502, headers: { "Cache-Control": "no-store" } },
    );
  }
}
