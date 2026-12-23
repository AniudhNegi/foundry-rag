"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class Element {
    constructor() {
        this.value = "";
        this.textContent = "";
        this.children = [];
        this.events = {};
        this.files = [];
        this.disabled = false;
    }
    get childElementCount() { return this.children.length; }
    replaceChildren() { this.children = []; }
    append(...children) { this.children.push(...children); }
    play() { this.played = true; return Promise.resolve(); }
    addEventListener(event, callback) { this.events[event] = callback; }
    fire(event = "click") { return this.events[event](); }
}

async function main() {
    const elements = new Map();
    const el = (id) => {
        if (!elements.has(id)) elements.set(id, new Element());
        return elements.get(id);
    };
    const requests = [];
    const replies = [];
    const fetch = async (url, options) => {
        requests.push({url, options});
        assert.ok(replies.length, "unexpected network call");
        const [code, body, kind] = replies.shift();
        const headers = new Map(kind ? [["Content-Type", kind], ["Content-Length", String(body.size)]] : []);
        return {ok: code < 400, status: code, json: async () => body, headers, blob: async () => body};
    };
    const released = [];
    const localURL = {
        createObjectURL: bytes => URL.createObjectURL(bytes),
        revokeObjectURL: url => { released.push(url); URL.revokeObjectURL(url); },
    };
    vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
        document: {getElementById: el, createElement: () => new Element()},
        fetch, URL: localURL,
    });
    el("read").value = "fixture-read";
    el("write").value = "fixture-write";
    el("collection").value = "manuals";
    el("file").files = [{name: "synthetic.pdf", size: 42}];
    const source = "b".repeat(64);
    replies.push([201, {source}]);
    await el("upload").fire();
    assert.equal(el("source").value, source);
    assert.match(el("status").textContent, /^Uploaded/);
    assert.equal(requests[0].options.headers.Authorization, "Bearer fixture-write");
    assert.equal(requests[0].options.headers["Content-Type"], "application/pdf");
    assert.equal(requests[0].options.body, el("file").files[0]);
    assert.equal(requests[0].options.credentials, "omit");
    el("file").dataset = {formats: "pdf,txt"};
    el("file").files = [{name: "synthetic.txt", size: 23}];
    replies.push([201, {source}]);
    await el("upload").fire();
    const textRequest = requests.pop();
    assert.equal(textRequest.options.headers["Content-Type"], "text/plain");
    assert.equal(textRequest.options.body, el("file").files[0]);
    el("file").dataset = {};
    await el("upload").fire();
    assert.match(el("status").textContent, /Choose a PDF/);
    el("file").dataset = {formats: "pdf,txt,wav,png"};
    for (const file of [{name: "clip.MP4", size: 42}, {name: "clip.pdf", type: "video/mp4", size: 42}]) {
        el("file").files = [file];
        const requestCount = requests.length;
        await el("upload").fire();
        assert.match(el("status").textContent, /Video uploads are unavailable/);
        assert.equal(requests.length, requestCount);
    }
    el("file").files = [{name: "synthetic.pdf", size: 42}];
    el("source").value = source;
    replies.push([200, {status: "queued"}], [200, {status: "ready"}]);
    await el("check").fire();
    assert.equal(el("ask").disabled, true);
    await el("check").fire();
    assert.equal(el("ask").disabled, false);
    assert.equal(requests[1].options.headers.Authorization, "Bearer fixture-read");

    const base = "/v1/collections/manuals/sources/" + source;
    const link = base + "/citations/" + "a".repeat(64);
    el("question").value = "What is Document D's score?";
    replies.push([200, {claims: [{quote: "Document D | 1.29", citation_url: link, version: "v1", locator: {page: 63}},
                                {quote: "Must ignore other source", citation_url: "https://untrusted.test/"}]}],
                 [200, {version: "v1", locator: {page: 63}, text: "Document D | 1.29"}],
                 [404, {}]);
    await el("ask").fire();
    assert.equal(el("claims").children.length, 2);
    assert.equal(el("claims").children[0].textContent, "Document D | 1.29");
    assert.equal(el("claims").children[1].textContent, "Open Page 63");
    await el("claims").children[1].fire();
    assert.equal(el("preview").textContent, "Page 63\nDocument D | 1.29");
    await el("claims").children[1].fire();
    assert.equal(el("preview").textContent, "");
    assert.match(el("status").textContent, /access may have changed/);

    const media = link + "/media";
    const timed = {start_ms: 250, end_ms: 1750};
    replies.push([200, {claims: [{quote: "Copper Lantern", citation_url: link, version: "audio-v1", locator: timed}]}],
                 [200, {version: "audio-v1", locator: timed, media_url: media}],
                 [200, new Blob([new Uint8Array(48)], {type: "audio/wav"}), "audio/wav"]);
    await el("ask").fire();
    await el("claims").children[1].fire();
    const player = el("preview").children[0];
    assert.equal(el("preview").textContent, "0.250–1.750 s\n");
    assert.equal(player.played, true);
    assert.ok(player.src.startsWith("blob:"));
    assert.equal(requests.at(-1).url, media);
    assert.equal(requests.at(-1).options.headers.Authorization, "Bearer fixture-read");
    assert.equal(requests.at(-1).options.cache, "no-store");

    replies.push([200, {abstained: true, claims: []}], [200, {status: "failed"}]);
    await el("ask").fire();
    assert.match(el("status").textContent, /enough evidence/);
    assert.ok(released.includes(player.src));
    await el("check").fire();
    assert.equal(el("status").textContent, "Processing failed.");
    assert.equal(el("ask").disabled, true);

    replies.push([413, {}]);
    await el("upload").fire();
    assert.match(el("status").textContent, /exceeds the upload limit/);
    assert.equal(replies.length, 0);
    assert.ok(requests.every(({url}) => url.startsWith("/v1/")));
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
