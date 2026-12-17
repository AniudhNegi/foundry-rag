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
        const [code, body] = replies.shift();
        return {ok: code < 400, status: code, json: async () => body};
    };
    vm.runInNewContext(fs.readFileSync(process.argv[2], "utf8"), {
        document: {getElementById: el, createElement: () => new Element()},
        fetch, URL,
    });
    el("read").value = "fixture-read";
    el("write").value = "fixture-write";
    el("collection").value = "manuals";
    el("file").files = [{name: "synthetic.pdf", size: 42}];
    const source = "b".repeat(64);
    replies.push([201, {method: "PUT", source, url: "https://example.blob.core.windows.net/inputs/a.pdf?sig=fixture"}],
                 [201, {}]);
    await el("upload").fire();
    assert.equal(el("source").value, source);
    assert.match(el("status").textContent, /^Uploaded/);
    assert.equal(requests[0].options.headers.Authorization, "Bearer fixture-write");
    assert.equal(requests[1].options.headers.Authorization, undefined);
    assert.equal(requests[1].options.credentials, "omit");
    replies.push([200, {status: "queued"}], [200, {status: "ready"}]);
    await el("check").fire();
    assert.equal(el("ask").disabled, true);
    await el("check").fire();
    assert.equal(el("ask").disabled, false);
    assert.equal(requests[2].options.headers.Authorization, "Bearer fixture-read");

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

    replies.push([200, {abstained: true, claims: []}], [200, {status: "failed"}]);
    await el("ask").fire();
    assert.match(el("status").textContent, /enough evidence/);
    await el("check").fire();
    assert.equal(el("status").textContent, "Processing failed.");
    assert.equal(el("ask").disabled, true);

    replies.push([201, {method: "PUT", source, url: "https://untrusted.test/inputs/a.pdf?sig=fixture"}]);
    await el("upload").fire();
    assert.match(el("status").textContent, /storage destination/);
    assert.equal(replies.length, 0);
    assert.ok(!requests.some(({url}) => url.startsWith("https://untrusted.test/")));
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
