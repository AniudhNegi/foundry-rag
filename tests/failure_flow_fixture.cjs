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
    el("source").value = "a".repeat(64);
    el("failures").dataset = {enabled: "1"};
    const row = {job_id: "b".repeat(64), generation: 0, phase: "failed",
                 message: "Check the configured provider.", trace_id: "c".repeat(32)};
    replies.push([200, {failures: [row], can_replay: false}]);
    await el("failures").fire();
    assert.equal(el("failure-list").children.length, 1);
    assert.match(el("failure-list").children[0].textContent, /configured provider/);
    replies.push([200, {failures: [row], can_replay: true}]);
    await el("failures").fire();
    assert.equal(el("failure-list").children.length, 2);
    const button = el("failure-list").children[1];
    replies.push([202, {state: "pending", generation: 1}]);
    await button.fire();
    assert.equal(button.disabled, true);
    assert.match(el("status").textContent, /Replay accepted/);
    assert.equal(requests[2].options.headers.Authorization, "Bearer fixture-write");
    assert.deepEqual(JSON.parse(requests[2].options.body), {generation: 0});
    assert.match(requests[2].url, /failures\/b{64}\/replay$/);
    replies.push([403, {}]);
    await button.fire();
    assert.match(el("status").textContent, /does not have access/);
    replies.push([200, {status: "queued"}], [200, {failures: [row], can_replay: false}]);
    await el("check").fire();
    assert.match(el("status").textContent, /Processing failed: Check the configured provider/);
    await el("source").fire("input");
    assert.equal(el("failure-list").children.length, 0);
    assert.equal(replies.length, 0);
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
