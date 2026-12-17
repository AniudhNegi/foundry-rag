"use strict";

const el = (id) => document.getElementById(id);
const status = (message) => { el("status").textContent = message; };
const clear = () => { el("claims").replaceChildren(); el("preview").textContent = ""; };
const controls = ["read", "write", "collection", "source", "file", "question", "upload", "check", "ask"];
const part = (id, pattern) => {
    const value = el(id).value.trim();
    if (!pattern.test(value)) throw new Error("Enter a valid " + id + ".");
    return value;
};
const collection = () => "/v1/collections/" + part("collection", /^[A-Za-z0-9_-]{1,64}$/);
const sourcePath = () => collection() + "/sources/" + part("source", /^[A-Za-z0-9_-]{1,128}$/);
let readySource = null;

for (const id of ["read", "collection", "source"]) {
    el(id).addEventListener("input", () => {
        readySource = null;
        el("ask").disabled = true;
        clear();
        status("Check the selected source status.");
    });
}

async function request(path, tokenId, body) {
    const token = el(tokenId).value.trim();
    if (!token) throw new Error("Enter the " + tokenId + " token.");
    const headers = {Authorization: "Bearer " + token};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const response = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        body: body === undefined ? undefined : JSON.stringify(body),
        headers, credentials: "omit", redirect: "error", cache: "no-store",
    });
    if (!response.ok) {
        if (response.status === 401) throw new Error("Token is missing, invalid, or expired.");
        if (response.status === 403) throw new Error("This session does not have access.");
        if (response.status === 404) throw new Error("Not available. The upload may still be awaiting discovery, or access may have changed.");
        throw new Error("The request failed. Try again or contact the operator.");
    }
    return response.json();
}

async function run(callback) {
    for (const id of controls) el(id).disabled = true;
    try { await callback(); }
    catch (error) { status(error instanceof Error ? error.message : "Request failed."); }
    finally {
        for (const id of controls) el(id).disabled = false;
        el("ask").disabled = !readySource;
    }
}

function uploadLocation(value) {
    const url = new URL(value);
    if (url.protocol !== "https:" || !/^[a-z0-9]{3,24}\.blob\.core\.windows\.net$/.test(url.hostname)
            || url.username || url.password || url.port || url.hash || !url.pathname.startsWith("/inputs/")
            || !url.searchParams.has("sig")) {
        throw new Error("The upload link is not a valid storage destination.");
    }
    return url.href;
}

el("upload").addEventListener("click", () => run(async () => {
    clear();
    readySource = null;
    const file = el("file").files[0];
    if (!file || !/\.pdf$/i.test(file.name) || !file.size || file.size > 12 * 1024 * 1024) {
        throw new Error("Choose a PDF up to 12 MiB.");
    }
    const grant = await request(collection() + "/uploads", "write", {extension: "pdf"});
    if (grant.method !== "PUT" || !/^[a-f0-9]{64}$/.test(grant.source)) {
        throw new Error("The API did not return a valid upload grant.");
    }
    const response = await fetch(uploadLocation(grant.url), {
        method: "PUT", body: file, credentials: "omit", redirect: "error",
        referrerPolicy: "no-referrer",
        headers: {"x-ms-blob-type": "BlockBlob", "If-None-Match": "*", "x-ms-version": "2023-11-03"},
    });
    if (!response.ok) throw new Error("Upload failed. Request a new upload link and retry.");
    el("source").value = grant.source;
    status("Uploaded. Check status to see when this source is Ready.");
}));

el("check").addEventListener("click", () => run(async () => {
    clear();
    readySource = null;
    const base = sourcePath();
    const result = await request(base + "/status", "read");
    if (result.status === "ready") {
        readySource = base;
        status("Ready.");
    } else if (result.status === "failed" || result.status === "revoked") {
        status(result.status === "failed" ? "Processing failed." : "Source access revoked.");
    } else {
        status("Processing. Check status again shortly.");
    }
}));

function locationLabel(locator) {
    if (Number.isInteger(locator.page)) return "Page " + locator.page;
    if (Number.isInteger(locator.line_start)) return "Line " + locator.line_start;
    if (Number.isInteger(locator.start_ms)) return locator.start_ms / 1000 + " s";
    return "Evidence";
}

el("ask").addEventListener("click", () => run(async () => {
    clear();
    const base = sourcePath();
    if (readySource !== base) throw new Error("Check that the source is Ready first.");
    const question = el("question").value.trim();
    if (!question) throw new Error("Enter a question.");
    const answer = await request(base + "/answer", "read", {question});
    if (answer.abstained || !answer.claims.length) {
        status("There isn't enough evidence to answer.");
        return;
    }
    for (const claim of answer.claims) {
        const prefix = base + "/citations/";
        if (typeof claim.citation_url !== "string" || !claim.citation_url.startsWith(prefix)
                || !/^[a-f0-9]{64}$/.test(claim.citation_url.slice(prefix.length))) continue;
        const quote = document.createElement("blockquote");
        quote.textContent = claim.quote;
        const button = document.createElement("button");
        button.textContent = "Open " + locationLabel(claim.locator);
        button.addEventListener("click", () => run(async () => {
            el("preview").textContent = "";
            const preview = await request(claim.citation_url, "read");
            if (preview.version !== claim.version) throw new Error("The cited version is no longer available.");
            el("preview").textContent = locationLabel(preview.locator) + "\n" + preview.text;
            status("Citation opened.");
        }));
        el("claims").append(quote, button);
    }
    status(el("claims").childElementCount ? "Answer with citations." : "No valid citations were returned.");
}));
