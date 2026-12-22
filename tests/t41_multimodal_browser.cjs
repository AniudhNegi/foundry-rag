"use strict";
// Exercise the actual browser script using responses captured from the local WSGI API.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

class Element {
    constructor() {
        this.value = "";
        this.children = [];
        this._text = "";
        this.events = {};
        this.files = [];
        this.disabled = false;
    }
    get textContent() { return this._text; }
    set textContent(value) { this._text = value; this.children = []; }
    get childElementCount() { return this.children.length; }
    replaceChildren() { this.children = []; }
    append(...children) { this.children.push(...children); }
    addEventListener(event, callback) { this.events[event] = callback; }
    fire(event = "click") { return this.events[event](); }
    play() { this.played = true; return Promise.resolve(); }
}

async function main() {
    const cases = JSON.parse(fs.readFileSync(0, "utf8"));
    assert.equal(cases.length, 6);
    const labels = {
        pdf: "Page 2", text: "Line 3", code: "src/generated.py:5-6 @ " + "a".repeat(40),
        image: "OCR · image area 100,120 to 400,300 px (top-left origin)",
        audio: "0.250–0.750 s", video: "On-screen text · frame 1.500 s (1.000–2.000 s)",
    };
    const elements = new Map();
    const el = id => {
        if (!elements.has(id)) elements.set(id, new Element());
        return elements.get(id);
    };
    const replies = [];
    const fetch = async (url, options) => {
        const result = replies.shift();
        assert.ok(result, "unexpected network call");
        assert.equal(url, result.url);
        assert.equal(options.headers.Authorization, "Bearer fixture");
        assert.equal(options.cache, "no-store");
        const headers = new Map(result.kind ? [["Content-Type", result.kind], ["Content-Length", String(result.body.size)]] : []);
        return {ok: result.status < 400, status: result.status, headers,
                json: async () => result.body, blob: async () => result.body};
    };
    vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
        document: {getElementById: el, createElement: () => new Element()}, fetch, URL, Error,
    });
    el("read").value = "fixture";
    el("collection").value = "fixtures";
    for (const item of cases) {
        assert.ok(item.traces.some(row => row.stage === "publish" && row.outcome === "ok"));
        assert.ok(item.traces.some(row => row.stage === "query" && row.outcome === "ok"));
        const base = "/v1/collections/fixtures/sources/" + item.source;
        el("source").value = item.source;
        el("source").fire("input");
        assert.equal(el("ask").disabled, true);
        replies.push({url: base + "/status", status: 200, body: {status: "ready"}});
        await el("check").fire();
        el("question").value = "What is the fixture value?";
        replies.push({url: base + "/answer", status: 200, body: item.answer});
        await el("ask").fire();
        const [quote, button] = el("claims").children;
        const claim = item.answer.claims[0];
        assert.equal(quote.textContent, claim.quote);
        assert.equal(button.textContent, "Open " + labels[item.modality]);
        replies.push({url: claim.citation_url, status: 200, body: item.preview});
        if (item.audio) {
            replies.push({url: item.preview.media_url, status: 200,
                          body: new Blob([Buffer.from(item.audio, "base64")], {type: "audio/wav"}), kind: "audio/wav"});
        }
        await button.fire();
        assert.equal(el("status").textContent, "Citation opened.");
        if (item.audio) {
            assert.equal(el("preview").children[0].played, true);
            assert.ok(el("preview").children[0].src.startsWith("blob:"));
        } else {
            assert.equal(el("preview").textContent, labels[item.modality] + "\n" + item.preview.text);
        }
        replies.push({url: claim.citation_url, status: 200, body: {...item.preview, version: "stale"}});
        await button.fire();
        assert.match(el("status").textContent, /cited version is no longer available/);
        assert.equal(el("preview").textContent, "");
        assert.equal(el("preview").children.length, 0);
        replies.push({url: claim.citation_url, status: 404, body: {}});
        await button.fire();
        assert.match(el("status").textContent, /access may have changed/);
        assert.equal(el("preview").textContent, "");
        assert.equal(el("preview").children.length, 0);
    }
    assert.equal(replies.length, 0);
}

main().catch(error => { console.error(error); process.exitCode = 1; });
