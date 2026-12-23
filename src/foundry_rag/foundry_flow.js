"use strict";

const el = (id) => document.getElementById(id);
const status = (message) => { el("status").textContent = message; };
let previewAudio = null;
const clearAudio = () => {
    if (previewAudio) URL.revokeObjectURL(previewAudio);
    previewAudio = null;
    el("preview").textContent = "";
};
const clear = () => { el("claims").replaceChildren(); clearAudio(); };
const controls = ["read", "write", "collection", "source", "file", "question", "upload", "check", "ask", "failures",
    "github-installation", "github-repository", "github-branch", "github-policy", "github-job",
    "github-connect", "github-check"].filter(id => el(id));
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
        el("failure-list")?.replaceChildren();
        status("Check the selected source status.");
    });
}

async function request(path, tokenId, body, contentType = "application/json") {
    const token = (typeof window !== "undefined" && window.foundryGetAccessToken)
        ? window.foundryGetAccessToken() : el(tokenId).value.trim();
    if (!token) throw new Error("Enter the " + tokenId + " token.");
    const headers = {Authorization: "Bearer " + token};
    if (body !== undefined) headers["Content-Type"] = contentType;
    const response = await fetch(path, {
        method: body === undefined ? "GET" : "POST",
        body: contentType === "application/json" && body !== undefined ? JSON.stringify(body) : body,
        headers, credentials: "omit", redirect: "error", cache: "no-store",
    });
    if (!response.ok) {
        if (response.status === 401) throw new Error("Token is missing, invalid, or expired.");
        if (response.status === 403) throw new Error("This session does not have access.");
        if (response.status === 413) throw new Error("The file exceeds the upload limit.");
        if (response.status === 415) throw new Error(el("file")?.dataset?.formats ? "Choose an admitted file type." : "Choose a PDF file.");
        if (response.status === 404) throw new Error("Not available. The upload may still be awaiting discovery, or access may have changed.");
        if (response.status === 503 && typeof window !== "undefined" && window.foundryGetAccessToken) {
            throw new Error("The private Azure API is not ready. No document action was completed.");
        }
        throw new Error("The request failed. Try again or contact the operator.");
    }
    return response.json();
}

async function openAudio(citationURL, mediaURL, label) {
    if (mediaURL !== citationURL + "/media") throw new Error("Audio citation is invalid.");
    const token = (typeof window !== "undefined" && window.foundryGetAccessToken)
        ? window.foundryGetAccessToken() : el("read").value.trim();
    if (!token) throw new Error("Enter the read token.");
    const response = await fetch(mediaURL, {headers: {Authorization: "Bearer " + token},
        credentials: "omit", redirect: "error", cache: "no-store"});
    if (!response.ok || response.headers.get("Content-Type") !== "audio/wav") {
        throw new Error("Audio preview is unavailable or your access has changed.");
    }
    const size = Number(response.headers.get("Content-Length"));
    if (!Number.isInteger(size) || size < 46 || size > 384044) throw new Error("Audio preview is invalid.");
    const audio = await response.blob();
    if (audio.size !== size) throw new Error("Audio preview is incomplete.");
    previewAudio = URL.createObjectURL(audio);
    const player = document.createElement("audio");
    player.controls = true;
    player.preload = "metadata";
    player.src = previewAudio;
    el("preview").textContent = label + "\n";
    el("preview").append(player);
    player.play().catch(() => {});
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

el("upload").addEventListener("click", () => run(async () => {
    clear();
    readySource = null;
    const file = el("file").files[0];
    const profile = el("file")?.dataset?.formats;
    const videoEnabled = profile === "pdf,txt,wav,png,mp4";
    const videoFile = file && (/\.mp4$/i.test(file.name) || /^video\//i.test(file.type || ""));
    if (videoFile && !videoEnabled) throw new Error("Video uploads are unavailable in this release.");
    const imageEnabled = profile === "pdf,txt,wav,png" || videoEnabled;
    const audioEnabled = profile === "pdf,txt,wav" || imageEnabled;
    const textEnabled = profile === "pdf,txt" || audioEnabled;
    const text = textEnabled && file && /\.txt$/i.test(file.name);
    const wav = audioEnabled && file && /\.wav$/i.test(file.name);
    const png = imageEnabled && file && /\.png$/i.test(file.name);
    const mp4 = videoEnabled && file && /\.mp4$/i.test(file.name);
    const pdf = file && /\.pdf$/i.test(file.name);
    const limit = mp4 ? 64 * 1024 * 1024 : png ? 4 * 1024 * 1024 : wav ? 20 * 1024 * 1024 : text ? 2 * 1024 * 1024 : 12 * 1024 * 1024;
    if (!file || (!pdf && !text && !wav && !png && !mp4) || !file.size || file.size > limit) {
        const allowed = textEnabled ? "Choose a PDF up to 12 MiB or UTF-8 text up to 2 MiB" : "Choose a PDF up to 12 MiB";
        throw new Error(allowed + (audioEnabled ? " or PCM WAV up to 20 MiB" : "") + (imageEnabled ? " or PNG up to 4 MiB" : "") + (videoEnabled ? " or MP4 up to 64 MiB" : "") + ".");
    }
    const result = await request(collection() + "/uploads", "write", file, mp4 ? "video/mp4" : png ? "image/png" : wav ? "audio/wav" : text ? "text/plain" : "application/pdf");
    if (!/^[a-f0-9]{64}$/.test(result.source)) throw new Error("The API did not return a valid source ID.");
    el("source").value = result.source;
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
        if (el("failures")?.dataset?.enabled === "1") {
            const history = await request(base + "/failures", "read");
            const failure = Array.isArray(history.failures)
                ? history.failures.find(item => item.phase === "failed") : null;
            if (failure) status("Processing failed: " + failure.message + " Check failures for replay options.");
        }
    }
}));

function locationLabel(locator) {
    if (Number.isInteger(locator.page)) return "Page " + locator.page;
    if (Number.isInteger(locator.line_start)) {
        if (typeof locator.path === "string" && /^[a-f0-9]{40}(?:[a-f0-9]{24})?$/.test(locator.commit)
                && Number.isInteger(locator.line_end)) {
            const range = locator.line_end === locator.line_start ? String(locator.line_start)
                : locator.line_start + "-" + locator.line_end;
            return locator.path + ":" + range + " @ " + locator.commit;
        }
        return "Line " + locator.line_start;
    }
    if (Array.isArray(locator.box) && locator.box.length === 4
            && locator.box.every(value => Number.isFinite(value) && value >= 0 && value <= 1)
            && Number.isInteger(locator.image_width) && Number.isInteger(locator.image_height)) {
        const [x0, y0, x1, y1] = locator.box.map((value, index) =>
            Math.round(value * (index % 2 ? locator.image_height : locator.image_width)));
        const kind = locator.image_provenance === "ocr" ? "OCR" : "Visual description";
        return kind + " · image area " + x0 + "," + y0 + " to " + x1 + "," + y1 + " px (top-left origin)";
    }
    if (Number.isInteger(locator.start_ms)) {
        const start = (locator.start_ms / 1000).toFixed(3);
        const range = Number.isInteger(locator.end_ms)
            ? start + "–" + (locator.end_ms / 1000).toFixed(3) + " s" : start + " s";
        if (locator.video_track === "narration") return "Narration · " + range;
        if ((locator.video_track === "ocr" || locator.video_track === "scene")
                && Number.isInteger(locator.frame_ms)) {
            const kind = locator.video_track === "ocr" ? "On-screen text" : "Scene";
            return kind + " · frame " + (locator.frame_ms / 1000).toFixed(3) + " s (" + range + ")";
        }
        return range;
    }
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
            clearAudio();
            const preview = await request(claim.citation_url, "read");
            if (preview.version !== claim.version) throw new Error("The cited version is no longer available.");
            if (preview.media_url !== undefined) {
                await openAudio(claim.citation_url, preview.media_url, locationLabel(preview.locator));
            } else {
                el("preview").textContent = locationLabel(preview.locator) + "\n" + preview.text;
            }
            status("Citation opened.");
        }));
        el("claims").append(quote, button);
    }
    status(el("claims").childElementCount ? "Answer with citations." : "No valid citations were returned.");
}));

el("failures")?.addEventListener("click", () => run(async () => {
    const base = sourcePath();
    el("failure-list").replaceChildren();
    const result = await request(base + "/failures", "read");
    if (!Array.isArray(result.failures) || result.failures.length > 20) {
        throw new Error("Failure history is unavailable.");
    }
    for (const item of result.failures) {
        if (!/^[a-f0-9]{64}$/.test(item.job_id) || !Number.isInteger(item.generation)) continue;
        const text = document.createElement("p");
        text.textContent = item.phase + ": " + item.message + " (Trace " + item.trace_id + ")";
        el("failure-list").append(text);
        if (result.can_replay === true && item.phase === "failed" && item.generation < 3) {
            const button = document.createElement("button");
            button.textContent = "Replay job " + item.job_id.slice(0, 8);
            button.addEventListener("click", () => run(async () => {
                if (sourcePath() !== base) throw new Error("Check failures for the selected source first.");
                clear();
                readySource = null;
                await request(base + "/failures/" + item.job_id + "/replay", "write", {
                    generation: item.generation,
                });
                button.disabled = true;
                status("Replay accepted. Check failures for progress.");
            }));
            el("failure-list").append(button);
        }
    }
    status(result.failures.length ? "Job history loaded." : "No recorded failures for this source.");
}));


let disconnectPath = null;
function clearDisconnect() {
    disconnectPath = null;
    if (el("github-disconnect")) el("github-disconnect").disabled = true;
}
for (const id of ["read", "write", "collection", "github-job"]) {
    el(id)?.addEventListener("input", clearDisconnect);
}

const gitNumber = (id) => {
    const value = Number(part(id, /^[1-9][0-9]{0,15}$/));
    if (!Number.isSafeInteger(value)) throw new Error("Enter a valid GitHub ID.");
    return value;
};

el("github-connect")?.addEventListener("click", () => run(async () => {
    clearDisconnect();
    el("github-state").textContent = "";
    const result = await request(collection() + "/sources/github", "write", {
        installation: gitNumber("github-installation"),
        repository: gitNumber("github-repository"),
        branch: part("github-branch", /^\S{1,200}$/),
        policy: part("github-policy", /^[A-Za-z0-9_-]{1,128}$/),
    });
    if (!/^[a-f0-9]{64}$/.test(result.job_id) || !/^[a-f0-9]{40}$/.test(result.pinned_sha)) {
        throw new Error("Snapshot selection was not confirmed.");
    }
    el("github-job").value = result.job_id;
    el("github-state").textContent = "Queued snapshot " + result.pinned_sha + ".";
}));

el("github-check")?.addEventListener("click", () => run(async () => {
    clearDisconnect();
    el("github-state").textContent = "";
    const base = collection() + "/sources/github/" + part("github-job", /^[a-f0-9]{64}$/);
    const result = await request(base, "read");
    if (!/^[a-f0-9]{40}$/.test(result.head_sha) || !/^[a-f0-9]{40}$/.test(result.pinned_sha) ||
            (result.searchable_sha !== null && !/^[a-f0-9]{40}$/.test(result.searchable_sha))) {
        throw new Error("Snapshot status is unavailable.");
    }
    if (result.can_disconnect === true) {
        disconnectPath = base;
        el("github-disconnect").disabled = false;
    }
    el("github-state").textContent = "Head: " + result.head_sha + " | Pinned: " + result.pinned_sha +
        " | Searchable: " + (result.searchable_sha || "not indexed") + " | State: " + result.phase;
}));


el("github-disconnect")?.addEventListener("click", () => run(async () => {
    const base = collection() + "/sources/github/" + part("github-job", /^[a-f0-9]{64}$/);
    if (disconnectPath !== base) throw new Error("Check the selected snapshot before disconnecting.");
    if (!window.confirm("Disconnect this repository and block access to its indexed code?")) return;
    clearDisconnect();
    const result = await request(base + "/disconnect", "write", {});
    if (result.disconnected !== true) throw new Error("Disconnect was not confirmed.");
    el("github-state").textContent = "Repository disconnected. Indexed code access is blocked.";
}));
