"use strict";

(() => {
    const byId = (id) => document.getElementById(id);
    const status = (message) => { byId("signin-status").textContent = message; };
    const pendingKey = "foundry-t22-pkce";
    const redirect = "http://localhost:8765/auth/callback";
    let access = null;
    let expiry = 0;
    const base64url = (bytes) => btoa(String.fromCharCode(...bytes))
        .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    const random = () => base64url(crypto.getRandomValues(new Uint8Array(32)));
    const tenant = byId("t22-signin").dataset.tenant;
    const client = byId("t22-signin").dataset.client;
    const audience = byId("t22-signin").dataset.audience;
    const authority = "https://login.microsoftonline.com/" + tenant + "/oauth2/v2.0/";
    const scope = "api://" + audience + "/Sources.Read api://" + audience + "/Sources.Write";

    window.foundryGetAccessToken = () => {
        if (!access || Date.now() >= expiry) throw new Error("Sign in to Entra first.");
        return access;
    };

    byId("signin").addEventListener("click", async () => {
        try {
            const verifier = random();
            const state = random();
            const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier));
            sessionStorage.setItem(pendingKey, JSON.stringify({verifier, state, created: Date.now()}));
            const query = new URLSearchParams({
                client_id: client, response_type: "code", response_mode: "query",
                redirect_uri: redirect, scope, state, code_challenge: base64url(new Uint8Array(digest)),
                code_challenge_method: "S256",
            });
            location.assign(authority + "authorize?" + query);
        } catch (_) {
            status("Could not start Entra sign-in.");
        }
    });

    if (location.pathname === "/auth/callback") {
        const query = new URLSearchParams(location.search);
        history.replaceState(null, "", "/");
        (async () => {
            const saved = sessionStorage.getItem(pendingKey);
            sessionStorage.removeItem(pendingKey);
            const record = saved && JSON.parse(saved);
            if (!record || query.has("error") || query.getAll("state").length !== 1
                    || query.get("state") !== record.state || typeof record.created !== "number"
                    || Date.now() - record.created < 0 || Date.now() - record.created > 600000
                    || !/^[A-Za-z0-9_-]{43}$/.test(record.verifier)
                    || query.getAll("code").length !== 1 || !query.get("code")) {
                throw new Error("invalid callback");
            }
            const body = new URLSearchParams({
                client_id: client, grant_type: "authorization_code", code: query.get("code"),
                redirect_uri: redirect, code_verifier: record.verifier, scope,
            });
            const response = await fetch(authority + "token", {
                method: "POST", body, credentials: "omit", redirect: "error", cache: "no-store",
            });
            if (!response.ok) throw new Error("token not issued");
            const data = await response.json();
            if (data.token_type?.toLowerCase() !== "bearer"
                    || !/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(data.access_token)
                    || !Number.isFinite(data.expires_in) || data.expires_in <= 60) {
                throw new Error("invalid response");
            }
            access = data.access_token;
            expiry = Date.now() + Math.min(data.expires_in - 30, 3600) * 1000;
            status("Signed in to Entra. Azure still checks your access on each request.");
        })().catch(() => status("Sign-in did not complete. Try again."));
    }
})();
