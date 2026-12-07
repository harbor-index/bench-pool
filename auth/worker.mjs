export default {
  async fetch(request, env) {
    const origin = new URL(env.SITE_URL).origin;
    if (request.headers.get("Origin") !== origin) return new Response(null, { status: 403 });

    const headers = {
      "Access-Control-Allow-Origin": origin,
      "Cache-Control": "no-store",
    };
    const path = new URL(request.url).pathname;
    if (path === "/token" && request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: {
        ...headers, "Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": "Content-Type",
      } });
    }
    if (!env.GITHUB_CLIENT_ID || !env.GITHUB_CLIENT_SECRET) {
      return Response.json({ error: "GitHub sign-in is not configured." }, { status: 503, headers });
    }
    if (path === "/config" && request.method === "GET") {
      return Response.json({ client_id: env.GITHUB_CLIENT_ID, redirect_uri: env.SITE_URL }, { headers });
    }
    if (path !== "/token" || request.method !== "POST") return new Response(null, { status: 404, headers });

    const input = await request.json().catch(() => null);
    if (typeof input?.code !== "string" || !input.code || !/^[A-Za-z0-9._~-]{43,128}$/.test(input.code_verifier)) {
      return Response.json({ error: "Missing code or PKCE verifier." }, { status: 400, headers });
    }
    const response = await fetch("https://github.com/login/oauth/access_token", {
      method: "POST",
      headers: { Accept: "application/json" },
      body: new URLSearchParams({
        client_id: env.GITHUB_CLIENT_ID,
        client_secret: env.GITHUB_CLIENT_SECRET,
        redirect_uri: env.SITE_URL,
        code: input.code,
        code_verifier: input.code_verifier,
      }),
    });
    const grant = await response.json();
    if (!response.ok || !grant.access_token) {
      return Response.json({ error: "GitHub sign-in failed. Try signing in again." }, { status: 401, headers });
    }
    return Response.json({ access_token: grant.access_token, expires_in: grant.expires_in }, { headers });
  },
};
