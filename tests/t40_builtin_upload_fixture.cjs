"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const {Blob, File} = require("node:buffer");
class Element {
    constructor() { this.value=""; this.textContent=""; this.children=[]; this.events={}; this.disabled=false; }
    get childElementCount(){return this.children.length;}
    addEventListener(name,cb){this.events[name]=cb;}
    replaceChildren(){this.children=[];}
}
(async () => {
    const els = new Map();
    const el = id => {
        if(id === "file") return null;
        if(!els.has(id)) els.set(id,new Element());
        return els.get(id);
    };
    const bytes = fs.readFileSync(process.argv[3]);
    const calls=[];
    let token = "";
    const fetch=async (url,opts)=>{
        calls.push({url,opts});
        if(url === "/synthetic-fixture.pdf") {
            assert.equal(opts.credentials,"omit");
            return {ok:true,headers:new Map([["Content-Type","application/pdf"]]),blob:async()=>new Blob([bytes],{type:"application/pdf"})};
        }
        assert.equal(url,"/v1/collections/synthetic-t22/uploads");
        assert.equal(opts.method,"POST");
        assert.equal(opts.headers.Authorization,"Bearer fixture.header.signature");
        assert.equal(opts.headers["Content-Type"],"application/pdf");
        assert.deepEqual(Buffer.from(await opts.body.arrayBuffer()),bytes);
        return {ok:true,json:async()=>({source:"a".repeat(64)})};
    };
    vm.runInNewContext(fs.readFileSync(process.argv[2],"utf8"),{
        document:{getElementById:el,createElement:()=>new Element()},
        window:{foundryGetAccessToken:()=>token},fetch,File,URL
    });
    el("collection").value="synthetic-t22";
    assert.equal(calls.length,0);
    const click=el("upload").events.click;
    await click();
    assert.equal(calls.length,0);
    assert.equal(el("upload").disabled,false);
    assert.match(el("status").textContent,/Sign in to Entra/);
    token="fixture.header.signature";
    await Promise.all([click(),click()]);
    assert.equal(calls.length,2);
    assert.equal(el("source").value,"a".repeat(64));
    assert.equal(el("upload").disabled,true);
    await click();
    assert.equal(calls.length,2);
    console.log("Mock browser: exact 887-byte PDF, one signed POST, duplicate blocked");
})().catch(e=>{console.error(e);process.exitCode=1;});
